from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path
from typing import Optional

from sai2_batch_export import (
    DEFAULT_POSES,
    Layer,
    Sai2Document,
    clean_name,
    export_one_with_ahk,
    load_config,
    output_path,
    resolve_path,
    select_directions,
    select_poses,
)

# Verified on the supplied SAI2 generation: this bit marks clipping on layers/folders.
CLIPPING_BIT = 0x01000000


def find_source_items(
    doc: Sai2Document,
    main_root_name: str,
    pose: str,
    poses: list[str],
    source_names: list[str],
) -> tuple[Optional[Layer], list[Layer]]:
    """Find configured source folders/layers inside one main-art pose."""
    main_root = doc.find_root(main_root_name)
    pose_map = doc.pose_layers_under(main_root, poses)
    pose_candidates = pose_map.get(pose, [])
    if not pose_candidates:
        return None, []

    if len(pose_candidates) > 1:
        print(
            f"WARNING: {doc.path.name}: found {len(pose_candidates)} main folders "
            f"for {pose}; using the first."
        )
    pose_folder = pose_candidates[0]

    chosen: list[Layer] = []
    for wanted_name in source_names:
        wanted = clean_name(wanted_name)
        candidates = [
            layer
            for layer in doc.descendants_of(pose_folder)
            if clean_name(layer.name) == wanted
        ]
        if not candidates:
            print(f"  NOTE: {pose}: source item {wanted_name!r} not found; continuing with other sources.")
            continue

        # Prefer the shallowest matching item. This picks the '100' folder rather
        # than an internal child layer also named '100'.
        candidates.sort(key=lambda x: (x.depth, x.index))
        chosen.append(candidates[0])
        if len(candidates) > 1:
            use = candidates[0]
            print(
                f"WARNING: {doc.path.name}: found {len(candidates)} items named "
                f"{wanted_name!r} under {pose}; using the shallowest one "
                f"(id={use.object_id}, depth={use.depth}, type={use.layer_type})."
            )

    return pose_folder, chosen


def clear_clipping(target_data: bytearray, layer: Layer) -> None:
    """Turn off clipping for a selected SAI2 layer/folder without deleting anything."""
    flags = struct.unpack_from("<I", target_data, layer.flags_offset)[0]
    flags &= ~CLIPPING_BIT
    struct.pack_into("<I", target_data, layer.flags_offset, flags)


def make_mask_source_variant(
    doc: Sai2Document,
    main_root_name: str,
    pose: str,
    poses: list[str],
    source_names: list[str],
    unclip_sources: bool,
) -> Optional[bytes]:
    """
    Create a temporary SAI2 in which only configured AutoMask sources are visible.

    Default sources are '固定色' and '100'. Their internal children are left untouched,
    while unrelated siblings are hidden. Clipping is disabled on the selected source
    items so '100' does not attach itself to 95 or another lower layer.
    """
    pose_folder, source_items = find_source_items(
        doc, main_root_name, pose, poses, source_names
    )
    if pose_folder is None or not source_items:
        return None

    data = doc.clone_bytes()

    chains: list[list[Layer]] = []
    for source in source_items:
        chain = list(reversed(doc.ancestors_of(source))) + [source]
        if chain:
            chains.append(chain)
    if not chains:
        return None

    top = chains[0][0]

    # Hide all other top-level roots (including any existing manual mask root).
    for layer in doc.layers:
        if layer.depth == 0:
            doc.set_visibility(data, layer, layer.index == top.index)

    # For every parent along every selected path, keep the union of selected children.
    allowed_children: dict[int, set[int]] = {}
    for chain in chains:
        for parent, child in zip(chain, chain[1:]):
            allowed_children.setdefault(parent.index, set()).add(child.index)

    for parent_index, child_indices in allowed_children.items():
        parent = doc.layers[parent_index]
        doc.set_visibility(data, parent, True)
        for child in doc.children_of(parent):
            doc.set_visibility(data, child, child.index in child_indices)

    # Selected sources must be visible. Do NOT rewrite children inside them.
    for source in source_items:
        doc.set_visibility(data, source, True)
        if unclip_sources:
            clear_clipping(data, source)

    return bytes(data)


def write_solid_png(path: Path, width: int, height: int, rgba: tuple[int, int, int, int]) -> None:
    """Write a solid RGBA PNG using only the Python standard library."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def chunk(tag: bytes, payload: bytes) -> bytes:
        body = tag + payload
        return (
            struct.pack(">I", len(payload))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    pixel = bytes(rgba)
    raw_row = b"\x00" + pixel * width
    raw = raw_row * height
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


def build_mask_from_png(
    src_png: Path,
    out_png: Path,
    background_rgba: tuple[int, int, int, int],
    foreground_rgba: tuple[int, int, int, int],
) -> None:
    """Convert exported alpha into a fully opaque red-background/black-foreground mask."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required for AutoMask. Run setup_pillow.bat once, or run:\n"
            "  py -3 -m pip install pillow"
        ) from exc

    out_png.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_png) as opened:
        src = opened.convert("RGBA")
        alpha = src.getchannel("A")
        bg = Image.new("RGBA", src.size, background_rgba)
        fg = Image.new("RGBA", src.size, foreground_rgba)
        result = Image.composite(fg, bg, alpha)
        result.save(out_png)


def get_source_names(auto_cfg: dict) -> list[str]:
    names = auto_cfg.get("source_folders")
    if names:
        return list(names)
    # Compatibility with older AutoMask configs.
    return [auto_cfg.get("source_folder", "100")]


def get_unclip_flag(auto_cfg: dict) -> bool:
    return bool(
        auto_cfg.get(
            "unclip_source_folders",
            auto_cfg.get("unclip_source_folder", True),
        )
    )


def auto_mask_output_path(cfg: dict, direction: str, pose: str) -> Path:
    base = cfg["_base_dir"]
    root_value = cfg.get("auto_mask_output_root", cfg["output_root"])
    output_root = resolve_path(base, root_value)
    return output_path(output_root, cfg["output_prefix"], direction, pose, "mask")


def make_preview(cfg: dict, direction: str, pose: str, preview_dir: Path) -> None:
    base = cfg["_base_dir"]
    source = resolve_path(base, cfg["source_files"][direction])
    doc = Sai2Document(source)
    poses = cfg.get("poses") or DEFAULT_POSES
    auto_cfg = cfg.get("auto_mask", {})
    source_names = get_source_names(auto_cfg)
    unclip_sources = get_unclip_flag(auto_cfg)

    variant = make_mask_source_variant(
        doc, cfg["main_root"], pose, poses, source_names, unclip_sources
    )
    preview_dir.mkdir(parents=True, exist_ok=True)
    joined = "_".join(source_names)
    out = preview_dir / f"{direction}_{pose}_MASKSOURCE_{joined}.sai2"

    if variant is None:
        print(f"MISSING: {pose} has none of AutoMask sources {source_names!r}.")
        return

    out.write_bytes(variant)
    print(f"CREATED: {out}")
    print(f"AutoMask sources: {source_names}")
    print(f"Disable clipping on sources: {unclip_sources}")
    print("Open this SAI2 manually and confirm that the selected sources display together.")


def run_batch(
    cfg: dict,
    directions: list[str],
    poses: list[str],
    do_export: bool,
    keep_temp: bool,
) -> None:
    base = cfg["_base_dir"]
    work_dir = resolve_path(base, cfg.get("work_dir", "_work"))
    work_dir.mkdir(parents=True, exist_ok=True)

    auto_cfg = cfg.get("auto_mask", {})
    source_names = get_source_names(auto_cfg)
    unclip_sources = get_unclip_flag(auto_cfg)
    background_rgba = tuple(auto_cfg.get("background_rgba", [255, 0, 0, 255]))
    foreground_rgba = tuple(auto_cfg.get("foreground_rgba", [0, 0, 0, 255]))

    if len(background_rgba) != 4 or len(foreground_rgba) != 4:
        raise ValueError("AutoMask RGBA colors must each contain exactly four integers.")

    total = len(directions) * len(poses)
    done = exported = red_only = 0

    for direction in directions:
        source = resolve_path(base, cfg["source_files"][direction])
        if not source.exists():
            print(f"WARNING: source file missing, skipping direction {direction}: {source}")
            continue

        doc = Sai2Document(source)
        print(f"\n[{direction}] {source.name} ({doc.width}x{doc.height})")

        for pose in poses:
            done += 1
            out_png = auto_mask_output_path(cfg, direction, pose)
            variant = make_mask_source_variant(
                doc, cfg["main_root"], pose, poses, source_names, unclip_sources
            )

            if variant is None:
                write_solid_png(out_png, doc.width, doc.height, background_rgba)
                red_only += 1
                print(f"  [{done:3}/{total}] RED    {pose:16} -> {out_png.name}")
                continue

            temp_sai2 = work_dir / f"__masksrc_{direction}_{pose}.sai2"
            temp_png = work_dir / f"__masksrc_{direction}_{pose}.png"
            temp_sai2.write_bytes(variant)

            if not do_export:
                print(f"  [{done:3}/{total}] READY  {pose:16} -> {temp_sai2.name}")
                continue

            if temp_png.exists():
                temp_png.unlink()

            joined = ",".join(source_names)
            print(f"  [{done:3}/{total}] MASK   {pose:16} [{joined}] -> {out_png.name}")

            # IMPORTANT: this calls the unmodified, user-verified working export_one.ahk
            # through the unmodified user-verified sai2_batch_export.py helper.
            export_one_with_ahk(cfg, temp_sai2, temp_png)
            build_mask_from_png(temp_png, out_png, background_rgba, foreground_rgba)
            exported += 1

            if not keep_temp:
                temp_sai2.unlink(missing_ok=True)
                temp_png.unlink(missing_ok=True)

    print("\nFinished AutoMask.")
    if do_export:
        print(f"Masks generated from exported source PNGs: {exported}")
    else:
        print(f"Prepared SAI2 source variants remain in: {work_dir}")
    print(f"Solid-red masks for missing sources: {red_only}")
    print(
        "AutoMask output root: "
        + str(resolve_path(base, cfg.get("auto_mask_output_root", cfg["output_root"])))
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate red/black RimWorld masks from selected SAI2 source folders/layers."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_preview = sub.add_parser("preview")
    p_preview.add_argument("config", type=Path)
    p_preview.add_argument("--direction", default="south")
    p_preview.add_argument("--pose", default="ArmStraightA")
    p_preview.add_argument("--out", type=Path, default=Path("_preview_auto_mask"))

    p_batch = sub.add_parser("batch")
    p_batch.add_argument("config", type=Path)
    p_batch.add_argument("--direction", action="append", dest="directions")
    p_batch.add_argument("--pose", action="append", dest="poses")
    p_batch.add_argument("--export", action="store_true")
    p_batch.add_argument("--keep-temp", action="store_true")

    args = parser.parse_args()

    try:
        cfg = load_config(args.config.resolve())
        if args.command == "preview":
            if args.direction not in cfg["source_files"]:
                raise ValueError(f"Direction {args.direction!r} is not configured.")
            poses = cfg.get("poses") or DEFAULT_POSES
            if args.pose not in poses:
                raise ValueError(f"Pose {args.pose!r} is not configured.")
            out = args.out
            if not out.is_absolute():
                out = cfg["_base_dir"] / out
            make_preview(cfg, args.direction, args.pose, out.resolve())
            return 0

        directions = select_directions(cfg, args.directions)
        poses = select_poses(cfg, args.poses)
        run_batch(cfg, directions, poses, args.export, args.keep_temp)
        return 0
    except KeyboardInterrupt:
        print("\nCancelled by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
