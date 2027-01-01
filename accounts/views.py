from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.shortcuts import render


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    redirect_authenticated_user = True


class CustomLogoutView(LogoutView):
    next_page = 'login'
    template_name = 'accounts/logout.html'


@login_required(login_url='login')
def dashboard(request):
    return render(request, 'accounts/dashboard.html')
