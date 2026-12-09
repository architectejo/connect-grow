"""Aide et support minimal (L1-21) : centre d'aide éditable en back-office, demandes de support et échanges.

Références inter-domaines par UUID. Aucune pièce d'identité ni mot de passe n'est jamais demandé."""
import secrets

from django.db import models

from apps.common.models import BaseModel, SingletonSettingsModel

DEFAULT_SAFETY_NOTICE = ("Ne nous envoyez jamais votre mot de passe, un code reçu par SMS ni une pièce d'identité. "
                         "Le personnel de Connecte+ ne vous les demandera jamais.")


class SupportSettings(SingletonSettingsModel):
    """Réglages administrables (règle 11)."""

    max_open_tickets_per_user = models.PositiveSmallIntegerField("demandes ouvertes maximales par compte", default=5)
    max_open_tickets_per_email = models.PositiveSmallIntegerField("demandes ouvertes maximales par e-mail visiteur", default=3)
    message_max_length = models.PositiveSmallIntegerField("longueur maximale d'un message", default=4000)
    max_messages_per_ticket = models.PositiveSmallIntegerField("messages maximaux par demande", default=100)
    safety_notice = models.TextField("avertissement affiché au demandeur", default=DEFAULT_SAFETY_NOTICE)

    class Meta:
        verbose_name = "réglages du support"
        verbose_name_plural = "réglages du support"


class HelpCategory(BaseModel):
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField("nom", max_length=120)
    position = models.PositiveSmallIntegerField("ordre", default=0)
    is_active = models.BooleanField("active", default=True)

    class Meta:
        ordering = ('position', 'name')
        verbose_name = "catégorie d'aide"
        verbose_name_plural = "catégories d'aide"

    def __str__(self):
        return self.name


class HelpArticle(BaseModel):
    category = models.ForeignKey(HelpCategory, on_delete=models.PROTECT, related_name='articles')
    slug = models.SlugField(max_length=120, unique=True)
    title = models.CharField("titre", max_length=200)
    summary = models.CharField("résumé", max_length=300, blank=True, default='')
    body = models.TextField("contenu")
    is_faq = models.BooleanField("question fréquente", default=False)
    is_published = models.BooleanField("publié", default=False)
    position = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        ordering = ('position', 'title')
        verbose_name = "article d'aide"
        verbose_name_plural = "articles d'aide"

    def __str__(self):
        return self.title


class SupportTicket(BaseModel):
    OPEN, IN_PROGRESS, RESOLVED, CLOSED = 'OPEN', 'IN_PROGRESS', 'RESOLVED', 'CLOSED'
    STATUS_CHOICES = ((OPEN, "Ouverte"), (IN_PROGRESS, "En cours"), (RESOLVED, "Résolue"), (CLOSED, "Fermée"))
    CATEGORY_CHOICES = (
        ('ACCOUNT', "Compte et connexion"), ('ORGANIZATION', "Organisation"), ('VERIFICATION', "Vérification"),
        ('PAYMENT', "Paiement et promotion"), ('TECHNICAL', "Problème technique"), ('OTHER', "Autre"),
    )

    reference = models.CharField(max_length=20, unique=True)
    user_id = models.UUIDField(null=True, blank=True, db_index=True)
    guest_email = models.EmailField(max_length=254, blank=True, default='')
    guest_token_hash = models.CharField(max_length=64, blank=True, default='')
    subject = models.CharField(max_length=150)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='OTHER')
    context = models.CharField(max_length=255, blank=True, default='')
    error_reference = models.CharField(max_length=64, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=OPEN, db_index=True)
    last_activity_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-last_activity_at',)
        verbose_name = "demande de support"
        verbose_name_plural = "demandes de support"

    def __str__(self):
        return f'{self.reference} ({self.status})'

    @staticmethod
    def new_reference():
        return 'SUP-' + secrets.token_hex(4).upper()


class SupportMessage(BaseModel):
    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name='messages')
    author_id = models.UUIDField(null=True, blank=True)
    is_staff = models.BooleanField(default=False)
    body = models.TextField()

    class Meta:
        ordering = ('created_at',)
        verbose_name = "message de support"
        verbose_name_plural = "messages de support"
