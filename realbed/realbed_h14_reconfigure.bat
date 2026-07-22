@echo off
REM H14 PYTHON=ON reconfigure of existing D:\llvm-rnd\build (worker ade4-h2)
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul 2>&1
set CMAKE="C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
%CMAKE% -S D:/llvm-rnd/llvm -B D:/llvm-rnd/build ^
  -DLLDB_ENABLE_PYTHON=ON ^
  -DSWIG_EXECUTABLE=C:/Users/user/ade-poc/swigwin-4.3.1/swig.exe ^
  -DPython3_EXECUTABLE=C:/Users/user/AppData/Local/Programs/Python/Python313/python.exe
echo RECONFIGURE_EXIT=%ERRORLEVEL%
