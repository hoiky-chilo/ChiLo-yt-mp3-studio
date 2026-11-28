Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = dir

pyw = "pythonw"
If fso.FileExists(dir & "\.venv\Scripts\pythonw.exe") Then
    pyw = """" & dir & "\.venv\Scripts\pythonw.exe""""
End If

shell.Run pyw & " -X utf8 -m backend.server --host 127.0.0.1 --tailscale --port 8788", 0, False
WScript.Sleep 1500
MsgBox "ChiLo YT-MP3 Studio Background Engine is running!" & vbCrLf & ChrW(32972) & ChrW(26223) & ChrW(24341) & ChrW(25806) & ChrW(24050) & ChrW(26044) & ChrW(32972) & ChrW(26223) & ChrW(38748) & ChrW(38899) & ChrW(21855) & ChrW(21205) & ChrW(65281) & vbCrLf & vbCrLf & "Local UI: http://127.0.0.1:8788", 64, "ChiLo YT-MP3 Studio"
