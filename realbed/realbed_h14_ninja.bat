@echo off
REM H14 PYTHON=ON ninja rebuild of lldb-dap + lldb (+ liblldb dep) (worker ade4-h2)
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul 2>&1
set NINJA="C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe"
cd /d D:\llvm-rnd\build
echo NINJA_START %DATE% %TIME%
%NINJA% lldb-dap lldb
echo NINJA_EXIT=%ERRORLEVEL%
echo NINJA_DONE %DATE% %TIME%
