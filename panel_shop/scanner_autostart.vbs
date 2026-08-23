' SkyPanel Scanner — stiller Start (kein Konsolenfenster)
Option Explicit
Dim sh, here, pyw, script
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
pyw = "C:\Users\skytycoon\AppData\Local\Programs\Python\Python312\pythonw.exe"
script = here & "\lager_scanner.py"
sh.CurrentDirectory = here
sh.Run """" & pyw & """ """ & script & """ --autostart", 0, False
