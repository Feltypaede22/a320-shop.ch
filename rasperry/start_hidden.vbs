' =============================================================================
' Home Cockpit – MSFS Telemetrie lautlos starten (kein CMD-Fenster)
' Doppelklick oder Autostart:  wscript.exe start_hidden.vbs
' =============================================================================
Option Explicit

Dim sh, fso, root, pythonw, script, venvPythonw, cmd
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

root = fso.GetParentFolderName(WScript.ScriptFullName)
script = root & "\pc_msfs_telemetry.py"
venvPythonw = root & "\.venv\Scripts\pythonw.exe"

If fso.FileExists(venvPythonw) Then
  pythonw = venvPythonw
Else
  ' Fallback: pythonw aus PATH
  pythonw = "pythonw.exe"
End If

If Not fso.FileExists(script) Then
  WScript.Echo "Nicht gefunden: " & script
  WScript.Quit 1
End If

' 0 = verstecktes Fenster, False = nicht warten
cmd = """" & pythonw & """ """ & script & """"
sh.CurrentDirectory = root
sh.Run cmd, 0, False
