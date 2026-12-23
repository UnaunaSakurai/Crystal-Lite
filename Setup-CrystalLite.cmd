@echo off
setlocal DisableDelayedExpansion
set "CL_ROOT=%~dp0"
set "CL_SETUP=%~dp0setup\prepare.py"
if not exist "%CL_SETUP%" goto missing
if exist "%CL_ROOT%bin\worker\mace_worker.py" goto start
if exist "%CL_ROOT%worker\mace_worker.py" goto start
:missing
echo Extract Setup-CrystalLite.cmd and setup together beside bin or inside bin.
set "RC=1"
goto finish

:start
echo Crystal Lite - checking Python and the MACE CPU worker...
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$base=Join-Path $env:LOCALAPPDATA 'CrystalLite\MACE';" ^
  "$runtime=Join-Path $base 'cpython-3.12.13-20260728';" ^
  "$private=Join-Path $runtime 'python\python.exe';" ^
  "$saved=(Get-ItemProperty -LiteralPath 'HKCU:\Software\CrystalLite\CrystalLite\mace' -ErrorAction SilentlyContinue).python;" ^
  "$paths=@($env:LITE_MACE_PYTHON,$saved,($env:USERPROFILE+'\crystal-mace\Scripts\python.exe'),($env:VIRTUAL_ENV+'\Scripts\python.exe'),($env:CONDA_PREFIX+'\python.exe'),$private);" ^
  "foreach($reg in 'HKCU:','HKLM:') { $paths+=(Get-ItemProperty -LiteralPath ($reg+'\Software\Python\PythonCore\3.12\InstallPath') -ErrorAction SilentlyContinue).ExecutablePath };" ^
  "$paths+=@(($env:LOCALAPPDATA+'\Programs\Python\Python312\python.exe'),($env:ProgramFiles+'\Python312\python.exe'),($env:USERPROFILE+'\anaconda3\python.exe'),($env:USERPROFILE+'\miniconda3\python.exe'));" ^
  "$py=Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1;" ^
  "if($py -and $py.Source -notlike '*\WindowsApps\*') { $env:PYLAUNCHER_ALLOW_INSTALL=$null; $paths+=(& $py.Source -3.12 -I -S -c 'import sys; print(sys.executable)') };" ^
  "$paths+=@(Get-Command python.exe -All -CommandType Application -ErrorAction SilentlyContinue | ForEach-Object { $_.Source });" ^
  "$paths=@($paths | Where-Object { $_ -and $_ -match '^[A-Za-z]:[\\/]' -and $_ -notlike '*\WindowsApps\*' -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -Unique);" ^
  "function RunSetup($exe) { & $exe -I -B -u -X utf8 $env:CL_SETUP @paths; if($LASTEXITCODE -ne 12) { exit $LASTEXITCODE } };" ^
  "foreach($exe in $paths) {" ^
  "  try { $version=& $exe -I -B -S -c 'import sys,sysconfig; print(sys.implementation.name,sys.version_info.major,sys.version_info.minor,sysconfig.get_platform())' } catch { continue };" ^
  "  if($LASTEXITCODE -eq 0 -and $version -eq 'cpython 3 12 win-amd64') { RunSetup $exe }" ^
  "};" ^
  "if(Test-Path -LiteralPath $runtime) { throw ('Unusable private runtime: '+$runtime) };" ^
  "Write-Host 'Fetching private CPython 3.12 x64 from Astral...';" ^
  "$url='https://github.com/astral-sh/python-build-standalone/releases/download/20260728/cpython-3.12.13+20260728-x86_64-pc-windows-msvc-install_only_stripped.tar.gz';" ^
  "$hash='242b94b37682ac55f9bf9eb624348dc8d17c64f74f56028104545ea3ffe35e26';" ^
  "$tmp=Join-Path $base ([guid]::NewGuid().ToString());" ^
  "[IO.Directory]::CreateDirectory($tmp) | Out-Null;" ^
  "try {" ^
  "  $archive=Join-Path $tmp 'cpython.tar.gz';" ^
  "  & ($env:SystemRoot+'\System32\curl.exe') --fail --location --proto '=https' --retry 2 --output $archive $url;" ^
  "  if($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $hash) { throw 'CPython download or SHA-256 check failed' };" ^
  "  & ($env:SystemRoot+'\System32\tar.exe') -xzf $archive -C $tmp;" ^
  "  if($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath ($tmp+'\python\python.exe'))) { throw 'CPython extraction failed' };" ^
  "  Remove-Item -LiteralPath $archive; [IO.Directory]::Move($tmp,$runtime)" ^
  "} finally { if(Test-Path -LiteralPath $tmp) { Remove-Item -Recurse -Force -LiteralPath $tmp } };" ^
  "RunSetup $private; exit 12"
set "RC=%ERRORLEVEL%"
:finish
if "%RC%"=="0" (echo Setup complete. Restart Crystal Lite.) else (echo Setup failed. Check messages above.)
if /I not "%~1"=="--no-pause" pause
exit /b %RC%
