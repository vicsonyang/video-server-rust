@echo off
rem Build helper: sets MSVC environment (link.exe/cl.exe) + cargo PATH, then runs cargo.
rem Usage:  build.cmd                  -> cargo build
rem         build.cmd build --release  -> cargo build --release
rem         build.cmd run              -> cargo run -- <args after -->
setlocal
cd /d "%~dp0"

set "VCVARS="
if exist "%ProgramFiles(x86)%\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%ProgramFiles(x86)%\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if not defined VCVARS if exist "%ProgramFiles%\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%ProgramFiles%\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if not defined VCVARS if exist "%ProgramFiles%\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%ProgramFiles%\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
if not defined VCVARS if exist "%ProgramFiles%\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat" set "VCVARS=%ProgramFiles%\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"

if defined VCVARS (
  call "%VCVARS%" >nul 2>&1
) else (
  echo [warn] vcvars64.bat not found; relying on existing PATH for link.exe
)

set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"

if "%~1"=="" (
  cargo build
) else (
  cargo %*
)
echo CARGO_EXIT=%ERRORLEVEL%
endlocal
