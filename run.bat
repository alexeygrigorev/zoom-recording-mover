@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "APP_DIR=%LOCALAPPDATA%\ZoomPodcastUpload"
if not exist "%APP_DIR%" mkdir "%APP_DIR%" || exit /b 1
set "PYTHONUTF8=1"
>>"%APP_DIR%\upload.log" echo [%date% %time%] Starting Zoom podcast upload
python run.py %* >>"%APP_DIR%\upload.log" 2>&1
set "UPLOAD_RESULT=%ERRORLEVEL%"
>>"%APP_DIR%\upload.log" echo [%date% %time%] Finished with exit code %UPLOAD_RESULT%
exit /b %UPLOAD_RESULT%
