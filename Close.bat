@echo off
title Xoid

powershell -NoProfile -Command "Get-Process | Where-Object {$_.ProcessName -like '*python*'} | Stop-Process -Force" 2>nul


powershell -NoProfile -Command "Get-Process | Where-Object {$_.ProcessName -like '*Fortnite*' -or $_.ProcessName -like '*Epic*' -or $_.ProcessName -like '*EOS*' -or $_.ProcessName -like '*EasyAntiCheat*' -or $_.ProcessName -like '*BEService*' -or $_.ProcessName -like '*BEClient*'} | Stop-Process -Force" 2>nul


reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /t REG_SZ /d "" /f
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyOverride /t REG_SZ /d "" /f
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /t REG_SZ /d "" /f

powershell -NoProfile -Command "Add-Type -Namespace W -Name I -MemberDefinition '[System.Runtime.InteropServices.DllImport(\"wininet.dll\")] public static extern bool InternetSetOption(System.IntPtr h,int o,System.IntPtr b,int l);'; [W.I]::InternetSetOption([System.IntPtr]::Zero,39,[System.IntPtr]::Zero,0); [W.I]::InternetSetOption([System.IntPtr]::Zero,37,[System.IntPtr]::Zero,0)"
ipconfig /flushdns

timeout /t 2 >nul

cd /d "%~dp0"
exit