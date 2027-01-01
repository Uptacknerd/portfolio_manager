#!/usr/bin/env python
"""
Script pour créer l'utilisateur admin/admin si celui-ci n'existe pas déjà.
"""
import os

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'portfolio.settings')
django.setup()

from django.contrib.auth.models import User


def setup_admin():
    """Crée l'utilisateur admin si celui-ci n'existe pas."""
    if not User.objects.filter(username='admin').exists():
        User.objects.create_superuser(
            username='admin',
            email='admin@example.com',
            password='admin'
        )
        print("✓ Utilisateur admin créé avec succès!")
        print("  Identifiant: admin")
        print("  Mot de passe: admin")
    else:
        print("✓ L'utilisateur admin existe déjà.")

if __name__ == '__main__':
    setup_admin()
