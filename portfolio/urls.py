"""
URL configuration for portfolio project.
"""
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', RedirectView.as_view(url='login/', permanent=False)),
    path('', include('accounts.urls')),
    path('', include('trading_accounts.urls')),
]
