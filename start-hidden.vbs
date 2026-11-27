Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = dir

pyw = "pythonw"
If fso.FileExists(dir & "\.venv\Scripts\pythonw.exe") Then
    pyw = """" & dir & "\.venv\Scripts\pythonw.exe"""
End If

shell.Run pyw & " -m backend.server --host 127.0.0.1 --tailscale --port 8788", 0, False
WScript.Sleep 1500
MsgBox "ChiLo YT-MP3 Studio Background Engine is running!" & vbCrLf & "背景引擎已於背景靜音啟動！" & vbCrLf & vbCrLf & "• Local / 本機介面: http://127.0.0.1:8788" & vbCrLf & "• You can now click [🎵 1-Click MP3] directly on YouTube!", 64, "ChiLo YT-MP3 Studio"
