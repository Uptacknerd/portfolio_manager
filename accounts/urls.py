from django.urls import path

from .setup_views import SetupWizardView
from .views import CustomLoginView, CustomLogoutView, dashboard

urlpatterns = [
    path('login/', CustomLoginView.as_view(), name='login'),
    path('logout/', CustomLogoutView.as_view(), name='logout'),
    path('dashboard/', dashboard, name='dashboard'),
    path('setup/', SetupWizardView.as_view(), name='setup_wizard'),
    path('', dashboard, name='dashboard_redirect'),
]
