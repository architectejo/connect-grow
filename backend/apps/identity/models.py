import logging
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator, RegexValidator
from django.db import NotSupportedError, models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.db.models import F
from django.conf import settings
from django.utils import timezone

from apps.common.images import sanitize_uploaded_field, validate_image_pixels, validate_image_upload_size
from apps.common.models import BaseModel, SingletonSettingsModel

from .capabilities import (
    LIFECYCLE_ACTIVE, LIFECYCLE_CHOICES, MEASURE_CHOICES, ROLE_ADMIN, ROLE_ANALYST, ROLE_CHOICES, ROLE_EDITOR,
    ROLE_MEMBER, ROLE_OWNER, SCOPE_CHOICES, SCOPE_ORGANIZATION,
)
from .kyc_files import kyc_upload_to

logger = logging.getLogger(__name__)

# CDC 2.3 : numéros togolais... congolais au format +243 suivi de 9 chiffres.
phone_validator = RegexValidator(
    regex=r'^\+243[0-9]{9}\Z',  # \Z et [0-9] : ni saut de ligne final ni chiffres Unicode
    message="Le numéro doit être au format +243 suivi de 9 chiffres.",
)

# CDC 4.2 / 5.8 : les pièces KYC sont stockées dans un espace privé, jamais servi
# par le MEDIA_URL public. Ce dossier est en dehors de MEDIA_ROOT.
#
# Sous-classe (plutôt qu'une instance FileSystemStorage(location=...) directe) pour
# que la migration ne fige pas un chemin absolu propre à une machine : deconstruct()
# ne sérialise que "KycPrivateStorage()", et location est recalculé à chaque exécution
# depuis settings.KYC_PRIVATE_ROOT (donc correct en dev Windows comme dans le conteneur).
class KycPrivateStorage(FileSystemStorage):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('location', str(settings.KYC_PRIVATE_ROOT))
        kwargs.setdefault('base_url', None)
        super().__init__(*args, **kwargs)


kyc_storage = KycPrivateStorage()


def validate_zero_or_at_least_30(value):
    """Durée en jours : 0 (désactivé) ou 30 à 3 650 (dormance, ADR 0011 §4.8)."""
    if value != 0 and not 30 <= value <= 3650:
        raise ValidationError("Saisissez 0 (désactivé) ou une durée de 30 à 3 650 jours.")


def validate_zero_or_up_to_3650(value):
    """Durée en jours : 0 (désactivé) ou 1 à 3 650 (orpheline, ADR 0011 §4.8)."""
    if not 0 <= value <= 3650:
        raise ValidationError("Saisissez 0 (désactivé) ou une durée de 1 à 3 650 jours.")


def normalize_email(value):
    """Forme canonique d'un e-mail : espaces retirés et minuscules (partie locale comprise).
    Garantit qu'un e-mail est unique sans tenir compte de la casse, sur SQLite comme sur MySQL."""
    if not value:
        return None
    return value.strip().lower() or None


class UserManager(BaseUserManager):
    def create_user(self, email=None, phone=None, password=None, **extra_fields):
        email = normalize_email(email)
        if not email and not phone:
            raise ValueError("Un email ou un numéro de téléphone est obligatoire")
        user = self.model(email=email, phone=phone, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        return self.create_user(email=email, password=password, **extra_fields)


class User(BaseModel, AbstractBaseUser, PermissionsMixin):
    # CDC 3.1 : inscription par téléphone OU par e-mail. Les deux sont donc
    # facultatifs individuellement (contrainte "au moins un des deux" gérée par
    # UserManager.create_user), mais chacun reste unique quand il est renseigné.
    # unique=True + null=True est portable SQLite/MySQL (2.6) : NULL n'est jamais
    # comparé égal à NULL par un index unique, donc plusieurs comptes sans email
    # ou sans téléphone cohabitent sans conflit.
    email = models.EmailField(unique=True, null=True, blank=True, default=None)
    phone = models.CharField(
        max_length=20, unique=True, null=True, blank=True, default=None,
        validators=[phone_validator],
    )
    phone_verified = models.BooleanField(default=False)

    photo = models.ImageField(
        upload_to='profile_photos/', null=True, blank=True,
        validators=[validate_image_upload_size, validate_image_pixels],
    )
    full_name = models.CharField(max_length=255)

    # Localisation : références par UUID vers le domaine `catalog` (CDC §5.4, pas de
    # clé étrangère entre domaines). L'existence est vérifiée par apps.catalog.services
    # (voir UserSerializer) ; null permet la création avant d'avoir configuré les villes.
    city_id = models.UUIDField(null=True, blank=True, db_index=True)
    commune_id = models.UUIDField(null=True, blank=True, db_index=True)

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name']

    groups = models.ManyToManyField(
        'auth.Group',
        related_name='custom_user_groups', # Nom unique
        blank=True,
        help_text='The groups this user belongs to.',
        verbose_name='groups',
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        related_name='custom_user_permissions', # Nom unique
        blank=True,
        help_text='Specific permissions for this user.',
        verbose_name='user permissions',
    )

    def save(self, *args, **kwargs):
        self.email = normalize_email(self.email)
        # Photo ré-encodée (sans EXIF/GPS, taille plafonnée) avant stockage.
        self.photo = sanitize_uploaded_field(self.photo)
        super().save(*args, **kwargs)

    def check_password(self, raw_password):
        """Comme Django, avec un rehachage conditionnel (SEC-DJ52-S) : le hachage plus fort n'est écrit que si le mot de
        passe en base est encore celui qui vient d'être vérifié. Sinon, un changement de mot de passe concurrent serait
        annulé par la connexion et l'ancien mot de passe redeviendrait valable."""
        verified = self.password

        def upgrade(raw):
            encoded = make_password(raw)
            if type(self)._default_manager.filter(pk=self.pk, password=verified).update(password=encoded):
                self.password = encoded

        return check_password(raw_password, verified, upgrade)

    def __str__(self):
        return self.email or self.phone or f"Utilisateur #{self.pk}"


class OtpCode(BaseModel):
    """CDC 3.1 : OTP SMS à 6 chiffres, valable 10 minutes, 3 tentatives maximum."""

    PURPOSE_REGISTER = 'REGISTER'
    PURPOSE_LOGIN = 'LOGIN'
    PURPOSE_PASSWORD_RESET = 'PASSWORD_RESET'
    PURPOSE_CONTACT_VERIFY = 'CONTACT_VERIFY'
    PURPOSE_STAFF_STEP_UP = 'STAFF_STEP_UP'
    # Seuls motifs demandables sans connexion ; CONTACT_VERIFY et STAFF_STEP_UP sont internes (utilisateur connecté).
    PUBLIC_PURPOSES = (PURPOSE_REGISTER, PURPOSE_LOGIN, PURPOSE_PASSWORD_RESET)
    PURPOSE_CHOICES = (
        (PURPOSE_REGISTER, "Inscription"),
        (PURPOSE_LOGIN, "Connexion"),
        (PURPOSE_PASSWORD_RESET, "Réinitialisation du mot de passe"),
        (PURPOSE_CONTACT_VERIFY, "Vérification du numéro de contact"),
        (PURPOSE_STAFF_STEP_UP, "Seconde authentification du personnel"),
    )

    VALIDITY_MINUTES = 10
    MAX_ATTEMPTS = 3
    CODE_LENGTH = 6

    phone = models.CharField(max_length=20, validators=[phone_validator])
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES)
    code_hash = models.CharField(max_length=128)
    attempts = models.PositiveSmallIntegerField(default=0)
    is_used = models.BooleanField(default=False)
    expires_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=['phone', 'purpose', 'is_used'])]
        ordering = ['-created_at']

    @classmethod
    def issue(cls, phone, purpose):
        """Génère un nouveau code, invalide les codes précédents non utilisés
        pour ce couple (phone, purpose), et retourne (instance, code_en_clair)."""
        cls.objects.filter(phone=phone, purpose=purpose, is_used=False).update(is_used=True)
        code = ''.join(secrets.choice('0123456789') for _ in range(cls.CODE_LENGTH))
        instance = cls.objects.create(
            phone=phone,
            purpose=purpose,
            code_hash=make_password(code),
            expires_at=timezone.now() + timedelta(minutes=cls.VALIDITY_MINUTES),
        )
        return instance, code

    def is_expired(self):
        return timezone.now() >= self.expires_at

    def verify(self, raw_code):
        """Vérifie le code fourni. Retourne True seulement si le code est valide, non
        expiré, non utilisé et sous la limite de tentatives.

        Le décompte des tentatives et l'usage unique sont atomiques (UPDATE conditionnel
        en base) : deux requêtes simultanées ne peuvent ni dépasser la limite de
        tentatives ni consommer deux fois le même code."""
        if self.is_used or self.is_expired():
            return False
        claimed = OtpCode.objects.filter(
            pk=self.pk, is_used=False, attempts__lt=self.MAX_ATTEMPTS,
        ).update(attempts=F('attempts') + 1)
        if not claimed:
            self.refresh_from_db(fields=['attempts', 'is_used'])
            return False
        self.refresh_from_db(fields=['attempts'])
        if not check_password(raw_code, self.code_hash):
            return False
        used = OtpCode.objects.filter(pk=self.pk, is_used=False).update(is_used=True)
        if used:
            self.is_used = True
        return bool(used)

    def __str__(self):
        return f"OTP {self.purpose} pour {self.phone}"


class KycDocument(BaseModel):
    """CDC 3.1 / 3.11 : pièces justificatives KYC d'une organisation,
    en file d'attente de validation par la modération."""

    DOC_RCCM = 'RCCM'
    DOC_ID_NATIONALE = 'ID_NATIONALE'
    DOC_PIECE_GERANT = 'PIECE_GERANT'
    DOC_ARRETE_ONG = 'ARRETE_ONG'
    DOC_NIF = 'NIF'  # Numéro d'impôt : pièce exigible, non exigée par défaut (règle 11, configurable)
    # Justificatif d'une demande de changement de nom (ADR 0011 §4.7, L1-20-B5) : ne prouve JAMAIS un badge.
    DOC_NAME_CHANGE_PROOF = 'NAME_CHANGE_PROOF'
    # Pièces qu'une organisation peut se voir EXIGER (`OrganizationDocumentRequirement`) : jamais le justificatif de nom.
    REQUIREMENT_TYPE_CHOICES = (
        (DOC_RCCM, "RCCM"),
        (DOC_ID_NATIONALE, "Identification nationale"),
        (DOC_PIECE_GERANT, "Pièce d'identité du gérant"),
        (DOC_ARRETE_ONG, "Arrêté d'enregistrement de l'ONG"),
        (DOC_NIF, "Numéro d'impôt (NIF)"),
    )
    DOC_TYPE_CHOICES = REQUIREMENT_TYPE_CHOICES + ((DOC_NAME_CHANGE_PROOF, "Justificatif de changement de nom"),)
    # Types qu'on peut rattacher à une demande de changement de nom.
    NAME_CHANGE_DOC_TYPES = (DOC_NAME_CHANGE_PROOF, DOC_RCCM, DOC_ARRETE_ONG)

    REASON_MAX_LENGTH = 500

    STATUS_EN_ATTENTE = 'EN_ATTENTE'
    STATUS_VALIDE = 'VALIDE'
    STATUS_REFUSE = 'REFUSE'
    STATUS_CHOICES = (
        (STATUS_EN_ATTENTE, "En attente"),
        (STATUS_VALIDE, "Validé"),
        (STATUS_REFUSE, "Refusé"),
    )

    # ADR 0006, section 4.4 : pièce rattachée à une organisation. `uploaded_by` : trace de l'auteur du dépôt.
    organization = models.ForeignKey('Organization', on_delete=models.CASCADE, related_name='kyc_documents')
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='kyc_uploads',
    )
    document_type = models.CharField(max_length=20, choices=DOC_TYPE_CHOICES)
    file = models.FileField(upload_to=kyc_upload_to, storage=kyc_storage)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_EN_ATTENTE)
    rejection_reason = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='kyc_reviews',
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    # Fin de validité du badge issu de cette pièce (L1-02) : calculée à la validation depuis
    # `OrganizationDocumentRequirement.validity_months` ; vide = sans expiration.
    expires_at = models.DateTimeField(null=True, blank=True)
    # Demande de changement de nom à laquelle la pièce est rattachée (L1-20-B5) : tant que la demande n'est pas
    # `COMPLETED`, la pièce ne donne AUCUN badge et ne verrouille pas le nom (`counting_q`).
    name_change_request = models.ForeignKey(
        'OrganizationNameChangeRequest', on_delete=models.SET_NULL, null=True, blank=True, related_name='documents',
    )

    class Meta:
        ordering = ['-created_at']
        permissions = [('review_kycdocument', "Peut examiner, décider et télécharger les pièces KYC")]

    @classmethod
    def counting_q(cls):
        """Pièces qui comptent pour un badge ou pour le verrou du nom : jamais un justificatif de changement de nom, et
        jamais une pièce rattachée à une demande qui n'est pas aboutie (le nouveau nom n'hérite de rien, règle 3)."""
        return ~models.Q(document_type=cls.DOC_NAME_CHANGE_PROOF) & (
            models.Q(name_change_request__isnull=True) | models.Q(name_change_request__status='COMPLETED')
        )

    def __str__(self):
        return f"{self.get_document_type_display()} — organisation {self.organization_id} ({self.status})"


@receiver(post_delete, sender=KycDocument)
def delete_kyc_file_with_row(sender, instance, **kwargs):
    """Le fichier privé disparaît avec sa ligne (suppression directe ou en cascade), une fois la transaction
    validée : un retour arrière ne perd jamais de fichier. Un échec disque est journalisé, jamais remonté."""
    stored_file = instance.file
    if not stored_file or not stored_file.name:
        return

    def remove():
        try:
            stored_file.delete(save=False)
        except OSError:
            logger.exception("Suppression du fichier de la pièce %s impossible.", instance.pk)

    transaction.on_commit(remove)


# Version courante du texte de consentement au contact (ADR 0005, C4). Provisoire (LEG-PRV-03).
CONTACT_CONSENT_TEXT_VERSION = '2026-10-v1'


class ContactPoint(BaseModel):
    """Numéro de contact d'un compte, distinct du numéro de connexion (ADR 0005, C1 et C3).

    Donnée personnelle : jamais exposée par l'API de liste ni par les événements ; seul
    `identity.services.get_contact_endpoint` le lit, pour un canal consenti. Pas d'unicité sur le
    numéro (un numéro d'entreprise peut être partagé entre comptes)."""

    # Exactement un des deux est renseigné (garanti par le service, ADR 0006 §4.4) : un numéro
    # d'organisation n'est jamais le numéro d'un membre.
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='contact_point', null=True, blank=True,
    )
    organization = models.OneToOneField(
        'Organization', on_delete=models.CASCADE, related_name='contact_point', null=True, blank=True,
    )
    phone = models.CharField(max_length=20, validators=[phone_validator])
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # Exactement un propriétaire : un compte ou une organisation (ADR 0006 §4.4).
            models.CheckConstraint(
                condition=(models.Q(user__isnull=False, organization__isnull=True)
                         | models.Q(user__isnull=True, organization__isnull=False)),
                name='contact_point_exactly_one_owner',
            ),
        ]

    def __str__(self):
        # Jamais le numéro dans les représentations (logs, admin).
        return f"Numéro de contact de {self.user_id or self.organization_id}"


class ContactConsent(BaseModel):
    """Accord d'un compte pour un canal de contact (ADR 0005, C2 et C4). Unique par compte et canal ;
    l'unicité est inconditionnelle (portable MySQL). Les lignes manquantes valent « désactivé »
    (sauf MESSAGE), créées à la demande par le service."""

    CHANNEL_MESSAGE = 'MESSAGE'
    CHANNEL_CALL = 'CALL'
    CHANNEL_WHATSAPP = 'WHATSAPP'
    CHANNEL_CHOICES = (
        (CHANNEL_MESSAGE, "Message"),
        (CHANNEL_CALL, "Appel"),
        (CHANNEL_WHATSAPP, "WhatsApp"),
    )
    REVOKED_USER = 'user'
    REVOKED_PHONE_CHANGED = 'phone_changed'
    REVOKED_MODERATION = 'moderation'
    REVOKED_REASON_CHOICES = (
        (REVOKED_USER, "Retrait par l'utilisateur"),
        (REVOKED_PHONE_CHANGED, "Numéro modifié"),
        (REVOKED_MODERATION, "Modération"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='contact_consents', null=True, blank=True,
    )
    organization = models.ForeignKey(
        'Organization', on_delete=models.CASCADE, related_name='contact_consents', null=True, blank=True,
    )
    # Pour une organisation : le propriétaire ou l'administrateur qui a consenti (ADR 0006 §4.4).
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    is_granted = models.BooleanField(default=False)
    text_version = models.CharField(max_length=20, blank=True, default='')
    granted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # Preuve d'accord : 4 derniers chiffres du numéro couvert (le numéro complet reste dans ContactPoint).
    phone_last4 = models.CharField(max_length=4, blank=True, default='')
    revoked_reason = models.CharField(max_length=20, blank=True, default='', choices=REVOKED_REASON_CHOICES)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'channel'], name='contact_consent_user_channel_uniq'),
            # Les valeurs nulles ne se comparent pas : portable SQLite et MySQL, inconditionnelle.
            models.UniqueConstraint(fields=['organization', 'channel'], name='contact_consent_org_channel_uniq'),
            models.CheckConstraint(
                condition=(models.Q(user__isnull=False, organization__isnull=True)
                         | models.Q(user__isnull=True, organization__isnull=False)),
                name='contact_consent_exactly_one_owner',
            ),
        ]

    def __str__(self):
        return f"Consentement {self.channel} de {self.user_id or self.organization_id}"


# --- Textes légaux (CDC v1.2 §2.1, réponse client Q6, ECA-04) ----------------------------------------

LEGAL_DOCUMENT_CGU = 'cgu'
LEGAL_DOCUMENT_PRIVACY = 'confidentialite'
LEGAL_DOCUMENT_CHOICES = (
    (LEGAL_DOCUMENT_CGU, "Conditions générales d'utilisation"),
    (LEGAL_DOCUMENT_PRIVACY, "Politique de confidentialité"),
)
# Versions en vigueur des textes servis depuis `legal_texts/` (chaque fichier porte « Version <x> » en ligne 3).
# Changer une version ici exige d'archiver l'ancienne et de mettre à jour le fichier correspondant : marche à suivre
# en tête de `legal.py` (un test vérifie la cohérence).
LEGAL_TEXT_VERSIONS = {
    LEGAL_DOCUMENT_CGU: '2026-12-v1',
    LEGAL_DOCUMENT_PRIVACY: '2026-12-v1',
}


class LegalAcceptance(BaseModel):
    """Acceptation datée et versionnée d'un texte légal par un compte (consentement traçable, réponse client Q6).

    Pas d'unicité : une nouvelle version acceptée crée une nouvelle ligne (historique conservé). Minimisation :
    ni adresse IP ni agent utilisateur."""

    SOURCE_REGISTER = 'register'
    SOURCE_REACCEPT = 'reaccept'  # nouvelle version acceptée par un compte existant (`POST me/legal/`)
    SOURCE_SEED = 'seed'  # comptes fictifs de démonstration (`seed_demo`)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='legal_acceptances')
    document = models.CharField(max_length=20, choices=LEGAL_DOCUMENT_CHOICES)
    version = models.CharField(max_length=20)
    accepted_at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=20, default=SOURCE_REGISTER)

    class Meta:
        indexes = [models.Index(fields=['user', 'document'], name='legal_accept_user_doc_idx')]
        ordering = ['-accepted_at']

    def __str__(self):
        return f"Acceptation {self.document} {self.version} de {self.user_id}"


# --- Organisations, appartenances, prestataire, réglages (ADR 0006, sections 4.2 et 4.3) -------------

ORG_TYPE_ENTREPRISE = 'ENTREPRISE'
ORG_TYPE_BOUTIQUE = 'BOUTIQUE'
ORG_TYPE_ONG = 'ONG'
ORG_TYPE_EVENEMENTS = 'ORGANISATEUR_EVENEMENTS'
ORG_TYPE_CHOICES = (
    (ORG_TYPE_ENTREPRISE, "Entreprise"),
    (ORG_TYPE_BOUTIQUE, "Boutique"),
    (ORG_TYPE_ONG, "ONG"),
    (ORG_TYPE_EVENEMENTS, "Organisateur d'événements"),
)
ORG_TYPES = tuple(value for value, _ in ORG_TYPE_CHOICES)


class IdentitySettings(SingletonSettingsModel):
    """Réglages d'identité modifiables dans le back-office (règle 11). Ligne unique."""

    # Anti-abus de création (ADR 0010 D8, Q22) : seuils INTERNES, jamais renvoyés par l'API ni affichés. Valeurs
    # provisoires, à confirmer (QG-1).
    max_memberships_hard_limit = models.PositiveIntegerField(
        default=200, validators=[MinValueValidator(50), MaxValueValidator(1000)],
        help_text="Seuil de sécurité interne : ne jamais le communiquer comme une limite. Plafond technique "
                  "d'appartenances actives par compte (50 à 1 000) ; au-delà, refus neutre « examen du compte ».",
    )
    org_creation_review_window_days = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Seuil de sécurité interne : ne jamais le communiquer comme une limite. Fenêtre glissante, en "
                  "jours, du comptage des organisations créées par un même compte (1 à 365).",
    )
    org_creation_review_threshold = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(2), MaxValueValidator(100)],
        help_text="Seuil de sécurité interne : ne jamais le communiquer comme une limite. Rang de création dans la "
                  "fenêtre à partir duquel une nouvelle organisation est retenue en revue par l'équipe (2 à 100).",
    )
    org_creation_review_max_pending = models.PositiveSmallIntegerField(
        default=3, validators=[MinValueValidator(1), MaxValueValidator(50)],
        help_text="Seuil de sécurité interne : ne jamais le communiquer comme une limite. Nombre d'organisations "
                  "d'un même créateur pouvant être en revue en même temps (1 à 50) ; au-delà, refus neutre.",
    )
    max_categories_per_context = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text="Nombre maximal de catégories d'une organisation ou d'un prestataire (1 à 20).",
    )
    org_phone_channels_enabled = models.BooleanField(
        default=False,
        help_text="Autorise les canaux Appel et WhatsApp pour une organisation (fermé tant que le client n'a pas "
                  "validé le consentement des organisations).",
    )

    staff_step_up_minutes = models.PositiveSmallIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(60)],
        help_text="Durée de validité (1 à 60 minutes) de la seconde authentification du personnel (OTP) pour les "
                  "actions sensibles du back-office : interrupteurs, exports financiers, remboursements.",
    )

    kyb_file_retention_days = models.PositiveIntegerField(
        default=0, validators=[MaxValueValidator(3650)],
        help_text="Jours de conservation du FICHIER d'une pièce d'organisation après sa décision ; 0 = illimité "
                  "(durée à fixer par le client, LEG-PRV). La ligne et le résultat de la décision sont conservés.",
    )

    # Invitations d'équipe (ADR 0008, 4.2). Valeurs provisoires, à confirmer par le client.
    invitation_ttl_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="Durée de validité d'un lien d'invitation, en jours (1 à 30). Valeur provisoire, à confirmer.",
    )
    max_pending_invitations = models.PositiveSmallIntegerField(
        default=20, validators=[MinValueValidator(1), MaxValueValidator(200)],
        help_text="Nombre maximal d'invitations en attente par organisation (1 à 200). Valeur provisoire, à confirmer.",
    )
    invitation_history_days = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Jours de conservation d'une invitation close (acceptée, refusée, révoquée, expirée) avant purge "
                  "(1 à 365). Valeur provisoire, à confirmer.",
    )
    # Invitations v2 (ADR 0010 §4.7). Délai laissé à l'émetteur ou à un administrateur principal pour confirmer une
    # invitation Administrateur acceptée ; l'échéance est renvoyée, jamais la règle.
    admin_invitation_confirmation_hours = models.PositiveSmallIntegerField(
        default=72, validators=[MinValueValidator(1), MaxValueValidator(336)],
        help_text="Délai de confirmation d'une invitation Administrateur acceptée, en heures (1 à 336). Valeur "
                  "provisoire, à confirmer.",
    )
    # Nominations d'un administrateur principal (ADR 0010 §4.7, QG-3). L'échéance est renvoyée, jamais la règle.
    primary_admin_nomination_ttl_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="Délai laissé à la personne proposée pour accepter une nomination d'administrateur principal, en "
                  "jours (1 à 30). Valeur provisoire, à confirmer.",
    )
    primary_admin_review_ttl_days = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(1), MaxValueValidator(180)],
        help_text="Délai laissé à l'équipe Vérification pour décider d'une nomination acceptée, en jours (1 à 180). "
                  "Valeur provisoire, à confirmer.",
    )

    # Cycle de vie des organisations (ADR 0011 §4.8, règle 11) : durées PROVISOIRES, désactivées (0) tant que le client
    # ne les a pas fixées (QO-8). Jamais communiquées comme une règle : seules des dates d'échéance le sont.
    dormancy_after_days = models.PositiveSmallIntegerField(
        default=0, validators=[validate_zero_or_at_least_30],
        help_text="Jours sans activité avant qu'une organisation soit considérée comme dormante (30 à 3 650) ; 0 = "
                  "désactivé. Valeur à fixer par le client.",
    )
    closure_delay_days = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(90)],
        help_text="Délai, en jours, entre la demande de fermeture d'une organisation et son archivage (0 à 90) ; 0 = "
                  "archivage immédiat si aucune obligation n'est ouverte. Annulable pendant ce délai.",
    )
    orphan_restrict_after_days = models.PositiveSmallIntegerField(
        default=0, validators=[validate_zero_or_up_to_3650],
        help_text="Jours sans administrateur principal avant que la publication de l'organisation soit restreinte "
                  "(1 à 3 650) ; 0 = désactivé. Valeur à fixer par le client.",
    )
    orphan_archive_after_days = models.PositiveSmallIntegerField(
        default=0, validators=[validate_zero_or_up_to_3650],
        help_text="Jours sans administrateur principal avant l'archivage de l'organisation (1 à 3 650, strictement "
                  "supérieur au délai de restriction si les deux sont renseignés) ; 0 = désactivé.",
    )
    restoration_request_ttl_days = models.PositiveSmallIntegerField(
        default=30, validators=[MinValueValidator(7), MaxValueValidator(365)],
        help_text="Durée, en jours, pendant laquelle une demande de restauration d'organisation reste ouverte avant "
                  "d'être classée sans suite (7 à 365). Valeur provisoire, à confirmer.",
    )
    # Changement de nom (ADR 0011 §4.8, L1-20-B5).
    display_name_change_requires_document = models.BooleanField(
        default=True,
        help_text="Un changement du nom d'affichage exige au moins un justificatif validé avant d'être approuvé. "
                  "Un changement de dénomination légale en exige toujours un ; une correction de faute de frappe, jamais.",
    )
    name_change_request_ttl_days = models.PositiveSmallIntegerField(
        default=60, validators=[MinValueValidator(7), MaxValueValidator(365)],
        help_text="Durée, en jours, pendant laquelle une demande de changement de nom reste ouverte avant d'être "
                  "classée sans suite (7 à 365). Valeur provisoire, à confirmer.",
    )

    # Champs de la revue de création (ADR 0010 D8) : modifiables par le seul groupe « Vérification » (permission
    # `change_creation_review_settings`, contrôlée par l'admin), en lecture seule pour les autres (L1-01-B9).
    CREATION_REVIEW_FIELDS = (
        'max_memberships_hard_limit', 'org_creation_review_window_days', 'org_creation_review_threshold',
        'org_creation_review_max_pending',
    )

    class Meta:
        verbose_name = "Paramètres d'identité"
        verbose_name_plural = "Paramètres d'identité"
        permissions = [
            ('change_creation_review_settings', "Peut modifier les seuils internes de revue de création"),
        ]

    def clean(self):
        super().clean()
        restrict, archive = self.orphan_restrict_after_days, self.orphan_archive_after_days
        if restrict and archive and archive <= restrict:
            raise ValidationError({
                'orphan_archive_after_days': "Le délai d'archivage doit être strictement supérieur au délai de restriction.",
            })

    def save(self, *args, **kwargs):
        # Fermer l'interrupteur des canaux numéro des organisations retire leurs consentements (ADR 0006, 19.6).
        with transaction.atomic():
            was_open = type(self).objects.filter(pk=self.pk, org_phone_channels_enabled=True).exists()
            super().save(*args, **kwargs)
            if was_open and not self.org_phone_channels_enabled:
                from .services import revoke_organization_phone_consents

                revoke_organization_phone_consents()

    def __str__(self):
        return "Paramètres d'identité"


class Organization(BaseModel):
    """Entreprise, boutique, ONG ou organisateur d'événements (ADR 0006, 4.2). Le nom n'est pas
    unique (A12). Aucune logique métier ici : elle vit dans les services."""

    CREATION_REVIEW_NONE = 'NONE'
    CREATION_REVIEW_PENDING = 'PENDING'
    CREATION_REVIEW_CLEARED = 'CLEARED'
    CREATION_REVIEW_CHOICES = (
        (CREATION_REVIEW_NONE, "Aucune"),
        (CREATION_REVIEW_PENDING, "En revue"),
        (CREATION_REVIEW_CLEARED, "Levée"),
    )
    # Niveau d'assurance (ADR 0010 D6, Q26) : interne, jamais public, jamais achetable, jamais un score (règles 2 à 4).
    ASSURANCE_STANDARD = 'STANDARD'
    ASSURANCE_ENHANCED = 'ENHANCED'
    ASSURANCE_PRE_VERIFICATION = 'PRE_VERIFICATION'
    ASSURANCE_CHOICES = (
        (ASSURANCE_STANDARD, "Standard"),
        (ASSURANCE_ENHANCED, "Vérification renforcée"),
        (ASSURANCE_PRE_VERIFICATION, "Vérification préalable"),
    )

    # État de gouvernance (ADR 0010 D9, Q17) : MISSING = aucun administrateur principal effectif. Axe indépendant du
    # statut (règle 8 : une organisation peut être à la fois suspendue et orpheline) ; aucune promotion automatique.
    PRIMARY_ADMIN_OK = 'OK'
    PRIMARY_ADMIN_MISSING = 'MISSING'
    PRIMARY_ADMIN_STATE_CHOICES = (
        (PRIMARY_ADMIN_OK, "Administration en place"),
        (PRIMARY_ADMIN_MISSING, "Administration à régulariser"),
    )

    name = models.CharField(max_length=255)
    org_type = models.CharField(max_length=30, choices=ORG_TYPE_CHOICES)
    description = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    logo = models.ImageField(
        upload_to='organization_logos/', null=True, blank=True,
        validators=[validate_image_upload_size, validate_image_pixels],
    )
    # Non public (règle 10).
    nif = models.CharField(max_length=50, blank=True)
    # Dénomination légale (ADR 0011 D9, L1-20-B5) : non publique en V1 (L1-02c décidera), minimisée comme le NIF ; protégée
    # comme `name` par le verrou de vérification (changement par demande contrôlée).
    legal_name = models.CharField(max_length=255, blank=True, default='')
    # Adresse générale seulement : références par UUID vers `catalog`.
    city_id = models.UUIDField(null=True, blank=True, db_index=True)
    commune_id = models.UUIDField(null=True, blank=True, db_index=True)
    # Cycle de vie (ADR 0011 D1, D2) : axe indépendant des restrictions, de la gouvernance et de la revue de création
    # (règle 8). Plus aucun statut unique : une organisation peut être archivée ET suspendue ET sans administrateur
    # principal. Écrit par les services de cycle de vie seulement (jamais par l'API ni par l'admin).
    lifecycle_status = models.CharField(max_length=12, choices=LIFECYCLE_CHOICES, default=LIFECYCLE_ACTIVE)
    lifecycle_changed_at = models.DateTimeField(default=timezone.now)
    # Code de la dernière transition (`lifecycle.REASON_*`) : réduit à une origine pour les seuls administrateurs.
    lifecycle_reason = models.CharField(max_length=30, blank=True, default='')
    closure_effective_at = models.DateTimeField(null=True, blank=True)
    # Dernière activité constatée (ADR 0011 §6.5) : calculée par le cron `process_organization_lifecycle`, jamais écrite
    # sur une requête utilisateur ; sert la dormance seulement (pas un signal de qualité, règle 4).
    last_activity_at = models.DateTimeField(null=True, blank=True)
    # Résumé des restrictions EFFECTIVES, recalculé sous verrou à chaque pose, levée ou expiration
    # (`restrictions.refresh_restriction_summary`) : codes de mesure triés, séparés par des virgules. Lu en Python,
    # jamais filtré en SQL. `public_visibility_blocked` (suspension totale ou visibilité masquée) l'est, lui.
    active_restriction_measures = models.CharField(max_length=255, blank=True, default='')
    public_visibility_blocked = models.BooleanField(default=False)
    # Revue de création (ADR 0010 D8) : état propre, indépendant du statut (règle 8) ; PENDING = absente de l'annuaire
    # et des pages publiques jusqu'à la levée par le personnel. Jamais exposé avec sa cause (seuil caché, Q22).
    creation_review_status = models.CharField(
        max_length=10, choices=CREATION_REVIEW_CHOICES, default=CREATION_REVIEW_NONE,
    )
    # Fixé par le personnel Vérification (service audité) ou relevé automatiquement par une catégorie sensible
    # (`HighAssuranceCategory`) ; jamais abaissé automatiquement. Renforcé = revue des nominations par l'équipe
    # Vérification (D5) et rétrogradation d'un autre administrateur principal refusée (D7).
    assurance_level = models.CharField(max_length=20, choices=ASSURANCE_CHOICES, default=ASSURANCE_STANDARD)
    # Tenu à jour par `organizations.refresh_primary_admin_state` (transaction qui fait disparaître ou revenir le
    # dernier administrateur principal effectif) et par la commande `sync_organization_governance`.
    primary_admin_state = models.CharField(
        max_length=10, choices=PRIMARY_ADMIN_STATE_CHOICES, default=PRIMARY_ADMIN_OK,
    )
    primary_admin_missing_since = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    # Idempotence de la migration de données (T9) ; retiré avec la table de correspondance. Identifiant de l'ancien
    # profil : pseudonymisé, conservation à fixer (LEG-PRV).
    legacy_business_profile_id = models.UUIDField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['lifecycle_status', 'org_type'], name='org_lifecycle_type'),
            models.Index(fields=['lifecycle_status', 'last_activity_at'], name='org_lifecycle_activity'),
            models.Index(fields=['lifecycle_status', 'closure_effective_at'], name='org_lifecycle_closure'),
            models.Index(fields=['name'], name='org_name'),
            models.Index(fields=['creation_review_status'], name='org_creation_review'),
            models.Index(fields=['primary_admin_state', 'primary_admin_missing_since'], name='org_primary_admin_state'),
        ]
        permissions = [
            ('archive_organization_staff', "Peut archiver une organisation par décision du personnel"),
            ('review_organization_creation', "Peut lever la revue de création d'une organisation"),
            ('set_assurance_level', "Peut fixer le niveau d'assurance d'une organisation"),
        ]

    def save(self, *args, **kwargs):
        # Logo ré-encodé (sans EXIF/GPS, taille plafonnée) avant stockage.
        self.logo = sanitize_uploaded_field(self.logo)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class OrganizationCategory(BaseModel):
    """Table de liaison interne : catégories d'une organisation, par UUID (domaine `catalog`)."""

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='category_links')
    category_id = models.UUIDField(db_index=True)

    class Meta:
        unique_together = ('organization', 'category_id')


class RestrictionCategory(BaseModel):
    """Catégorie de restriction (Q33), configurable dans le back-office (règle 11, ADR 0011 §4.3). Retrait par
    `is_active = False` : une catégorie retirée reste lisible sur les restrictions passées (`PROTECT`)."""

    code = models.CharField(max_length=40, unique=True)
    label = models.CharField(max_length=120)
    # Texte compréhensible, affiché aux administrateurs de l'organisation (« Ce que cela veut dire »).
    explanation = models.TextField(blank=True, validators=[MaxLengthValidator(1000)])
    default_required_action = models.CharField(max_length=30, default='CONTACT_SUPPORT')
    position = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    # Correspondance des anciens motifs de suspension : migration seulement.
    legacy_code = models.CharField(max_length=30, blank=True, default='')

    class Meta:
        ordering = ('position', 'code')
        verbose_name = "Catégorie de restriction"
        verbose_name_plural = "Catégories de restriction"

    def __str__(self):
        return self.label


class OrganizationRestriction(BaseModel):
    """Restriction posée sur une organisation (ADR 0011 D3, §4.4) : suspension totale ou mesure ciblée. Plusieurs
    restrictions actives coexistent, même de même mesure : lever l'une ne lève pas l'autre (Q17). Jamais supprimée
    par l'application (historique). Aucune unicité conditionnelle : invariants en service, sous verrou d'organisation.
    `internal_note` : PERSONNEL SEUL, jamais dans une réponse d'API, l'audit, l'outbox, une notification ni un journal."""

    STATUS_ACTIVE = 'ACTIVE'
    STATUS_LIFTED = 'LIFTED'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "En vigueur"),
        (STATUS_LIFTED, "Levée"),
        (STATUS_EXPIRED, "Échue"),
    )
    DISCLOSURE_STANDARD = 'STANDARD'
    DISCLOSURE_LIMITED = 'LIMITED'
    DISCLOSURE_CHOICES = (
        (DISCLOSURE_STANDARD, "Standard"),
        (DISCLOSURE_LIMITED, "Divulgation limitée"),
    )
    ACTION_NONE = 'NONE'
    ACTION_CONTACT_SUPPORT = 'CONTACT_SUPPORT'
    ACTION_SUBMIT_DOCUMENTS = 'SUBMIT_DOCUMENTS'
    ACTION_REGULARIZE_GOVERNANCE = 'REGULARIZE_GOVERNANCE'
    ACTION_REMOVE_CONTENT = 'REMOVE_CONTENT'
    ACTION_UPDATE_PROFILE = 'UPDATE_PROFILE'
    ACTION_AWAIT_REVIEW = 'AWAIT_REVIEW'
    ACTION_CHOICES = (
        (ACTION_NONE, "Aucune"),
        (ACTION_CONTACT_SUPPORT, "Contacter l'aide"),
        (ACTION_SUBMIT_DOCUMENTS, "Fournir des pièces"),
        (ACTION_REGULARIZE_GOVERNANCE, "Régulariser l'administration"),
        (ACTION_REMOVE_CONTENT, "Retirer un contenu"),
        (ACTION_UPDATE_PROFILE, "Mettre à jour le profil"),
        (ACTION_AWAIT_REVIEW, "Attendre l'examen"),
    )
    APPEAL_NONE = 'NONE'
    APPEAL_SUPPORT_REQUEST = 'SUPPORT_REQUEST'
    APPEAL_CHOICES = (
        (APPEAL_NONE, "Aucun recours"),
        (APPEAL_SUPPORT_REQUEST, "Demande à l'aide"),
    )
    SOURCE_STAFF = 'staff'
    SOURCE_REPORT = 'report'
    SOURCE_GOVERNANCE = 'governance'
    SOURCE_RESTORATION = 'restoration'
    SOURCE_LEGACY_STATUS = 'legacy_status'
    SOURCE_CHOICES = (
        (SOURCE_STAFF, "Personnel"),
        (SOURCE_REPORT, "Signalement"),
        (SOURCE_GOVERNANCE, "Gouvernance"),
        (SOURCE_RESTORATION, "Restauration"),
        (SOURCE_LEGACY_STATUS, "Ancien statut"),
    )

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='restrictions')
    measure = models.CharField(max_length=30, choices=MEASURE_CHOICES)
    scope_type = models.CharField(max_length=20, choices=SCOPE_CHOICES, default=SCOPE_ORGANIZATION)
    scope_id = models.UUIDField(null=True, blank=True)
    category = models.ForeignKey(RestrictionCategory, on_delete=models.PROTECT, related_name='restrictions')
    # Aucune donnée personnelle d'un tiers (consigne du formulaire, revue de sécurité).
    communicated_reason = models.CharField(max_length=500, blank=True, default='')
    disclosure = models.CharField(max_length=10, choices=DISCLOSURE_CHOICES, default=DISCLOSURE_STANDARD)
    required_action = models.CharField(max_length=30, choices=ACTION_CHOICES, default=ACTION_CONTACT_SUPPORT)
    required_action_detail = models.CharField(max_length=300, blank=True, default='')
    appeal_mode = models.CharField(max_length=20, choices=APPEAL_CHOICES, default=APPEAL_SUPPORT_REQUEST)
    appeal_deadline = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(null=True, blank=True)
    source_type = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_STAFF)
    # Identifiant d'un signalement ou d'une demande de restauration : UUID, sans clé étrangère.
    source_id = models.UUIDField(null=True, blank=True)
    internal_note = models.TextField(blank=True, default='', validators=[MaxLengthValidator(2000)])
    imposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    lifted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    lifted_at = models.DateTimeField(null=True, blank=True)
    lift_reason = models.CharField(max_length=30, blank=True, default='')

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(scope_type=SCOPE_ORGANIZATION, scope_id__isnull=True)
                    | (~models.Q(scope_type=SCOPE_ORGANIZATION) & models.Q(scope_id__isnull=False))
                ),
                name='orgrestr_scope_consistent',
            ),
        ]
        indexes = [
            models.Index(fields=['organization', 'status'], name='orgrestr_org_status'),
            models.Index(fields=['status', 'ends_at'], name='orgrestr_status_ends'),
        ]
        permissions = [
            ('impose_organizationrestriction', "Peut restreindre ou suspendre une organisation"),
            ('lift_organizationrestriction', "Peut lever la restriction d'une organisation"),
        ]
        verbose_name = "Restriction d'organisation"
        verbose_name_plural = "Restrictions d'organisation"

    def __str__(self):
        return f"Restriction {self.measure} ({self.status})"


class OrganizationLifecycleTransition(BaseModel):
    """Historique append-only du cycle de vie d'une organisation (ADR 0011 §4.5) : aucune mise à jour ni suppression
    par l'application (admin en lecture seule). Survit à une purge éventuelle de l'`AuditLog`."""

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='lifecycle_transitions')
    from_status = models.CharField(max_length=12)
    to_status = models.CharField(max_length=12)
    reason = models.CharField(max_length=30)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    # Demande de restauration ou de fermeture à l'origine de la transition (UUID).
    request_id = models.UUIDField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['organization', 'created_at'], name='orglc_org_created')]

    def __str__(self):
        return f"{self.from_status} -> {self.to_status} ({self.reason})"


class OrganizationRestorationRequest(BaseModel):
    """Demande de restauration d'une organisation `ARCHIVED` (ADR 0011 D5, §4.6, §5.3), traitée par le seul personnel
    avec double contrôle : la personne qui enregistre (`recorded_by`) et celle qui prépare les contrôles (`prepared_by`)
    ne sont jamais celle qui décide (`decided_by`). Une seule demande ouverte par organisation (invariant de service,
    sous verrou d'organisation). `internal_note` : PERSONNEL SEUL, jamais dans l'audit, l'outbox ni une notification.
    La restauration rouvre le MÊME objet (`ARCHIVED -> ACTIVE`) et ne lève aucune restriction."""

    STATUS_OPEN = 'OPEN'
    STATUS_READY = 'READY_FOR_DECISION'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_VOID = 'VOID'
    STATUS_CHOICES = (
        (STATUS_OPEN, "Ouverte"),
        (STATUS_READY, "Prête pour décision"),
        (STATUS_COMPLETED, "Restaurée"),
        (STATUS_REJECTED, "Refusée"),
        (STATUS_CANCELLED, "Retirée"),
        (STATUS_VOID, "Sans suite"),
    )
    OPEN_STATUSES = (STATUS_OPEN, STATUS_READY)

    CHANNEL_SUPPORT = 'SUPPORT'
    CHANNEL_IN_APP = 'IN_APP'  # réservé (ADR 0011 §2.6)
    CHANNEL_CHOICES = ((CHANNEL_SUPPORT, "Aide et support"), (CHANNEL_IN_APP, "Dans l'application"))

    GROUND_ARCHIVING_ERROR = 'archiving_error'
    GROUND_TECHNICAL_ERROR = 'technical_error'
    GROUND_CLOSURE_WITHOUT_AUTHORITY = 'closure_without_authority'
    GROUND_LEGITIMATE_CONTEST = 'legitimate_contest'
    GROUND_OTHER = 'other'
    GROUND_CHOICES = (
        (GROUND_ARCHIVING_ERROR, "Archivage par erreur"),
        (GROUND_TECHNICAL_ERROR, "Erreur technique"),
        (GROUND_CLOSURE_WITHOUT_AUTHORITY, "Fermeture sans autorité"),
        (GROUND_LEGITIMATE_CONTEST, "Contestation légitime"),
        (GROUND_OTHER, "Autre motif"),
    )

    DECISION_RESTORED = 'restored'
    DECISION_AUTHORITY_NOT_ESTABLISHED = 'authority_not_established'
    DECISION_DATA_UNAVAILABLE = 'data_unavailable'
    DECISION_RESTRICTION_PREVENTS = 'restriction_prevents'
    DECISION_NEW_ENTITY_REQUIRED = 'new_entity_required'
    DECISION_OTHER = 'other'
    # Clôtures sans décision d'une personne (commande planifiée) : `expired`, `organization_unavailable`.
    DECISION_EXPIRED = 'expired'
    DECISION_ORGANIZATION_UNAVAILABLE = 'organization_unavailable'
    DECISION_CHOICES = (
        (DECISION_RESTORED, "Restaurée"),
        (DECISION_AUTHORITY_NOT_ESTABLISHED, "Autorité non établie"),
        (DECISION_DATA_UNAVAILABLE, "Données indisponibles"),
        (DECISION_RESTRICTION_PREVENTS, "Une restriction l'empêche"),
        (DECISION_NEW_ENTITY_REQUIRED, "Nouvelle entité requise"),
        (DECISION_OTHER, "Autre motif"),
        (DECISION_EXPIRED, "Échue"),
        (DECISION_ORGANIZATION_UNAVAILABLE, "Organisation indisponible"),
    )

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='restoration_requests')
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    channel = models.CharField(max_length=20, choices=CHANNEL_CHOICES, default=CHANNEL_SUPPORT)
    # Référence opaque du dossier d'aide (L1-21) : jamais un nom ni un contact.
    support_case_ref = models.CharField(max_length=64, blank=True, default='')
    ground = models.CharField(max_length=30, choices=GROUND_CHOICES)
    # Instantané de `Organization.lifecycle_reason` au moment de la demande.
    archived_reason = models.CharField(max_length=30, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)
    check_data_available = models.BooleanField(default=False)
    check_organization_identity = models.BooleanField(default=False)
    check_representative_authority = models.BooleanField(default=False)
    check_restrictions_reviewed = models.BooleanField(default=False)
    reverification_required = models.BooleanField(default=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    prepared_at = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField(max_length=30, blank=True, default='', choices=DECISION_CHOICES)
    internal_note = models.TextField(blank=True, default='', validators=[MaxLengthValidator(2000)])

    CHECK_FIELDS = (
        'check_data_available', 'check_organization_identity', 'check_representative_authority',
        'check_restrictions_reviewed',
    )

    class Meta:
        indexes = [
            models.Index(fields=['organization', 'status'], name='orgrest_org_status'),
            models.Index(fields=['status', 'created_at'], name='orgrest_status_created'),
        ]
        permissions = [
            ('prepare_organizationrestorationrequest', "Peut enregistrer et préparer une demande de restauration"),
            ('decide_organizationrestorationrequest', "Peut décider d'une demande de restauration"),
        ]
        verbose_name = "Demande de restauration d'organisation"
        verbose_name_plural = "Demandes de restauration d'organisation"

    def __str__(self):
        return f"Restauration ({self.status})"


class OrganizationNameChangeRequest(BaseModel):
    """Demande de changement de nom d'une organisation dont le nom est verrouillé (ADR 0011 D9, §4.7, §5.4, §6.7 ; Q35).
    Le nom public reste l'ancien jusqu'à la décision de l'équipe « Vérification » ; le nouveau nom n'hérite d'aucun badge.
    Une seule demande ouverte par organisation (invariant de service, sous verrou d'organisation). Les noms proposés sont
    des données de la demande : jamais dans l'audit ni dans l'outbox."""

    TYPE_TYPO = 'TYPO_CORRECTION'
    TYPE_DISPLAY = 'DISPLAY_NAME_CHANGE'
    TYPE_LEGAL = 'LEGAL_NAME_CHANGE'
    TYPE_CHOICES = (
        (TYPE_TYPO, "Correction d'une faute de frappe"),
        (TYPE_DISPLAY, "Changement du nom d'affichage"),
        (TYPE_LEGAL, "Changement de la dénomination légale"),
    )

    STATUS_DOCUMENTS_REQUIRED = 'DOCUMENTS_REQUIRED'
    STATUS_PENDING_REVIEW = 'PENDING_REVIEW'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_VOID = 'VOID'
    STATUS_CHOICES = (
        (STATUS_DOCUMENTS_REQUIRED, "Pièces à fournir"),
        (STATUS_PENDING_REVIEW, "En cours d'examen"),
        (STATUS_COMPLETED, "Appliquée"),
        (STATUS_REJECTED, "Refusée"),
        (STATUS_CANCELLED, "Annulée"),
        (STATUS_VOID, "Sans suite"),
    )
    OPEN_STATUSES = (STATUS_DOCUMENTS_REQUIRED, STATUS_PENDING_REVIEW)

    REASON_TYPO = 'typo'
    REASON_REBRANDING = 'rebranding'
    REASON_LEGAL_RENAME = 'legal_rename'
    REASON_LEGAL_FORM_CHANGE = 'legal_form_change'
    REASON_OTHER = 'other'
    REASON_CHOICES = (
        (REASON_TYPO, "Faute de frappe ou d'orthographe"),
        (REASON_REBRANDING, "Nouveau nom commercial"),
        (REASON_LEGAL_RENAME, "Changement de dénomination enregistré"),
        (REASON_LEGAL_FORM_CHANGE, "Changement de forme juridique"),
        (REASON_OTHER, "Autre raison"),
    )

    DECISION_APPROVED = 'approved'
    DECISION_DOCUMENTS_INSUFFICIENT = 'documents_insufficient'
    DECISION_AUTHORITY_NOT_ESTABLISHED = 'authority_not_established'
    DECISION_NEW_ENTITY_REQUIRED = 'new_entity_required'
    DECISION_PROTECTED_NAME_CONFLICT = 'protected_name_conflict'
    DECISION_OTHER = 'other'
    DECISION_CHOICES = (
        (DECISION_APPROVED, "Approuvée"),
        (DECISION_DOCUMENTS_INSUFFICIENT, "Pièces insuffisantes"),
        (DECISION_AUTHORITY_NOT_ESTABLISHED, "Autorité non établie"),
        (DECISION_NEW_ENTITY_REQUIRED, "Nouvelle entité requise"),
        (DECISION_PROTECTED_NAME_CONFLICT, "Conflit avec un nom protégé"),
        (DECISION_OTHER, "Autre motif"),
    )

    VOID_ORGANIZATION_UNAVAILABLE = 'organization_unavailable'
    VOID_NAME_CHANGED_MEANWHILE = 'name_changed_meanwhile'
    VOID_SUPERSEDED = 'superseded'
    VOID_EXPIRED = 'expired'
    VOID_CHOICES = (
        (VOID_ORGANIZATION_UNAVAILABLE, "Organisation indisponible"),
        (VOID_NAME_CHANGED_MEANWHILE, "Nom modifié entre-temps"),
        (VOID_SUPERSEDED, "Remplacée"),
        (VOID_EXPIRED, "Échue"),
    )

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='name_change_requests')
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    change_type = models.CharField(max_length=30, choices=TYPE_CHOICES)
    current_display_name = models.CharField(max_length=255)
    current_legal_name = models.CharField(max_length=255, blank=True, default='')
    proposed_display_name = models.CharField(max_length=255, blank=True, default='')
    proposed_legal_name = models.CharField(max_length=255, blank=True, default='')
    reason_code = models.CharField(max_length=30, choices=REASON_CHOICES)
    requester_note = models.CharField(max_length=500, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING_REVIEW)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    decision_reason = models.CharField(max_length=30, blank=True, default='', choices=DECISION_CHOICES)
    decided_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=30, blank=True, default='', choices=VOID_CHOICES)

    class Meta:
        indexes = [
            models.Index(fields=['organization', 'status'], name='orgname_org_status'),
            models.Index(fields=['status', 'created_at'], name='orgname_status_created'),
        ]
        permissions = [
            ('review_organizationnamechangerequest', "Peut examiner et décider d'une demande de changement de nom"),
        ]
        verbose_name = "Demande de changement de nom d'organisation"
        verbose_name_plural = "Demandes de changement de nom d'organisation"

    def __str__(self):
        return f"Changement de nom ({self.change_type}, {self.status})"


class OrganizationNameHistory(BaseModel):
    """Historique append-only des noms d'une organisation (ADR 0011 §4.7, anti-usurpation, Q1) : toute modification de
    `name` ou `legal_name`, verrouillée ou non, écrit une ligne. Aucune mise à jour ni suppression par l'application
    (admin en lecture seule) ; les noms n'y sont lisibles que du personnel (accès restreint)."""

    FREE_EDIT = 'FREE_EDIT'
    CHANGE_TYPE_CHOICES = OrganizationNameChangeRequest.TYPE_CHOICES + ((FREE_EDIT, "Modification ordinaire"),)

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='name_history')
    old_display_name = models.CharField(max_length=255, blank=True, default='')
    new_display_name = models.CharField(max_length=255, blank=True, default='')
    old_legal_name = models.CharField(max_length=255, blank=True, default='')
    new_legal_name = models.CharField(max_length=255, blank=True, default='')
    change_type = models.CharField(max_length=30, choices=CHANGE_TYPE_CHOICES)
    request = models.ForeignKey(
        OrganizationNameChangeRequest, on_delete=models.SET_NULL, null=True, blank=True, related_name='history',
    )
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    class Meta:
        indexes = [models.Index(fields=['organization', 'created_at'], name='orgnamehist_org')]
        verbose_name = "Historique de nom d'organisation"
        verbose_name_plural = "Historique des noms d'organisation"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("L'historique des noms ne se modifie pas.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Nom ({self.change_type})"


class Membership(BaseModel):
    """Appartenance d'un compte à une organisation, avec un rôle dans un périmètre (ADR 0010 D3). Une seule ligne
    par couple (organisation, compte) : un retour réactive la même ligne (R12). La règle « au moins un
    administrateur principal » n'est pas en base : elle est garantie par le service, sous verrou. En base : un
    administrateur principal couvre toujours toute l'organisation, et `scope_id` est nul si et seulement si le
    périmètre est l'organisation entière."""

    STATUS_ACTIVE = 'ACTIVE'
    STATUS_REVOKED = 'REVOKED'
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "Actif"),
        (STATUS_REVOKED, "Révoqué"),
    )
    END_REMOVED = 'removed'
    END_LEFT = 'left'
    END_REASON_CHOICES = (
        (END_REMOVED, "Retiré"),
        (END_LEFT, "Parti"),
    )

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='memberships')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='memberships')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    # Périmètre (ADR 0010 §4.2) : `ORGANIZATION` seul accepté par les services en V1 ; `scope_id` désigne une ville
    # (`catalog`, par UUID, sans clé étrangère) ou une future unité. Non indexé : jamais filtré en V1.
    scope_type = models.CharField(max_length=20, choices=SCOPE_CHOICES, default=SCOPE_ORGANIZATION)
    scope_id = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    end_reason = models.CharField(max_length=12, choices=END_REASON_CHOICES, blank=True, default='')
    joined_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['organization', 'user'], name='membership_org_user_uniq'),
            models.CheckConstraint(
                condition=~(models.Q(role=ROLE_OWNER) & ~models.Q(scope_type=SCOPE_ORGANIZATION)),
                name='membership_owner_org_scope',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(scope_type=SCOPE_ORGANIZATION, scope_id__isnull=True)
                    | (~models.Q(scope_type=SCOPE_ORGANIZATION) & models.Q(scope_id__isnull=False))
                ),
                name='membership_scope_consistent',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'status'], name='membership_user_status'),
            models.Index(fields=['organization', 'role', 'status'], name='membership_org_role_status'),
        ]

    def __str__(self):
        return f"Appartenance {self.role} ({self.status})"


# Rôles qu'une invitation peut porter (ADR 0010 D4, amende ADR 0008 §3.2), chacun seulement si l'émetteur peut le
# déléguer (`can_delegate`). `OWNER` jamais : refusé en service et interdit en base (`orginv_role_not_owner`).
# Modifier ces listes ne demande aucune migration.
INVITABLE_ROLES = (ROLE_ADMIN, ROLE_EDITOR, ROLE_ANALYST, ROLE_MEMBER)
# Rôles dont l'acceptation attend la confirmation de l'émetteur ou d'un administrateur principal (ADR 0010 D4, U2) :
# aucune appartenance, donc aucun droit, avant cette confirmation.
CONFIRMATION_REQUIRED_ROLES = (ROLE_ADMIN,)


class OrganizationInvitation(BaseModel):
    """Invitation à rejoindre une organisation, par lien à usage unique (ADR 0008, 4.1). Le jeton n'est jamais
    stocké : seule son empreinte SHA-256. Aucune unicité conditionnelle : le plafond d'invitations en attente est
    garanti en service, sous verrou. L'étiquette est vidée dès que l'invitation quitte `PENDING` (règle 10)."""

    STATUS_PENDING = 'PENDING'
    STATUS_AWAITING_CONFIRMATION = 'AWAITING_CONFIRMATION'
    STATUS_ACCEPTED = 'ACCEPTED'
    STATUS_DECLINED = 'DECLINED'
    STATUS_REVOKED = 'REVOKED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_CHOICES = (
        (STATUS_PENDING, "En attente"),
        (STATUS_AWAITING_CONFIRMATION, "En attente de confirmation"),
        (STATUS_ACCEPTED, "Acceptée"),
        (STATUS_DECLINED, "Refusée"),
        (STATUS_REVOKED, "Révoquée"),
        (STATUS_REJECTED, "Rejetée"),
        (STATUS_EXPIRED, "Expirée"),
    )
    # États non terminaux (ADR 0010 §5.1) : tous les autres sont définitifs.
    OPEN_STATUSES = (STATUS_PENDING, STATUS_AWAITING_CONFIRMATION)

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='invitations')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    # Périmètre proposé (ADR 0010 §4.3), mêmes règles que `Membership`.
    scope_type = models.CharField(max_length=20, choices=SCOPE_CHOICES, default=SCOPE_ORGANIZATION)
    scope_id = models.UUIDField(null=True, blank=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_PENDING)
    token_hash = models.CharField(max_length=64, unique=True)
    label = models.CharField(max_length=60, blank=True, default='')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    expires_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    # Confirmation d'une invitation Administrateur (ADR 0010 §4.3) : personne qui a accepté (aucune appartenance tant
    # que la confirmation n'est pas donnée), échéance de la confirmation, et confirmateur ou auteur du rejet.
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    accepted_at = models.DateTimeField(null=True, blank=True)
    confirmation_expires_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    # Code de rattachement (ADR 0010 QG-2, décision S3) : six chiffres montrés à la seule personne qui a accepté,
    # ressaisis par le confirmateur. Seule l'empreinte HMAC est stockée (comme le jeton) ; compteur des codes faux.
    confirmation_code_hash = models.CharField(max_length=64, blank=True, default='')
    confirmation_code_failures = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~models.Q(role=ROLE_OWNER), name='orginv_role_not_owner'),
            models.CheckConstraint(
                condition=(
                    models.Q(scope_type=SCOPE_ORGANIZATION, scope_id__isnull=True)
                    | (~models.Q(scope_type=SCOPE_ORGANIZATION) & models.Q(scope_id__isnull=False))
                ),
                name='orginv_scope_consistent',
            ),
        ]
        indexes = [
            models.Index(fields=['organization', 'status'], name='orginv_org_status'),
            models.Index(fields=['status', 'expires_at'], name='orginv_status_expires'),
            models.Index(fields=['created_by', 'status'], name='orginv_created_by'),
            models.Index(fields=['accepted_by', 'status'], name='orginv_accepted_by'),
        ]

    def __str__(self):
        return f"Invitation {self.role} ({self.status})"


class OrganizationCreationReview(Organization):
    """Vue « file de revue de création » de l'équipe Vérification (ADR 0010 D8, L1-01-B9) : mêmes lignes
    qu'`Organization` (modèle mandataire, aucune table), filtrées dans l'admin sur les organisations retenues."""

    class Meta:
        proxy = True
        verbose_name = "Organisation retenue en revue de création"
        verbose_name_plural = "File de revue : créations retenues"


class HighAssuranceCategoryQuerySet(models.QuerySet):
    """`update` (et `bulk_update`, qui passe par lui) n'émet aucun signal : le niveau d'assurance acquis est persisté
    ici, avant et après, par le service de `governance` (correction S4). `save` et `delete` (instance ou queryset) sont
    couverts par les signaux de `signals.py`. `bulk_create` n'émet rien non plus : une insertion (avec ou sans
    `ignore_conflicts`) ne peut que relever le niveau effectif, mais `update_conflicts=True` réécrirait une ligne
    existante, donc pourrait l'abaisser sans le persister : il est refusé."""

    def bulk_create(
        self, objs, batch_size=None, ignore_conflicts=False, update_conflicts=False, update_fields=None,
        unique_fields=None,
    ):
        if update_conflicts:
            raise NotSupportedError(
                "bulk_create(update_conflicts=True) est interdit sur les catégories à vérification renforcée : "
                "modifiez-les par `save` ou `update`."
            )
        return super().bulk_create(
            objs, batch_size=batch_size, ignore_conflicts=ignore_conflicts, update_fields=update_fields,
            unique_fields=unique_fields,
        )

    def update(self, **kwargs):
        from .governance import update_high_assurance_categories

        return update_high_assurance_categories(self, lambda: super(HighAssuranceCategoryQuerySet, self).update(**kwargs))


class HighAssuranceCategory(BaseModel):
    """Catégorie sensible (ADR 0010 §4.6, règle 11) : une organisation qui la porte voit son niveau d'assurance relevé
    au moins à `level` (banques, Mobile Money, télécoms, ministères… : liste fournie par le client, saisie en
    back-office par l'équipe Vérification, aucune valeur semée). Référence `catalog` par UUID, sans clé étrangère."""

    LEVEL_CHOICES = (
        (Organization.ASSURANCE_ENHANCED, "Vérification renforcée"),
        (Organization.ASSURANCE_PRE_VERIFICATION, "Vérification préalable"),
    )

    category_id = models.UUIDField(unique=True)
    level = models.CharField(max_length=20, choices=LEVEL_CHOICES, default=Organization.ASSURANCE_ENHANCED)
    note = models.CharField(max_length=120, blank=True, default='')

    objects = HighAssuranceCategoryQuerySet.as_manager()

    class Meta:
        verbose_name = "Catégorie à vérification renforcée"
        verbose_name_plural = "Catégories à vérification renforcée"

    def __str__(self):
        return f"Catégorie {self.category_id} ({self.level})"


class PrimaryAdminNomination(BaseModel):
    """Nomination d'un administrateur principal (ADR 0010 D5, §4.4, §5.2) : machine d'états propre (règle 8), jamais
    d'effet sur les rôles avant l'acceptation de la cible et, en organisation à vérification renforcée, la décision
    de l'équipe Vérification. Aucune unicité conditionnelle : « une nomination ouverte par cible » et « un remplacement
    ouvert par organisation » sont garantis en service, sous verrou d'organisation."""

    KIND_PROMOTE = 'PROMOTE'
    KIND_TRANSFER = 'TRANSFER'
    KIND_CHOICES = (
        (KIND_PROMOTE, "Administrateur principal supplémentaire"),
        (KIND_TRANSFER, "Remplacement de l'initiateur"),
    )
    STATUS_PENDING_ACCEPTANCE = 'PENDING_ACCEPTANCE'
    STATUS_PENDING_REVIEW = 'PENDING_REVIEW'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_DECLINED = 'DECLINED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_VOID = 'VOID'
    STATUS_CHOICES = (
        (STATUS_PENDING_ACCEPTANCE, "En attente d'acceptation"),
        (STATUS_PENDING_REVIEW, "En attente de vérification"),
        (STATUS_COMPLETED, "Aboutie"),
        (STATUS_DECLINED, "Refusée par la personne proposée"),
        (STATUS_CANCELLED, "Annulée"),
        (STATUS_REJECTED, "Rejetée par l'équipe Vérification"),
        (STATUS_EXPIRED, "Expirée"),
        (STATUS_VOID, "Invalidée"),
    )
    OPEN_STATUSES = (STATUS_PENDING_ACCEPTANCE, STATUS_PENDING_REVIEW)

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name='primary_admin_nominations',
    )
    target_membership = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name='+')
    target_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    # TRANSFER seulement : rôle que l'initiateur prend à l'aboutissement (jamais OWNER).
    initiator_new_role = models.CharField(max_length=20, choices=ROLE_CHOICES, blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING_ACCEPTANCE)
    requires_review = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    # Codes fermés seulement, jamais de texte libre.
    review_reason = models.CharField(max_length=30, blank=True, default='')
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    void_reason = models.CharField(max_length=30, blank=True, default='')

    class Meta:
        verbose_name = "Nomination d'administrateur principal"
        verbose_name_plural = "Nominations d'administrateur principal"
        indexes = [
            models.Index(fields=['organization', 'status'], name='pan_org_status'),
            models.Index(fields=['target_user', 'status'], name='pan_target_status'),
            models.Index(fields=['status', 'expires_at'], name='pan_status_expires'),
        ]
        permissions = [
            ('review_primaryadminnomination', "Peut décider d'une nomination d'administrateur principal"),
        ]

    def __str__(self):
        return f"Nomination {self.kind} ({self.status})"


class ProviderProfile(BaseModel):
    """Contexte prestataire individuel : un seul par compte (ADR 0006, 4.3). Photo publique : celle du compte."""

    STATUS_ACTIVE = 'ACTIVE'
    STATUS_ARCHIVED = 'ARCHIVED'
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "Actif"),
        (STATUS_ARCHIVED, "Archivé"),
    )

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='provider_profile')
    display_name = models.CharField(max_length=255)
    bio = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    archived_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.display_name


class ProviderProfileCategory(BaseModel):
    """Table de liaison interne : catégories d'un prestataire, par UUID (domaine `catalog`)."""

    provider = models.ForeignKey(ProviderProfile, on_delete=models.CASCADE, related_name='category_links')
    category_id = models.UUIDField(db_index=True)

    class Meta:
        unique_together = ('provider', 'category_id')


class OrganizationDocumentRequirement(BaseModel):
    """Pièces exigées par type d'organisation (règle 11, éditées dans l'admin). Valeurs initiales
    provisoires posées par la migration 0007 (Q-CLI2)."""

    org_type = models.CharField(max_length=30, choices=ORG_TYPE_CHOICES)
    document_type = models.CharField(max_length=20, choices=KycDocument.REQUIREMENT_TYPE_CHOICES)
    position = models.PositiveSmallIntegerField(default=0)
    # Durée de validité du badge en mois (L1-02, règle 11) ; vide = sans expiration.
    validity_months = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ['org_type', 'position']
        constraints = [
            models.UniqueConstraint(fields=['org_type', 'document_type'], name='org_doc_requirement_uniq'),
        ]

    def __str__(self):
        return f"{self.org_type} : {self.document_type}"


class KycDecision(BaseModel):
    """Historique des décisions sur les pièces d'une organisation (L1-02) : une ligne par décision, conservée même si
    la pièce est ensuite remplacée. Le motif est visible du demandeur : aucune donnée personnelle."""

    DECISION_VALIDATED = 'VALIDE'
    DECISION_REFUSED = 'REFUSE'
    DECISION_REVOKED = 'REVOQUE'
    DECISION_CHOICES = (
        (DECISION_VALIDATED, "Validée"), (DECISION_REFUSED, "Refusée"), (DECISION_REVOKED, "Révoquée"),
    )

    organization = models.ForeignKey('Organization', on_delete=models.CASCADE, related_name='kyc_decisions')
    document = models.ForeignKey('KycDocument', on_delete=models.SET_NULL, null=True, blank=True, related_name='decisions')
    document_type = models.CharField(max_length=20)
    decision = models.CharField(max_length=10, choices=DECISION_CHOICES)
    reason = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='kyc_decisions',
    )
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.document_type} {self.decision} — organisation {self.organization_id}"


class LegacyAccountMapping(BaseModel):
    """Table de correspondance ancien compte -> organisation (migration T9, ADR 0006 A11). Deux UUID : donnée
    PSEUDONYMISÉE (elle relie un compte à une organisation), pas anonyme ; durée de conservation à fixer (LEG-PRV).
    À retirer après la mise à jour des bases de développement."""

    user_id = models.UUIDField(unique=True)
    organization_id = models.UUIDField()


class StaffStepUp(BaseModel):
    """Seconde authentification du personnel (L1-15) : une ligne par membre, prolongée à chaque OTP réussi. Les actions
    sensibles du back-office exigent `expires_at` dans le futur. Aucun code ni numéro n'est stocké ici."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='staff_step_up')
    expires_at = models.DateTimeField()

    class Meta:
        verbose_name = "seconde authentification du personnel"
        verbose_name_plural = "secondes authentifications du personnel"
