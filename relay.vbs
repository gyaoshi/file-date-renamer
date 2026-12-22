' RenameTime context-menu relay (runs under wscript, no window, no install).
'
' Why this exists: Explorer launches the registered command once PER selected
' item. Launching a full RenameTime.exe (a Python app) for each of 20 files
' would start 20 interpreter processes - slow and wasteful.
'
' This script is tiny (~50 ms). It only does two things:
'   1) writes the received path into its own file under
'      %APPDATA%\RenameTime\queue\ (unique file per call, no write races);
'   2) if no main process is running yet (relay.lock absent), starts
'      RenameTime.exe --drain once. Otherwise it just exits.
'
' The main process collects the whole queue after it goes quiet and handles
' every path in ONE process, no matter how many files were selected.
'
' NOTE: keep this file pure ASCII - wscript reads .vbs using the ANSI code page.

Option Explicit

Dim args, target, fso, sh, home, qdir, lockPath, exePath, queued, locked, i, f, tmpName, tmpPath, finalPath

Set args = WScript.Arguments
If args.Count < 1 Then WScript.Quit 0
target = Trim(args(0))
If Len(target) = 0 Then WScript.Quit 0

Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

' Same directory rule as the app: RENAMETIME_HOME if set, else %APPDATA%\RenameTime
home = sh.ExpandEnvironmentStrings("%RENAMETIME_HOME%")
If home = "%RENAMETIME_HOME%" Or Len(home) = 0 Then
    home = sh.ExpandEnvironmentStrings("%APPDATA%") & "\RenameTime"
End If

qdir = home & "\queue"
On Error Resume Next
If Not fso.FolderExists(home) Then fso.CreateFolder home
If Not fso.FolderExists(qdir) Then fso.CreateFolder qdir
On Error GoTo 0

' Write the path to a unique UTF-16 file (safe for any character, no locking).
' Write to a .part- temp file first, then rename it into place, so the main
' process never reads a half-written path.
queued = False
For i = 1 To 30
    On Error Resume Next
    tmpName = fso.GetTempName()
    tmpPath = qdir & "\" & ".part-" & tmpName
    finalPath = qdir & "\" & Left(tmpName, Len(tmpName) - 4) & ".q"
    Set f = fso.CreateTextFile(tmpPath, False, True)
    If Err.Number = 0 Then
        f.Write target
        f.Close
        fso.MoveFile tmpPath, finalPath
        If Err.Number = 0 Then
            queued = True
        End If
    End If
    If Not queued Then
        fso.DeleteFile tmpPath, True
    End If
    Err.Clear
    On Error GoTo 0
    If queued Then Exit For
Next
If Not queued Then WScript.Quit 1

' Only one relay wins relay.lock and launches the main process
lockPath = home & "\relay.lock"
locked = False
On Error Resume Next
If fso.FileExists(lockPath) Then
    ' Stale lock left by a crashed main process: treat as stale after 20 s
    If DateDiff("s", fso.GetFile(lockPath).DateLastModified, Now) > 20 Then
        fso.DeleteFile lockPath, True
    End If
End If
Set f = fso.CreateTextFile(lockPath, False)
If Err.Number = 0 Then
    f.Write "1"
    f.Close
    locked = True
End If
Err.Clear
On Error GoTo 0

If locked Then
    exePath = fso.GetParentFolderName(WScript.ScriptFullName) & "\RenameTime.exe"
    If fso.FileExists(exePath) Then
        sh.Run """" & exePath & """ --drain", 0, False
    Else
        On Error Resume Next
        fso.DeleteFile lockPath, True
        On Error GoTo 0
    End If
End If

WScript.Quit 0
