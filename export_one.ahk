#Requires AutoHotkey v2.0
#SingleInstance Force
SetTitleMatchMode 2

; Arguments:
; 1 sai2.exe
; 2 temporary .sai2 file
; 3 output .png
; 4 SAI2 shortcut assigned to "Export as .png" (recommended ^+p = Ctrl+Shift+P)
; 5 open wait ms
; 6 file-dialog timeout ms
; 7 PNG-options wait ms
; 8 output-file timeout ms

if A_Args.Length < 8 {
    MsgBox "export_one.ahk: not enough arguments."
    ExitApp 2
}

saiExe := A_Args[1]
srcSai2 := A_Args[2]
outPng := A_Args[3]
exportHotkey := A_Args[4]
openWait := Integer(A_Args[5])
dialogTimeout := Integer(A_Args[6])
pngOptionWait := Integer(A_Args[7])
fileTimeout := Integer(A_Args[8])

if !FileExist(saiExe) {
    MsgBox "SAI2 executable not found:`n" saiExe
    ExitApp 3
}
if !FileExist(srcSai2) {
    MsgBox "Temporary SAI2 file not found:`n" srcSai2
    ExitApp 4
}

SplitPath saiExe, &saiExeName

; Open the prepared SAI2 variant.
Run '"' saiExe '" "' srcSai2 '"'

if !WinWait("ahk_exe " saiExeName, , 20) {
    MsgBox "Timed out waiting for SAI2."
    ExitApp 5
}
WinActivate "ahk_exe " saiExeName
if !WinWaitActive("ahk_exe " saiExeName, , 10) {
    MsgBox "Could not activate SAI2."
    ExitApp 6
}
Sleep openWait

; This shortcut must be assigned inside SAI2 to:
; File -> Export as specified format -> .png (PNG)
Send exportHotkey

; We strongly recommend disabling SAI2's "Always use file viewer" so this is
; the normal Windows Save As dialog (#32770).
timeoutSec := dialogTimeout / 1000.0
if !WinWaitActive("ahk_class #32770", , timeoutSec) {
    MsgBox "No standard Save dialog appeared.`n`nCheck:`n1. SAI2 PNG export shortcut is set to " exportHotkey "`n2. File > Always use file viewer is OFF."
    ExitApp 7
}

dlg := WinGetID("A")
Sleep 200

; Standard Windows Save dialog: try its filename Edit control first.
setOk := false
for ctrlName in ["Edit1", "Edit2"] {
    try {
        ControlFocus ctrlName, "ahk_id " dlg
        ControlSetText outPng, ctrlName, "ahk_id " dlg
        setOk := true
        break
    }
}

if !setOk {
    ; Fallback: the filename field is normally focused when the dialog opens.
    Send "^a"
    SendText outPng
}
Sleep 150
Send "{Enter}"

; PNG options dialog usually follows. SAI2 remembers the last pixel-format
; choice; configure it manually once as 32bpp ARGB (with Alpha), then Enter is enough.
Sleep pngOptionWait
if WinActive("ahk_class #32770") {
    Send "{Enter}"
}

; Wait until the PNG really exists before closing the temporary document.
startTick := A_TickCount
while !FileExist(outPng) {
    if (A_TickCount - startTick > fileTimeout) {
        MsgBox "PNG was not created before timeout:`n" outPng
        ExitApp 8
    }
    Sleep 100
}

; Give disk writes a moment to finish.
Sleep 250

; Close the current temporary document through File > Close (Alt+F, C).
WinActivate "ahk_exe " saiExeName
WinWaitActive "ahk_exe " saiExeName, , 5
Send "!f"
Sleep 100
Send "c"

; SAI2 may regard the prepared temporary file as modified because its layer
; visibility differs from the state stored in the original document. The temp
; file is disposable, so if SAI2 asks whether to save it, deliberately choose
; No. In the Chinese UI the dialog title is "确认保存画布" and the No button
; has the N accelerator: 否(N).
if WinWaitActive("确认保存画布 ahk_exe " saiExeName, , 2) {
    Send "!n"
    Sleep 300
}

; Safety check: if the save-confirmation is still open, stop instead of
; accidentally saving or discarding some other document.
if WinExist("确认保存画布 ahk_exe " saiExeName) {
    MsgBox "Could not dismiss SAI2's save-confirmation dialog automatically.`nPlease click 否(N), then check export_one.ahk."
    ExitApp 9
}

ExitApp 0
