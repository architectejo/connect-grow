"""Événements et billetterie (DEMO-D, CDC §3.10).

Références vers les autres domaines : des UUID, sans clé étrangère (organisateur, ville, commune, comptes, paiement).
États indépendants (règle 8) : événement, commande et billet ont chacun leurs statuts ; le paiement et le
remboursement restent dans `payments`. Aucun champ de commission ni de solde (règles 6 et 9).
"""
import secrets

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.text import slugify

from apps.catalog import services as catalog_services
from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.common.images import sanitize_uploaded_field, validate_image_pixels, validate_image_upload_size
from apps.common.models import BaseModel, SingletonSettingsModel

ORGANIZER_CHOICES = ((CONTEXT_ORGANIZATION, "Organisation"), (CONTEXT_PROVIDER, "Prestataire individuel"))
CURRENCY_CHOICES = (('USD', 'USD'), ('CDF', 'CDF'))
_BASE32 = 'ABCDEFGHJKMNPQRSTVWXYZ23456789'


def new_ticket_code():
    return 'TKT-' + ''.join(secrets.choice(_BASE32) for _ in range(8))


class EventsSettings(SingletonSettingsModel):
    """Réglages et interrupteur de la billetterie, modifiables dans le back-office (règle 11)."""

    ticketing_enabled = models.BooleanField(
        "Billetterie ouverte", default=True, help_text="Interrupteur : vente et inscription aux billets.",
    )
    reservation_minutes = models.PositiveSmallIntegerField(
        "Durée de réservation (minutes)", default=15, validators=[MinValueValidator(1), MaxValueValidator(120)],
        help_text="Durée de réservation d'une place non payée.",
    )
    max_tickets_per_order = models.PositiveSmallIntegerField(
        "Maximum de billets par commande", default=10, validators=[MinValueValidator(1), MaxValueValidator(100)],
    )
    default_max_per_order = models.PositiveSmallIntegerField(
        "Plafond par défaut d'un nouveau type de billets", default=5,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Plafond de billets par commande donné à un nouveau type de billets quand l'organisateur n'en choisit "
                  "pas. Ramené au maximum par commande s'il le dépasse ; les types existants ne changent pas.",
    )
    max_pending_orders = models.PositiveSmallIntegerField(
        "Maximum de commandes en attente", default=3, validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Commandes en attente de paiement par compte et par événement.",
    )
    max_ticket_types = models.PositiveSmallIntegerField(
        "Maximum de types de billets par événement", default=10, validators=[MinValueValidator(1), MaxValueValidator(50)],
    )
    check_in_opens_hours_before = models.PositiveSmallIntegerField(
        "Ouverture du contrôle avant le début (heures)", default=12,
        validators=[MinValueValidator(1), MaxValueValidator(72)],
        help_text="Les scans à l'entrée sont refusés plus de N heures avant le début (le billet n'est pas consommé).",
    )

    trash_retention_days = models.PositiveSmallIntegerField(
        "Conservation dans la corbeille (jours)", default=30,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Un événement resté plus longtemps dans la corbeille est supprimé définitivement la nuit suivante. Le "
                  "délai s'applique aussi aux événements qui y sont déjà.",
    )
    verify_per_hour_per_account = models.PositiveIntegerField(
        "Vérifications de billets par compte et par heure", default=600,
        validators=[MinValueValidator(1), MaxValueValidator(100000)],
        help_text="Vérifications d'authenticité de billets (sans validation d'entrée) par compte et par heure.",
    )

    max_staff_per_event = models.PositiveSmallIntegerField(
        "Contrôleurs désignés par événement", default=20, validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Maximum de membres désignés au contrôle d'un événement. Le baisser ne retire personne : il bloque les "
                  "ajouts.",
    )
    check_in_listed_hours_after = models.PositiveSmallIntegerField(
        "Contrôle par désignation après la fin (heures)", default=12,
        validators=[MinValueValidator(1), MaxValueValidator(72)],
        help_text="Après la fin d'un événement, durée pendant laquelle un membre désigné peut encore le contrôler et le "
                  "voit dans « Mes contrôles ». Ne concerne pas le contrôle permis par un rôle.",
    )

    class Meta:
        verbose_name = "réglages de la billetterie"
        verbose_name_plural = "réglages de la billetterie"

    def __str__(self):
        return "Réglages de la billetterie"

    @property
    def effective_default_max_per_order(self):
        """Plafond par défaut d'un nouveau type de billets, jamais au-dessus du maximum par commande."""
        return min(self.default_max_per_order, self.max_tickets_per_order)


def ticket_type_default_max_per_order():
    """Défaut de `TicketType.max_per_order`, lu dans les réglages.

    Ne pas renommer ni supprimer : la migration 0004 désigne cette fonction. Une migration de données qui crée un
    `TicketType` doit fournir `max_per_order` explicitement : `get_solo()` lit le modèle actuel, dont certaines
    colonnes peuvent ne pas exister encore à ce stade des migrations.
    """
    return EventsSettings.get_solo().effective_default_max_per_order


class EventCategory(BaseModel):
    """Catégorie d'événements, gérée dans le back-office (règle 11).

    Le nom est unique sans tenir compte de la casse : `name_key` est calculée en Python par `save()`, car SQLite et MySQL
    ne comparent pas la casse de la même façon. `QuerySet.update()` et `bulk_create()` ne la recalculent pas.
    """

    name = models.CharField("Nom", max_length=100)
    name_key = models.CharField(max_length=300, unique=True, editable=False)  # `casefold()` allonge au plus d'un facteur 3
    slug = models.SlugField(
        "Identifiant dans les liens", max_length=100, unique=True, blank=True,
        help_text="Déduit du nom s'il est vide. Ne change plus après la création.",
    )
    description = models.CharField("Description courte", max_length=255, blank=True, default='')
    position = models.PositiveSmallIntegerField(
        "Ordre d'affichage", default=0, help_text="Les plus petits nombres d'abord, puis l'ordre alphabétique.",
    )
    is_active = models.BooleanField(
        "Proposée", default=True,
        help_text="Décochée : la catégorie n'est plus proposée ; les événements qui la portent la gardent.",
    )

    class Meta:
        verbose_name = "catégorie d'événements"
        verbose_name_plural = "catégories d'événements"
        ordering = ['position', 'name']

    def _normalize(self):
        self.name = ' '.join((self.name or '').split())
        self.name_key = catalog_services.normalize_key(self.name)
        self.slug = (self.slug or '').lower()

    def _build_slug(self):
        base = slugify(self.name)[:90] or 'categorie'
        return f'{base}-{self.id.hex[:8]}' if EventCategory.objects.filter(slug=base).exists() else base

    def clean(self):
        super().clean()
        self._normalize()
        if EventCategory.objects.filter(name_key=self.name_key).exclude(pk=self.pk).exists():
            raise ValidationError({'name': "Une catégorie porte déjà ce nom (majuscules et minuscules confondues)."})

    def save(self, *args, **kwargs):
        self._normalize()
        if not self.slug:
            self.slug = self._build_slug()
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and 'name' in update_fields:
            kwargs['update_fields'] = {*update_fields, 'name_key'}  # sans sa clé, le nom ne serait plus protégé
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Event(BaseModel):
    DRAFT = 'DRAFT'
    PUBLISHED = 'PUBLISHED'
    POSTPONED = 'POSTPONED'
    CANCELLED = 'CANCELLED'
    STATUS_CHOICES = ((DRAFT, "Brouillon"), (PUBLISHED, "Publié"), (POSTPONED, "Reporté"), (CANCELLED, "Annulé"))
    ON_SALE_STATUSES = (PUBLISHED, POSTPONED)

    organizer_context_type = models.CharField(max_length=20, choices=ORGANIZER_CHOICES)
    organizer_context_id = models.UUIDField()
    created_by_id = models.UUIDField()
    title = models.CharField(max_length=150)
    description = models.TextField(max_length=5000)
    # Nulle pour un brouillon et pour les événements antérieurs aux catégories.
    category = models.ForeignKey(
        EventCategory, verbose_name="catégorie", null=True, blank=True, on_delete=models.PROTECT, related_name='events',
    )
    image = models.ImageField(
        upload_to='events/', null=True, blank=True, validators=[validate_image_upload_size, validate_image_pixels],
    )
    city_id = models.UUIDField()
    commune_id = models.UUIDField(null=True, blank=True)
    venue_name = models.CharField(max_length=150)  # lieu PUBLIC de l'événement
    address = models.CharField(max_length=255, blank=True, default='')
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    previous_starts_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_message = models.CharField(max_length=500, blank=True, default='')
    calendar_sequence = models.PositiveIntegerField(default=0)  # SEQUENCE du fichier .ics
    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne : quota, annulation, corbeille
    # Corbeille : nul = vivant. Indépendant du statut, que la restauration retrouve (règle 8). Le gestionnaire par défaut
    # ne filtre pas : les lectures passent par `services.live_events()`.
    deleted_at = models.DateTimeField("dans la corbeille depuis", null=True, blank=True)

    class Meta:
        ordering = ['starts_at', 'id']
        indexes = [
            models.Index(fields=['city_id', 'status', 'starts_at'], name='event_city_status_date'),
            models.Index(fields=['organizer_context_type', 'organizer_context_id'], name='event_organizer'),
            models.Index(fields=['status', 'ends_at'], name='event_status_end'),
            models.Index(fields=['deleted_at'], name='event_deleted'),
        ]

    def save(self, *args, **kwargs):
        self.image = sanitize_uploaded_field(self.image)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class EventStaffAssignment(BaseModel):
    """Membre désigné au contrôle des entrées d'UN événement (ECA-06-S4). Une ligne par personne et par événement,
    réactivée au besoin ; l'historique est dans le journal d'audit.

    La ligne ne suffit pas à donner le droit : il est recalculé à chaque requête (`services.authorize_check_in`)."""

    ACTIVE = 'ACTIVE'
    REVOKED = 'REVOKED'
    STATUS_CHOICES = ((ACTIVE, "Active"), (REVOKED, "Révoquée"))

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='staff')
    user_id = models.UUIDField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=ACTIVE)
    assigned_at = models.DateTimeField()  # comparé à l'arrivée dans l'organisation
    assigned_by_id = models.UUIDField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by_id = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['event', 'user_id'], name='uniq_event_staff')]
        indexes = [models.Index(fields=['user_id', 'status'], name='event_staff_user')]

    def __str__(self):
        return f"Contrôle {self.event_id} {self.status}"


class TicketType(BaseModel):
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='ticket_types')
    name = models.CharField(max_length=60)
    description = models.CharField(max_length=255, blank=True, default='')
    price = models.DecimalField(max_digits=12, decimal_places=2)  # 0 = gratuit
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    quota = models.PositiveIntegerField()
    max_per_order = models.PositiveSmallIntegerField(default=ticket_type_default_max_per_order)
    sales_start = models.DateTimeField(null=True, blank=True)
    sales_end = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['price', 'created_at', 'id']

    def __str__(self):
        return f"{self.name} ({self.price} {self.currency})"


class TicketOrder(BaseModel):
    """Commande de billets d'un compte. Le paiement est un objet de `payments`, désigné par son UUID."""

    PENDING_PAYMENT = 'PENDING_PAYMENT'
    CONFIRMED = 'CONFIRMED'
    CANCELLED = 'CANCELLED'
    EXPIRED = 'EXPIRED'
    STATUS_CHOICES = (
        (PENDING_PAYMENT, "En attente de paiement"), (CONFIRMED, "Confirmée"), (CANCELLED, "Annulée"),
        (EXPIRED, "Expirée"),
    )

    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='orders')
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name='orders')
    buyer_id = models.UUIDField()
    quantity = models.PositiveSmallIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING_PAYMENT)
    status_reason = models.CharField(max_length=30, blank=True, default='')
    payment_id = models.UUIDField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=100)
    reserved_until = models.DateTimeField(null=True, blank=True)
    fulfilled_at = models.DateTimeField(null=True, blank=True)  # billets émis
    refund_requested_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['buyer_id', 'idempotency_key'], name='uniq_ticket_order_key')]
        indexes = [
            models.Index(fields=['ticket_type', 'status'], name='order_type_status'),
            models.Index(fields=['status', 'reserved_until'], name='order_status_reserved'),
            models.Index(fields=['buyer_id', 'created_at'], name='order_buyer'),
        ]

    def __str__(self):
        return f"Commande {self.pk} {self.status}"


class Ticket(BaseModel):
    VALID = 'VALID'
    USED = 'USED'
    CANCELLED = 'CANCELLED'
    STATUS_CHOICES = ((VALID, "Valide"), (USED, "Utilisé"), (CANCELLED, "Annulé"))

    order = models.ForeignKey(TicketOrder, on_delete=models.PROTECT, related_name='tickets')
    sequence = models.PositiveSmallIntegerField()  # unicité (commande, rang) : jamais de double émission
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='tickets')
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name='tickets')
    holder_id = models.UUIDField()
    code = models.CharField(max_length=16, unique=True, default=new_ticket_code)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=VALID)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_in_by_id = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['order', 'sequence'], name='uniq_ticket_order_sequence')]
        indexes = [
            models.Index(fields=['holder_id', 'created_at'], name='ticket_holder'),
            models.Index(fields=['ticket_type', 'status'], name='ticket_type_status'),
        ]

    def __str__(self):
        return f"{self.code} {self.status}"
