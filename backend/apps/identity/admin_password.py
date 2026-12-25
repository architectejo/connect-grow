"""Page `/admin/password_change/` : le membre du personnel change son propre mot de passe.

Remplace la vue de Django, dont le formulaire enregistre le compte entier et laisse ouvertes les sessions de l'API."""
from django.contrib import admin, messages
from django.contrib.admin.forms import AdminPasswordChangeForm
from django.contrib.auth import logout
from django.contrib.auth.views import PasswordChangeView
from django.shortcuts import redirect
from django.urls import reverse
from rest_framework.exceptions import AuthenticationFailed

from . import services


class AccountPasswordChangeForm(AdminPasswordChangeForm):
    def save(self, commit=True):
        services.change_password(self.user, self.cleaned_data['new_password1'], source='admin')
        return self.user


class AccountPasswordChangeView(PasswordChangeView):
    form_class = AccountPasswordChangeForm

    def form_valid(self, form):
        """La session d'admin en cours est conservée par la vue de Django ; les autres sont fermées."""
        try:
            return super().form_valid(form)
        except AuthenticationFailed as exc:  # compte supprimé entre-temps
            logout(self.request)
            messages.error(self.request, str(exc.detail))
            return redirect('admin:login')


@admin.site.admin_view
def admin_password_change(request):
    """Mêmes réglages que `AdminSite.password_change` (menu, titre, page de confirmation)."""
    request.current_app = admin.site.name
    return AccountPasswordChangeView.as_view(
        success_url=reverse('admin:password_change_done', current_app=admin.site.name),
        extra_context=admin.site.each_context(request),
    )(request)
