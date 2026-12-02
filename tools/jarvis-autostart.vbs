' Jarvis autostart - put a copy (or shortcut) of this file in your Startup folder:
'   press Win+R, type  shell:startup  and press Enter, then paste it there.
' At every sign-in it starts, quietly and only if not already running:
'   1. Ubuntu (WSL) kept alive in the background, so the GitHub runner "zangetsu-wan" stays online
'   2. ComfyUI Desktop (video + images)
'   3. VoiceStudio (the two cloned host voices)
Option Explicit
Dim sh, fso, wmi, lad
Set sh  = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
lad = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%")

Function Running(exe)
  Running = (wmi.ExecQuery("SELECT * FROM Win32_Process WHERE Name='" & exe & "'").Count > 0)
End Function

Sub StartApp(exe, paths)
  Dim p
  If Running(exe) Then Exit Sub
  For Each p In paths
    If fso.FileExists(p) Then
      sh.Run """" & p & """", 7, False   ' 7 = start minimized
      Exit Sub
    End If
  Next
End Sub

' 1. Ubuntu stays up (hidden window). "sleep infinity" keeps WSL from shutting down.
sh.Run "wsl.exe -d Ubuntu --exec sleep infinity", 0, False

' 2. ComfyUI Desktop
StartApp "Comfy Desktop.exe", Array("G:\Jarvis Wan2.2\Comfy Desktop\Comfy Desktop.exe")

' 3. VoiceStudio (usual per-user install locations)
WScript.Sleep 20000   ' let ComfyUI grab the GPU first
StartApp "VoiceStudio.exe", Array(lad & "\Programs\VoiceStudio\VoiceStudio.exe", "C:\Program Files\VoiceStudio\VoiceStudio.exe")
