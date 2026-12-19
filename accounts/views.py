from django.views.generic import View
from django.shortcuts import render, redirect
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib.auth.decorators import login_required


class CustomLoginView(LoginView):
    template_name = 'accounts/login.html'
    redirect_authenticated_user = True


class CustomLogoutView(LogoutView):
    next_page = 'login'
    template_name = 'accounts/logout.html'


@login_required(login_url='login')
def dashboard(request):
    return render(request, 'accounts/dashboard.html')
