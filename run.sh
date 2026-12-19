#!/bin/bash
set -e

# Script pour démarrer l'application Django Portfolio Manager

echo "🚀 Démarrage du serveur Django..."
echo ""

# Activer l'environnement virtuel
source .venv/bin/activate

# Appliquer les migrations requises avant de lancer l'application
python3 manage.py migrate --noinput

# Lancer le serveur
python3 manage.py runserver 8000

echo ""
echo "✓ Serveur arrêté"
