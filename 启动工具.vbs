' SoundRoute hidden launcher: starts the server with pythonw.exe, no console window.
Option Explicit
Dim sh, fso, dir, pyw, ex, args, a
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)

pyw = ""
On Error Resume Next
Set ex = sh.Exec("python -c ""import os,sys;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))""")
If Err.Number = 0 Then pyw = Trim(ex.StdOut.ReadAll())
On Error GoTo 0
pyw = Replace(pyw, vbCr, "")
pyw = Replace(pyw, vbLf, "")
pyw = Trim(pyw)
If Not fso.FileExists(pyw) Then pyw = ""

If pyw <> "" Then
  args = ""
  For Each a In WScript.Arguments
    args = args & " " & a
  Next
  sh.CurrentDirectory = dir
  sh.Run """" & pyw & """ """ & fso.BuildPath(dir, "server.py") & """" & args, 0, False
End If
