@echo off
REM Script pour démarrer l'application Django Portfolio Manager

echo 🚀 Demarrage du serveur Django...
echo.

REM Activer l'environnement virtuel
call .venv\Scripts\activate.bat

REM Lancer le serveur
python3 manage.py runserver 8000

echo.
echo ✓ Serveur arrete
