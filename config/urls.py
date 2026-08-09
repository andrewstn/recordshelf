"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.urls import reverse_lazy
from django.contrib.auth.views import PasswordResetConfirmView
from django.views.generic import TemplateView
from django.conf import settings
from django.conf.urls.static import static
from users import views as user_views
from .views import robots_txt

urlpatterns = [
    path('admin/', admin.site.urls),
    path('robots.txt', robots_txt, name='robots_txt'),
    path('v/<uidb64>/<token>/', user_views.verify_email, name='verify_email_short'),
    path('r/<uidb64>/<token>/', PasswordResetConfirmView.as_view(
        template_name='registration/password_reset_confirm.html',
        success_url=reverse_lazy('password_reset_complete'),
    ), name='password_reset_confirm_short'),
    path('d/<uidb64>/<token>/', user_views.confirm_delete_account, name='confirm_delete_account_short'),
    path('share.png', user_views.site_share_image, name='site_share_image'),
    path('accounts/', include('users.urls')),
    path('collection/', include('collection.urls')),
    path('getting-started/', user_views.getting_started, name='getting_started'),
    path('', user_views.home, name='home'),
    path('terms/', TemplateView.as_view(template_name='terms.html'), name='terms'),
    path('support/', user_views.support_contact, name='support'),
]

# This allows Django to display uploaded profile pictures locally
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    # Add explicit routes to test error pages during development
    urlpatterns += [
        path('404/', TemplateView.as_view(template_name='404.html')),
        path('500/', TemplateView.as_view(template_name='500.html')),
    ]
