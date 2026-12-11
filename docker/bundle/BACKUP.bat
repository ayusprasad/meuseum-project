@echo off
cd /d "%~dp0"
if not exist backups mkdir backups
docker run --rm -v museum_guide_app_state:/state:ro -v "%cd%\backups":/backup alpine:3.22 tar -C /state -czf /backup/app_state.tar.gz .
docker run --rm -v museum_guide_mysql_state:/state:ro -v "%cd%\backups":/backup alpine:3.22 tar -C /state -czf /backup/mysql_state.tar.gz .
pause
