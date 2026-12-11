@echo off
echo This will delete this bundle's app and MySQL data volumes.
set /p answer=Type DELETE to continue:
if not "%answer%"=="DELETE" exit /b 1
cd /d "%~dp0"
docker compose --env-file .env.docker -p museum_guide down -v
pause
