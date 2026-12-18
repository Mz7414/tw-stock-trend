@echo off
chcp 65001 >nul
if "%JAVA_HOME%"=="" set "JAVA_HOME=C:\Program Files\Android\Android Studio\jbr"
if "%ANDROID_HOME%"=="" set "ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk"
set "ADB=%ANDROID_HOME%\platform-tools\adb.exe"
set "PYTHONUTF8=1"

cd /d "%~dp0"
echo === 1. 正在同步共用 Python 核心並編譯 Android APK（Galaxy S24 ARM64 / 16KB對齊）===
call gradlew.bat assembleDebug --no-daemon
if errorlevel 1 (
    echo [錯誤] 編譯失敗，請檢查上方訊息。
    pause
    exit /b 1
)

echo.
echo === 2. 偵測已透過 USB 連線的 Galaxy S24 ===
"%ADB%" devices
echo.
echo === 3. 正在安裝至手機並啟動 App ===
"%ADB%" install -r "app\build\outputs\apk\debug\app-debug.apk"
if errorlevel 1 (
    echo [提示] 尚未偵測到手機或未授權 USB 偵錯；APK 已產出於：
    echo        %~dp0app\build\outputs\apk\debug\app-debug.apk
    pause
    exit /b 1
)
"%ADB%" shell am start -n com.tw4d.tracker/.MainActivity
echo === 完成！已在您的 Galaxy S24 啟動「趨勢股挑選」App ===
pause
