Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
batchPath = fs.BuildPath(fs.GetParentFolderName(WScript.ScriptFullName), "run.bat")
WScript.Quit shell.Run("cmd.exe /d /c " & Chr(34) & Chr(34) & batchPath & Chr(34) & Chr(34), 0, True)
