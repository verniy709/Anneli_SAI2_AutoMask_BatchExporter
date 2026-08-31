from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

VISIBILITY_BIT = 0x00010000
DEPTH_MASK = 0x000000FF

DEFAULT_POSES = [
    "ArmStraightA", "ArmStraightB", "ArmStraightC", "ArmStraightD", "ArmStraightE", "ArmStraightF",
    "ArmHandMidA", "ArmHandMidB", "ArmHandMidC", "ArmHandMidD", "ArmHandMidE", "ArmHandMidF", "ArmHandMidG",
    "ArmHandLowA", "ArmHandLowB", "ArmHandLowC", "ArmHandLowD", "ArmHandLowE", "ArmHandLowF", "ArmHandLowG", "ArmHandLowH",
    "ArmHandHighA", "ArmHandHighB", "ArmHandHighC", "ArmHandHighD", "ArmHandHighE", "ArmHandHighF",
]


def clean_name(name: str) -> str:
    return name.strip().replace("\u3000", " ")


def canonical_pose_name(name: str, poses: Iterable[str]) -> Optional[str]:
    """Match exact pose names and common SAI copy suffixes like 'ArmStraightA (2)'."""
    n = clean_name(name)
    for pose in poses:
        if n == pose:
            return pose
        if re.fullmatch(re.escape(pose) + r"\s*\(\d+\)", n):
            return pose
    return None


@dataclass
class Layer:
    index: int
    object_id: int
    chunk_offset: int
    layer_type: str
    name: str
    flags: int
    flags_offset: int
    depth: int
    visible: bool
    parent_index: Optional[int] = None


class Sai2Document:
    """
    Minimal SAI2 parser for layer names/hierarchy/visibility.

    This deliberately does NOT decode pixels. It only edits the layer Flags field.
    The visibility bit and depth byte used here were verified against the supplied
    south_test.sai2 and the three SAI2 files that the user confirmed as correct.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = bytearray(self.path.read_bytes())
        self.width = 0
        self.height = 0
        self.layers: list[Layer] = []
        self._parse()

    def _u32(self, off: int) -> int:
        return struct.unpack_from("<I", self.data, off)[0]

    def _parse(self) -> None:
        if len(self.data) < 64 or bytes(self.data[:16]) != b"SAI-CANVAS-TYPE0":
            raise ValueError(f"Not a supported SAI2 file: {self.path}")

        self.width = self._u32(20)
        self.height = self._u32(24)
        chunk_count = self._u32(32)
        chunk_table_end = 64 + chunk_count * 16
        if chunk_table_end > len(self.data):
            raise ValueError("Invalid SAI2 chunk table")

        raw_layers = []
        for i in range(chunk_count):
            off = 64 + i * 16
            chunk_type = bytes(self.data[off:off + 4])
            object_id = self._u32(off + 4)
            chunk_offset = self._u32(off + 8)
            if chunk_type != b"layr":
                continue
            if chunk_offset + 60 > len(self.data):
                raise ValueError(f"Invalid layr chunk offset {chunk_offset}")
            if bytes(self.data[chunk_offset:chunk_offset + 4]) != b"layr":
                raise ValueError(f"Broken layr chunk at {chunk_offset}")

            layer_type = bytes(self.data[chunk_offset + 16:chunk_offset + 20]).decode("ascii", "replace")
            flags_offset = chunk_offset + 52
            flags = self._u32(flags_offset)
            depth = flags & DEPTH_MASK
            visible = bool(flags & VISIBILITY_BIT)
            name = self._read_layer_name(chunk_offset)
            raw_layers.append((object_id, chunk_offset, layer_type, name, flags, flags_offset, depth, visible))

        # Layer chunks are already in display/tree order. Depth is stored in the low byte
        # of Flags for this SAI2 generation. Rebuild parent links with a depth stack.
        stack: dict[int, int] = {}
        for idx, row in enumerate(raw_layers):
            object_id, chunk_offset, layer_type, name, flags, flags_offset, depth, visible = row
            parent = stack.get(depth - 1) if depth > 0 else None
            layer = Layer(
                index=idx,
                object_id=object_id,
                chunk_offset=chunk_offset,
                layer_type=layer_type,
                name=name,
                flags=flags,
                flags_offset=flags_offset,
                depth=depth,
                visible=visible,
                parent_index=parent,
            )
            self.layers.append(layer)
            stack[depth] = idx
            for d in [d for d in stack if d > depth]:
                del stack[d]

    def _read_layer_name(self, chunk_offset: int) -> str:
        pos = chunk_offset + 56
        while pos + 8 <= len(self.data):
            param_name = bytes(self.data[pos:pos + 4])
            if param_name == b"\x00\x00\x00\x00":
                break
            plen = self._u32(pos + 4)
            value_start = pos + 8
            value_end = value_start + plen
            if value_end > len(self.data):
                raise ValueError(f"Invalid layer parameter at {pos}")
            if param_name == b"name" and plen >= 2:
                char_count = struct.unpack_from("<H", self.data, value_start)[0]
                raw = bytes(self.data[value_start + 2:value_start + 2 + char_count * 2])
                return raw.decode("utf-16le", "replace")
            pos = value_end
        return ""

    def clone_bytes(self) -> bytearray:
        return bytearray(self.data)

    def set_visibility(self, target_data: bytearray, layer: Layer, visible: bool) -> None:
        flags = struct.unpack_from("<I", target_data, layer.flags_offset)[0]
        if visible:
            flags |= VISIBILITY_BIT
        else:
            flags &= ~VISIBILITY_BIT
        struct.pack_into("<I", target_data, layer.flags_offset, flags)

    def children_of(self, layer: Layer) -> list[Layer]:
        return [x for x in self.layers if x.parent_index == layer.index]

    def descendants_of(self, root: Layer) -> list[Layer]:
        # Tree-order + depth means descendants are the following rows until depth <= root.depth.
        out = []
        for layer in self.layers[root.index + 1:]:
            if layer.depth <= root.depth:
                break
            out.append(layer)
        return out

    def ancestors_of(self, layer: Layer) -> list[Layer]:
        out = []
        cur = layer
        while cur.parent_index is not None:
            cur = self.layers[cur.parent_index]
            out.append(cur)
        return out

    def find_layer(self, name: str, *, layer_type: Optional[str] = None, depth: Optional[int] = None) -> list[Layer]:
        wanted = clean_name(name)
        result = []
        for layer in self.layers:
            if clean_name(layer.name) != wanted:
                continue
            if layer_type is not None and layer.layer_type != layer_type:
                continue
            if depth is not None and layer.depth != depth:
                continue
            result.append(layer)
        return result

    def find_root(self, name: str) -> Layer:
        candidates = self.find_layer(name, layer_type="fold", depth=0)
        if not candidates:
            # Be slightly forgiving if the root is nested in a wrapper group.
            candidates = self.find_layer(name, layer_type="fold")
        if not candidates:
            available = ", ".join(repr(clean_name(x.name)) for x in self.layers if x.depth == 0)
            raise KeyError(f"Cannot find root folder {name!r}. Top-level layers: {available}")
        if len(candidates) > 1:
            print(f"WARNING: multiple folders named {name!r}; using the first one (layer ID {candidates[0].object_id}).")
        return candidates[0]

    def pose_layers_under(self, root: Layer, poses: Iterable[str]) -> dict[str, list[Layer]]:
        out: dict[str, list[Layer]] = {p: [] for p in poses}
        for layer in self.descendants_of(root):
            if layer.layer_type != "fold":
                continue
            p = canonical_pose_name(layer.name, poses)
            if p:
                out[p].append(layer)
        return out

    def make_variant(self, main_root_name: str, mask_root_name: str, pose: str, poses: list[str], kind: str) -> Optional[bytes]:
        main_root = self.find_root(main_root_name)
        mask_root = self.find_root(mask_root_name)
        main_poses = self.pose_layers_under(main_root, poses)
        mask_poses = self.pose_layers_under(mask_root, poses)

        if kind == "main":
            candidates = main_poses.get(pose, [])
        elif kind == "mask":
            candidates = mask_poses.get(pose, [])
        else:
            raise ValueError("kind must be 'main' or 'mask'")

        if not candidates:
            return None
        if len(candidates) > 1:
            print(f"WARNING: {self.path.name}: found {len(candidates)} {kind} layers for {pose}; using the first.")
        target = candidates[0]

        data = self.clone_bytes()

        # Explicitly separate normal art from mask art.
        self.set_visibility(data, main_root, kind == "main")
        self.set_visibility(data, mask_root, kind == "mask")

        # Disable every known pose folder under both roots, then enable only the selected target.
        for mapping in (main_poses, mask_poses):
            for layers in mapping.values():
                for layer in layers:
                    self.set_visibility(data, layer, False)

        self.set_visibility(data, target, True)

        # A target can still be invisible if one of its intermediate folders is hidden.
        selected_root = main_root if kind == "main" else mask_root
        for ancestor in self.ancestors_of(target):
            self.set_visibility(data, ancestor, True)
            if ancestor.index == selected_root.index:
                break
        self.set_visibility(data, selected_root, True)

        # The opposite root must remain hidden even if hierarchy is unusual.
        self.set_visibility(data, mask_root if kind == "main" else main_root, False)
        return bytes(data)

    def print_tree(self) -> None:
        print(f"File: {self.path}")
        print(f"Canvas: {self.width} x {self.height}")
        print("Layers:")
        for layer in self.layers:
            state = "ON " if layer.visible else "OFF"
            print(f"  {'  ' * layer.depth}{state} [{layer.layer_type}] {layer.name!r}  (id={layer.object_id}, depth={layer.depth})")


def write_transparent_png(path: Path, width: int, height: int) -> None:
    """Write a fully transparent RGBA PNG using only the Python standard library."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def chunk(tag: bytes, payload: bytes) -> bytes:
        body = tag + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw_row = b"\x00" + (b"\x00\x00\x00\x00" * width)  # filter byte + transparent RGBA
    raw = raw_row * height
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


def resolve_path(base_dir: Path, value: str) -> Path:
    p = Path(os.path.expandvars(value)).expanduser()
    if not p.is_absolute():
        p = base_dir / p
    return p.resolve()


def load_config(config_path: Path) -> dict:
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    cfg["_base_dir"] = config_path.parent.resolve()
    return cfg


def select_directions(cfg: dict, requested: Optional[list[str]]) -> list[str]:
    available = list(cfg["source_files"].keys())
    if not requested:
        return available
    unknown = [x for x in requested if x not in available]
    if unknown:
        raise ValueError(f"Unknown directions: {', '.join(unknown)}. Available: {', '.join(available)}")
    return requested


def select_poses(cfg: dict, requested: Optional[list[str]]) -> list[str]:
    poses = cfg.get("poses") or DEFAULT_POSES
    if not requested:
        return poses
    unknown = [x for x in requested if x not in poses]
    if unknown:
        raise ValueError(f"Unknown poses: {', '.join(unknown)}")
    return requested


def select_kinds(cfg: dict, requested: Optional[list[str]] = None) -> list[str]:
    available = ["main", "mask"]

    if requested:
        kinds = requested
    else:
        kinds = cfg.get("export_kinds", available)

    unknown = [x for x in kinds if x not in available]
    if unknown:
        raise ValueError(
            f"Unknown export kinds: {', '.join(unknown)}. Available: {', '.join(available)}"
        )

    out = []
    seen = set()
    for kind in kinds:
        if kind not in seen:
            seen.add(kind)
            out.append(kind)

    if not out:
        raise ValueError(
            "export_kinds is empty. Use ['main'], ['mask'], or ['main', 'mask']."
        )

    return out


def output_path(output_root: Path, prefix: str, direction: str, pose: str, kind: str) -> Path:
    suffix = "m" if kind == "mask" else ""
    return output_root / pose / f"{prefix}_{direction}{suffix}.png"


def make_preview(cfg: dict, direction: str, pose: str, preview_dir: Path) -> None:
    base = cfg["_base_dir"]
    source = resolve_path(base, cfg["source_files"][direction])
    doc = Sai2Document(source)
    poses = cfg.get("poses") or DEFAULT_POSES
    preview_dir.mkdir(parents=True, exist_ok=True)

    for kind in ("main", "mask"):
        variant = doc.make_variant(cfg["main_root"], cfg["mask_root"], pose, poses, kind)
        out = preview_dir / f"{direction}_{pose}_{kind}.sai2"
        if variant is None:
            print(f"MISSING {kind:4}: {pose} -> no preview SAI2 created")
        else:
            out.write_bytes(variant)
            print(f"CREATED {kind:4}: {out}")


def export_one_with_ahk(cfg: dict, temp_sai2: Path, out_png: Path) -> None:
    base = cfg["_base_dir"]
    export_cfg = cfg.get("export", {})
    ahk_exe = resolve_path(base, cfg["autohotkey_exe"])
    sai2_exe = resolve_path(base, cfg["sai2_exe"])
    ahk_script = base / "export_one.ahk"

    if not ahk_exe.exists():
        raise FileNotFoundError(f"AutoHotkey v2 executable not found: {ahk_exe}")
    if not sai2_exe.exists():
        raise FileNotFoundError(f"SAI2 executable not found: {sai2_exe}")
    if not ahk_script.exists():
        raise FileNotFoundError(f"Missing helper script: {ahk_script}")

    out_png.parent.mkdir(parents=True, exist_ok=True)
    if out_png.exists():
        out_png.unlink()

    cmd = [
        str(ahk_exe), str(ahk_script),
        str(sai2_exe), str(temp_sai2), str(out_png),
        export_cfg.get("hotkey", "^!p"),
        str(export_cfg.get("open_wait_ms", 1200)),
        str(export_cfg.get("dialog_timeout_ms", 10000)),
        str(export_cfg.get("png_option_wait_ms", 700)),
        str(export_cfg.get("file_timeout_ms", 20000)),
    ]
    completed = subprocess.run(cmd)
    if completed.returncode != 0:
        raise RuntimeError(f"AutoHotkey export failed with exit code {completed.returncode}: {out_png}")
    if not out_png.exists():
        raise RuntimeError(f"SAI2 export returned success but PNG was not created: {out_png}")


def run_batch(cfg: dict, directions: list[str], poses: list[str], kinds: list[str], do_export: bool, keep_temp: bool) -> None:
    base = cfg["_base_dir"]
    output_root = resolve_path(base, cfg["output_root"])
    prefix = cfg["output_prefix"]
    work_dir = resolve_path(base, cfg.get("work_dir", "_work"))
    work_dir.mkdir(parents=True, exist_ok=True)

    total = len(directions) * len(poses) * len(kinds)
    done = 0
    exported = 0
    blanks = 0

    for direction in directions:
        source = resolve_path(base, cfg["source_files"][direction])
        if not source.exists():
            print(f"WARNING: source file missing, skipping direction {direction}: {source}")
            continue
        doc = Sai2Document(source)
        print(f"\n[{direction}] {source.name} ({doc.width}x{doc.height})")

        for pose in poses:
            for kind in kinds:
                done += 1
                out = output_path(output_root, prefix, direction, pose, kind)
                variant = doc.make_variant(cfg["main_root"], cfg["mask_root"], pose, cfg.get("poses") or DEFAULT_POSES, kind)

                if variant is None:
                    write_transparent_png(out, doc.width, doc.height)
                    blanks += 1
                    print(f"  [{done:3}/{total}] BLANK  {pose:16} {kind:4} -> {out.name}")
                    continue

                temp_name = f"__export_{direction}_{pose}_{kind}.sai2"
                temp_sai2 = work_dir / temp_name
                temp_sai2.write_bytes(variant)

                if do_export:
                    print(f"  [{done:3}/{total}] EXPORT {pose:16} {kind:4} -> {out.name}")
                    export_one_with_ahk(cfg, temp_sai2, out)
                    exported += 1
                    if not keep_temp:
                        temp_sai2.unlink(missing_ok=True)
                else:
                    print(f"  [{done:3}/{total}] READY  {pose:16} {kind:4} -> {temp_sai2.name}")

    print("\nFinished.")
    if do_export:
        print(f"Exported by SAI2: {exported}")
    else:
        print("No SAI2 GUI export was run (--export not specified).")
        print(f"Prepared SAI2 variants remain in: {work_dir}")
    print(f"Transparent placeholders: {blanks}")
    print(f"Output root: {output_root}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch-export RimWorld arm textures from PaintTool SAI2 layer folders.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Print SAI2 layer tree and visibility state.")
    p_inspect.add_argument("sai2_file", type=Path)

    p_preview = sub.add_parser("preview", help="Create MAIN/MASK test SAI2 files for one pose; does not start SAI2.")
    p_preview.add_argument("config", type=Path)
    p_preview.add_argument("--direction", default="south")
    p_preview.add_argument("--pose", default="ArmStraightA")
    p_preview.add_argument("--out", type=Path, default=Path("_preview"))

    p_batch = sub.add_parser("batch", help="Prepare all variants; optionally export them through SAI2 + AutoHotkey.")
    p_batch.add_argument("config", type=Path)
    p_batch.add_argument("--direction", action="append", dest="directions", help="Only process this direction; may be repeated.")
    p_batch.add_argument("--pose", action="append", dest="poses", help="Only process this pose; may be repeated.")
    p_batch.add_argument("--export", action="store_true", help="Actually automate SAI2 PNG export. Without this, only temporary SAI2 files are created.")
    p_batch.add_argument("--keep-temp", action="store_true", help="Keep temporary SAI2 variants after successful GUI export.")

    args = parser.parse_args()

    try:
        if args.command == "inspect":
            Sai2Document(args.sai2_file.resolve()).print_tree()
            return 0

        cfg = load_config(args.config.resolve())
        if args.command == "preview":
            direction = args.direction
            if direction not in cfg["source_files"]:
                raise ValueError(f"Direction {direction!r} is not in source_files")
            poses = cfg.get("poses") or DEFAULT_POSES
            if args.pose not in poses:
                raise ValueError(f"Pose {args.pose!r} is not configured")
            out = args.out
            if not out.is_absolute():
                out = cfg["_base_dir"] / out
            make_preview(cfg, direction, args.pose, out.resolve())
            return 0

        if args.command == "batch":
            directions = select_directions(cfg, args.directions)
            poses = select_poses(cfg, args.poses)
            kinds = select_kinds(cfg)
            run_batch(cfg, directions, poses, kinds, args.export, args.keep_temp)
            return 0

    except KeyboardInterrupt:
        print("\nCancelled by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
