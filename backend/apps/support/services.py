"""Logique métier de l'aide et du support (L1-21). Les vues restent fines.

Un demandeur ne voit que ses demandes (même 404 pour une demande étrangère). Le personnel agit d'après des droits
Django (groupe « Support » de `setup_roles`), jamais d'après `is_staff` seul. Chaque action du personnel est journalisée."""
import hashlib
import hmac
import secrets

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.common.exception_handler import CodedAPIException
from apps.moderation.services import record_audit
from apps.platform_core.services import publish_event

from .models import HelpArticle, HelpCategory, SupportMessage, SupportSettings, SupportTicket

PERM_VIEW = 'support.view_supportticket'
PERM_REPLY = 'support.add_supportmessage'
PERM_STATUS = 'support.change_supportticket'
ACTIVE_STATUSES = (SupportTicket.OPEN, SupportTicket.IN_PROGRESS, SupportTicket.RESOLVED)
OPEN_STATUSES = (SupportTicket.OPEN, SupportTicket.IN_PROGRESS)
SEARCH_MAX = 100


def get_settings() -> SupportSettings:
    return SupportSettings.get_solo()


# --- Centre d'aide (public) --------------------------------------------------------------------

def help_categories():
    from django.db.models import Count

    return HelpCategory.objects.filter(is_active=True).annotate(
        article_count=Count('articles', filter=Q(articles__is_published=True)))


def help_articles(category_slug=None, query=None, faq=False):
    queryset = HelpArticle.objects.filter(is_published=True, category__is_active=True).select_related('category')
    if category_slug:
        queryset = queryset.filter(category__slug=category_slug)
    if faq:
        queryset = queryset.filter(is_faq=True)
    query = (query or '').strip()[:SEARCH_MAX]
    if query:
        queryset = queryset.filter(Q(title__icontains=query) | Q(summary__icontains=query) | Q(body__icontains=query))
    return queryset


def get_article(slug) -> HelpArticle:
    article = HelpArticle.objects.filter(slug=slug, is_published=True, category__is_active=True).select_related('category').first()
    if article is None:
        raise NotFound("Article introuvable.")
    return article


def config() -> dict:
    s = get_settings()
    return {
        'ticket_categories': [{'code': c, 'label': str(l)} for c, l in SupportTicket.CATEGORY_CHOICES],
        'safety_notice': s.safety_notice,
        'message_max_length': s.message_max_length,
    }


# --- Demandeur ---------------------------------------------------------------------------------

def _hash(token) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _clean_body(body) -> str:
    body = (body or '').strip()
    limit = get_settings().message_max_length
    if not body:
        raise ValidationError({'body': ["Le message est obligatoire."]})
    if len(body) > limit:
        raise ValidationError({'body': [f"Le message est trop long ({limit} caractères au plus)."]})
    return body


def create_ticket(user, *, subject, category, body, context='', error_reference='', email=''):
    """Ouvre une demande. Retourne `(ticket, token)` : `token` n'existe que pour un visiteur (affiché une seule fois)."""
    body = _clean_body(body)
    settings_ = get_settings()
    authenticated = bool(user and user.is_authenticated)
    email = (email or '').strip().lower()
    if not authenticated and not email:
        raise ValidationError({'email': ["Indiquez une adresse e-mail pour suivre votre demande."]})
    token = None if authenticated else secrets.token_urlsafe(24)
    with transaction.atomic():
        if authenticated:
            open_count = SupportTicket.objects.filter(user_id=user.pk, status__in=OPEN_STATUSES).count()
            limit = settings_.max_open_tickets_per_user
        else:
            open_count = SupportTicket.objects.filter(user_id__isnull=True, guest_email=email, status__in=OPEN_STATUSES).count()
            limit = settings_.max_open_tickets_per_email
        if open_count >= limit:
            raise CodedAPIException("Vous avez déjà des demandes en cours : attendez une réponse avant d'en ouvrir une autre.",
                                    'support_too_many_open', 429)
        ticket = SupportTicket.objects.create(
            reference=SupportTicket.new_reference(), user_id=user.pk if authenticated else None,
            guest_email='' if authenticated else email, guest_token_hash=_hash(token) if token else '',
            subject=subject, category=category, context=context, error_reference=error_reference)
        SupportMessage.objects.create(ticket=ticket, author_id=user.pk if authenticated else None, body=body)
    return ticket, token


def tickets_of(user):
    return SupportTicket.objects.filter(user_id=user.pk)


def get_own_ticket(user, ticket_id) -> SupportTicket:
    ticket = SupportTicket.objects.filter(pk=ticket_id, user_id=user.pk).first()
    if ticket is None:
        raise NotFound("Demande introuvable.")
    return ticket


def get_guest_ticket(ticket_id, token) -> SupportTicket:
    ticket = SupportTicket.objects.filter(pk=ticket_id, user_id__isnull=True).exclude(guest_token_hash='').first()
    if ticket is None or not token or not hmac.compare_digest(ticket.guest_token_hash, _hash(token)):
        raise NotFound("Demande introuvable.")
    return ticket


def messages_of(ticket):
    return ticket.messages.all()


def _add_requester_message(ticket, author_id, body) -> SupportMessage:
    body = _clean_body(body)
    with transaction.atomic():
        ticket = SupportTicket.objects.select_for_update().get(pk=ticket.pk)
        if ticket.status == SupportTicket.CLOSED:
            raise CodedAPIException("Cette demande est fermée : ouvrez-en une nouvelle.", 'support_ticket_closed', 409)
        if ticket.messages.count() >= get_settings().max_messages_per_ticket:
            raise CodedAPIException("Cette demande a atteint son nombre maximal de messages.", 'support_too_many_messages', 409)
        message = SupportMessage.objects.create(ticket=ticket, author_id=author_id, body=body)
        ticket.status = SupportTicket.OPEN
        ticket.closed_at = None
        ticket.last_activity_at = timezone.now()
        ticket.save(update_fields=['status', 'closed_at', 'last_activity_at', 'updated_at'])
    return message


def post_message(user, ticket_id, body) -> SupportMessage:
    return _add_requester_message(get_own_ticket(user, ticket_id), user.pk, body)


def post_guest_message(ticket_id, token, body) -> SupportMessage:
    return _add_requester_message(get_guest_ticket(ticket_id, token), None, body)


def close_ticket(user, ticket_id) -> SupportTicket:
    ticket = get_own_ticket(user, ticket_id)
    if ticket.status != SupportTicket.CLOSED:
        ticket.status = SupportTicket.CLOSED
        ticket.closed_at = timezone.now()
        ticket.save(update_fields=['status', 'closed_at', 'updated_at'])
    return ticket


# --- Personnel ---------------------------------------------------------------------------------

def _require(user, perm):
    if not (user and user.is_authenticated and user.is_active and user.has_perm(perm)):
        raise PermissionDenied("Vous n'avez pas le droit d'effectuer cette action.")


def can_view_staff(user) -> bool:
    return bool(user and user.is_authenticated and user.is_active and user.has_perm(PERM_VIEW))


def staff_tickets(user, status=None, category=None, query=None):
    _require(user, PERM_VIEW)
    queryset = SupportTicket.objects.all()
    if status in dict(SupportTicket.STATUS_CHOICES):
        queryset = queryset.filter(status=status)
    if category in dict(SupportTicket.CATEGORY_CHOICES):
        queryset = queryset.filter(category=category)
    query = (query or '').strip()[:SEARCH_MAX]
    if query:
        queryset = queryset.filter(Q(reference__icontains=query) | Q(subject__icontains=query))
    return queryset


def staff_ticket(user, ticket_id) -> SupportTicket:
    _require(user, PERM_VIEW)
    ticket = SupportTicket.objects.filter(pk=ticket_id).first()
    if ticket is None:
        raise NotFound("Demande introuvable.")
    return ticket


def _notify(ticket, change, message=None):
    if ticket.user_id is None:
        return  # visiteur : pas de compte à notifier (il consulte sa demande avec son jeton)
    publish_event('support.ticket_updated', aggregate_type='support_ticket', aggregate_id=ticket.pk, payload={
        'ticket_id': str(ticket.pk), 'user_id': str(ticket.user_id), 'change': change,
        'status': ticket.status, 'message_id': str(message.pk) if message else None})


def staff_reply(user, ticket_id, body) -> SupportMessage:
    _require(user, PERM_REPLY)
    body = _clean_body(body)
    with transaction.atomic():
        ticket = SupportTicket.objects.select_for_update().filter(pk=ticket_id).first()
        if ticket is None:
            raise NotFound("Demande introuvable.")
        if ticket.status == SupportTicket.CLOSED:
            raise CodedAPIException("Cette demande est fermée.", 'support_ticket_closed', 409)
        message = SupportMessage.objects.create(ticket=ticket, author_id=user.pk, is_staff=True, body=body)
        if ticket.status == SupportTicket.OPEN:
            ticket.status = SupportTicket.IN_PROGRESS
        ticket.last_activity_at = timezone.now()
        ticket.save(update_fields=['status', 'last_activity_at', 'updated_at'])
        record_audit(user, 'SUPPORT_REPLIED', target=ticket, details=f'reference={ticket.reference}')
        _notify(ticket, 'reply', message)
    return message


def staff_set_status(user, ticket_id, status) -> SupportTicket:
    _require(user, PERM_STATUS)
    if status not in dict(SupportTicket.STATUS_CHOICES):
        raise ValidationError({'status': ["Statut inconnu."]})
    with transaction.atomic():
        ticket = SupportTicket.objects.select_for_update().filter(pk=ticket_id).first()
        if ticket is None:
            raise NotFound("Demande introuvable.")
        previous = ticket.status
        if previous == status:
            return ticket
        ticket.status = status
        ticket.closed_at = timezone.now() if status == SupportTicket.CLOSED else None
        ticket.last_activity_at = timezone.now()
        ticket.save(update_fields=['status', 'closed_at', 'last_activity_at', 'updated_at'])
        record_audit(user, 'SUPPORT_STATUS_CHANGED', target=ticket, details=f'{previous}->{status} reference={ticket.reference}')
        _notify(ticket, 'status')
    return ticket
