"""
Django settings for portfolio project.
"""

import os
from pathlib import Path

# Build paths inside the project
BASE_DIR = Path(__file__).resolve().parent.parent

# SECRET_KEY is derived from the master key file created on first launch
# (see trading_accounts/key_manager.py). DJANGO_SECRET_KEY env var overrides
# it for deployments that manage the signing key separately.
from trading_accounts.key_manager import get_django_secret_key

SECRET_KEY = get_django_secret_key()

# SECURITY WARNING: don't run with debug turned on in production!
# Defaults keep the local development experience; set DJANGO_DEBUG=0 and
# DJANGO_ALLOWED_HOSTS for deployments (see README "Déploiement sécurisé").
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")
    if host.strip()
]

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'accounts',
    'trading_accounts.apps.TradingAccountsConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'accounts.middleware.SessionInactivityMiddleware',
    'accounts.middleware.RedirectNonStaffFromAdminLoginMiddleware',
    'accounts.middleware.SetupWizardMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'portfolio.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'portfolio.wsgi.application'

# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.path.join(BASE_DIR, 'db.sqlite3'),
        # Background synchronization writes while the browser polls job status.
        # Give SQLite time to serialize short writes instead of failing requests.
        'OPTIONS': {'timeout': 30},
    }
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Internationalization
LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Europe/Paris'
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static')]

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Login redirect
LOGIN_REDIRECT_URL = 'trading_accounts:account_list'
LOGIN_URL = 'login'
LOGOUT_REDIRECT_URL = 'login'

# Session inactivity timeout in seconds. This server-side setting is the
# single source of truth and cannot be changed from the application UI.
SESSION_INACTIVITY_TIMEOUT_SECONDS = 10 * 60
SESSION_COOKIE_AGE = SESSION_INACTIVITY_TIMEOUT_SECONDS
SESSION_SAVE_EVERY_REQUEST = True
