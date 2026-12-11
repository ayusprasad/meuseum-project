@echo off
if not exist "%~dp0backups\app_state.tar.gz" goto missing
if not exist "%~dp0backups\mysql_state.tar.gz" goto missing
echo Stop the stack before restoring these backup archives.
set /p answer=Type RESTORE to overwrite this bundle's current volumes:
if not "%answer%"=="RESTORE" exit /b 1
cd /d "%~dp0"
docker compose --env-file .env.docker -p museum_guide down
docker run --rm -v museum_guide_app_state:/state -v "%cd%\backups":/backup:ro alpine:3.22 sh -c "find /state -mindepth 1 -maxdepth 1 -exec rm -rf {} +; tar -C /state -xzf /backup/app_state.tar.gz"
if errorlevel 1 exit /b 1
docker run --rm -v museum_guide_mysql_state:/state -v "%cd%\backups":/backup:ro alpine:3.22 sh -c "find /state -mindepth 1 -maxdepth 1 -exec rm -rf {} +; tar -C /state -xzf /backup/mysql_state.tar.gz"
if errorlevel 1 exit /b 1
echo Restore complete. Run INSTALL_AND_RUN.bat to start.
pause
exit /b 0
:missing
echo Backup archives are missing from the backups folder.
pause
