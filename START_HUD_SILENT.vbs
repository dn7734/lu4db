Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.Run "pyw """ & rootDir & "\app\server.py""", 0, False
WScript.Sleep 1500
WshShell.Run """http://127.0.0.1:5000""", 1, False
WshShell.Run "pyw """ & rootDir & "\app\lu4_hud_overlay.py""", 0, False
