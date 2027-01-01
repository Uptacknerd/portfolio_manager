from django.db import models


class SessionSettings(models.Model):
    """Read-only proxy for the server-side session configuration."""

    class Meta:
        managed = False
        verbose_name = "réglage de session"
        verbose_name_plural = "réglages de session"
