@echo off
setlocal
cd /d "%~dp0"

echo ============================================================
echo   预约窗口管理助手 v5 - 打包 EXE
echo ============================================================
echo.
echo 第一次打包需要联网安装 PyInstaller，大约 1-3 分钟。
echo 本脚本使用“文件夹版”打包（exe + _internal），启动更稳定。
echo.

set "PY=py -3"
where py.exe >nul 2>nul
if errorlevel 1 set "PY=python"

if not exist ".venv-build\Scripts\python.exe" (
    echo [1/4] 创建打包用虚拟环境...
    %PY% -m venv ".venv-build"
    if errorlevel 1 goto :fail
) else (
    echo [1/4] 已存在打包用虚拟环境。
)

echo [2/4] 安装 PyInstaller（使用国内镜像）...
".venv-build\Scripts\python.exe" -m pip install --no-input --disable-pip-version-check -i https://pypi.tuna.tsinghua.edu.cn/simple pyinstaller
if errorlevel 1 goto :fail

echo [3/4] 开始打包...
".venv-build\Scripts\pyinstaller.exe" --noconfirm --clean --windowed ^
    --name "预约窗口管理助手" ^
    --icon "素材\图标.ico" ^
    "预约窗口管理助手.py"
if errorlevel 1 goto :fail

if not exist "dist\预约窗口管理助手\预约窗口管理助手.exe" goto :fail

echo [4/4] 复制到程序目录...
copy /Y "dist\预约窗口管理助手\预约窗口管理助手.exe" "预约窗口管理助手.exe" >nul
if errorlevel 1 goto :fail
xcopy "dist\预约窗口管理助手\_internal\*" "_internal\" /E /I /Y /Q >nul
if errorlevel 1 goto :fail

echo.
echo 打包完成：%~dp0预约窗口管理助手.exe
echo 注意：_internal 文件夹必须和 exe 放在一起，不能单独复制 exe。
echo 以后双击“启动预约助手.bat”会优先启动这个 EXE。
echo.
pause
exit /b 0

:fail
echo.
echo 打包失败，请检查上面的错误信息。
echo 常见原因：没有联网、Python 未安装、EXE 正在运行导致无法覆盖。
echo.
pause
exit /b 1
