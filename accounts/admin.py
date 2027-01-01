from django.contrib import admin
from django.template.response import TemplateResponse

from accounts.models import SessionSettings


@admin.register(SessionSettings)
class SessionSettingsAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    def has_module_permission(self, request):
        return request.user.is_staff

    def changelist_view(self, request, extra_context=None):
        from django.conf import settings

        context = {
            **self.admin_site.each_context(request),
            "opts": self.opts,
            "title": "Réglages de session",
            "session_timeout_seconds": settings.SESSION_INACTIVITY_TIMEOUT_SECONDS,
            "session_timeout_minutes": (
                settings.SESSION_INACTIVITY_TIMEOUT_SECONDS // 60
            ),
        }
        context.update(extra_context or {})
        return TemplateResponse(
            request,
            "admin/accounts/session_settings/change_list.html",
            context,
        )
