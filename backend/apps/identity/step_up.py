"""Seconde authentification du personnel (« step-up », L1-15) : un OTP SMS (même mécanisme que les autres codes)
ouvre une fenêtre courte, de durée configurable (`IdentitySettings.staff_step_up_minutes`), pendant laquelle les actions
sensibles du back-office sont permises. Aucune dépendance nouvelle ; le droit Django reste exigé en plus."""
import logging
from datetime import timedelta

from django.utils import timezone

from apps.common.exception_handler import CodedAPIException
from apps.moderation.services import record_audit

from .models import IdentitySettings, OtpCode, StaffStepUp

logger = logging.getLogger(__name__)

# Droits qui font d'un compte un membre du personnel concerné par la seconde authentification.
BACKOFFICE_PERMISSIONS = (
    'platform_core.change_featureflag', 'payments.view_finance_dashboard', 'payments.export_finance',
    'payments.change_refund',
)
RESEND_DELAY_SECONDS = 60


def is_backoffice_staff(user) -> bool:
    return bool(
        user is not None and user.is_authenticated and user.is_active
        and any(user.has_perm(perm) for perm in BACKOFFICE_PERMISSIONS)
    )


def step_up_minutes() -> int:
    return IdentitySettings.get_solo().staff_step_up_minutes


def get_valid_until(user):
    """Fin de validité de la seconde authentification, ou None si absente ou expirée."""
    if user is None or not getattr(user, 'pk', None):
        return None
    expires = StaffStepUp.objects.filter(user_id=user.pk).values_list('expires_at', flat=True).first()
    return expires if expires and expires > timezone.now() else None


def has_step_up(user) -> bool:
    return get_valid_until(user) is not None


def ensure_step_up(user) -> None:
    """Refuse (403 `second_factor_required`) tant que le membre n'a pas validé son OTP dans la fenêtre."""
    if not has_step_up(user):
        raise CodedAPIException("Seconde authentification requise.", 'second_factor_required', 403)


def request_step_up(user) -> None:
    """Envoie un code au numéro du compte. Un renvoi trop rapproché est refusé (429)."""
    if not is_backoffice_staff(user):
        raise CodedAPIException("Action réservée au personnel du back-office.", 'DENY_PERMISSION', 403)
    if not user.phone:
        raise CodedAPIException("Aucun numéro de téléphone n'est enregistré sur ce compte.", 'no_phone', 409)
    recent = OtpCode.objects.filter(
        phone=user.phone, purpose=OtpCode.PURPOSE_STAFF_STEP_UP,
        created_at__gt=timezone.now() - timedelta(seconds=RESEND_DELAY_SECONDS),
    ).exists()
    if recent:
        raise CodedAPIException("Un code vient d'être envoyé. Patientez avant d'en demander un autre.",
                                'otp_too_soon', 429, wait=RESEND_DELAY_SECONDS)
    from .sms import send_otp_sms

    _, code = OtpCode.issue(user.phone, OtpCode.PURPOSE_STAFF_STEP_UP)
    try:
        send_otp_sms(user.phone, code, OtpCode.PURPOSE_STAFF_STEP_UP)
    except Exception:  # passerelle SMS absente ou en panne : le code reste redemandable
        logger.exception("Échec d'envoi du SMS de seconde authentification.")


def confirm_step_up(user, code):
    """Vérifie le code et ouvre la fenêtre ; renvoie sa fin de validité."""
    if not is_backoffice_staff(user) or not user.phone:
        raise CodedAPIException("Action réservée au personnel du back-office.", 'DENY_PERMISSION', 403)
    otp = OtpCode.objects.filter(
        phone=user.phone, purpose=OtpCode.PURPOSE_STAFF_STEP_UP, is_used=False,
    ).order_by('-created_at').first()
    if otp is None:
        raise CodedAPIException("Code invalide. Demandez un nouveau code.", 'otp_invalid', 400)
    if otp.is_expired():
        raise CodedAPIException("Ce code a expiré. Demandez un nouveau code.", 'otp_expired', 400)
    if otp.attempts >= OtpCode.MAX_ATTEMPTS:
        raise CodedAPIException("Trop de tentatives. Demandez un nouveau code.", 'otp_attempts_exceeded', 429)
    if not isinstance(code, str) or not otp.verify(code.strip()):
        record_audit(user, 'STAFF_STEP_UP_FAILED', details="Code de seconde authentification refusé.")
        raise CodedAPIException("Code invalide.", 'otp_invalid', 400)
    expires = timezone.now() + timedelta(minutes=step_up_minutes())
    StaffStepUp.objects.update_or_create(user=user, defaults={'expires_at': expires})
    record_audit(user, 'STAFF_STEP_UP_OK', details="Seconde authentification validée.")
    return expires
