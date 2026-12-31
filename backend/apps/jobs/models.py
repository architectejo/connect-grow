"""Offres d'emploi et candidatures (CDC §3.13, JOB-001, JOB-003, JOB-004).

Références vers les autres domaines par UUID. Les CV sont dans le stockage PRIVÉ (règle 10).
"""
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

from apps.common.models import BaseModel, SingletonSettingsModel
from apps.common.private_files import PrivateDocumentStorage, cv_upload_to, delete_file_after_commit

DEFAULT_CONSENT_TEXT = (
    "J'accepte que mon CV et mon message soient transmis à l'organisation qui publie cette offre, uniquement pour "
    "étudier ma candidature. Je peux la retirer à tout moment : mon CV est alors effacé."
)


# Liste et rappel PROVISOIRES, à faire valider par un juriste (Q-ECA-09-1). Modifiables au back-office.
DEFAULT_SCREENING_FORBIDDEN_TERMS = "\n".join((
    "grossesse", "enceinte", "état civil", "religion", "ethnie", "tribu", "opinion politique", "numéro de téléphone",
    "adresse e-mail", "adresse du domicile", "pièce d'identité", "passeport", "carte d'électeur",
))
DEFAULT_SCREENING_GUIDANCE_TEXT = (
    "Ne demandez ni coordonnées (téléphone, e-mail, adresse), ni pièce d'identité, ni information sur la grossesse, "
    "la famille, la religion, l'origine ou les opinions. Les questions ne peuvent plus être modifiées après la "
    "première candidature."
)


class JobSettings(SingletonSettingsModel):
    """Limites du recrutement, modifiables dans le back-office (règle 11). Ligne unique."""

    cv_max_mb = models.PositiveIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(20)], help_text="Taille maximale d'un CV (Mo).",
    )
    message_max_length = models.PositiveIntegerField(
        default=4000, validators=[MinValueValidator(100), MaxValueValidator(10000)],
    )
    description_max_length = models.PositiveIntegerField(
        default=5000, validators=[MinValueValidator(500), MaxValueValidator(20000)],
    )
    max_applications_per_day = models.PositiveIntegerField(
        default=20, validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text="Candidatures maximum par compte sur 24 heures glissantes.",
    )
    max_open_offers_per_organization = models.PositiveIntegerField(
        default=50, validators=[MinValueValidator(1), MaxValueValidator(1000)],
    )
    consent_version = models.CharField(max_length=20, default='2026-12')
    consent_text = models.TextField(default=DEFAULT_CONSENT_TEXT)

    # Questions de présélection (ECA-09) : fermées tant que la réponse et la lecture ne sont pas livrées.
    screening_questions_enabled = models.BooleanField(
        default=False, help_text="Ouvre les questions de présélection sur les offres d'emploi.",
    )
    screening_max_questions = models.PositiveIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(20)], help_text="Questions par offre.",
    )
    screening_question_max_length = models.PositiveIntegerField(
        default=200, validators=[MinValueValidator(50), MaxValueValidator(500)],
    )
    screening_max_options = models.PositiveIntegerField(
        default=6, validators=[MinValueValidator(2), MaxValueValidator(20)], help_text="Choix par question.",
    )
    screening_option_max_length = models.PositiveIntegerField(
        default=80, validators=[MinValueValidator(10), MaxValueValidator(200)],
    )
    screening_answer_max_length = models.PositiveIntegerField(
        default=500, validators=[MinValueValidator(50), MaxValueValidator(2000)],
        help_text="Longueur maximale d'une réponse libre.",
    )
    screening_forbidden_terms = models.TextField(
        blank=True, default=DEFAULT_SCREENING_FORBIDDEN_TERMS,
        help_text="Termes refusés dans une question ou un choix, un par ligne (mots entiers, sans accents ni casse). "
                  "Vide : aucun contrôle.",
    )
    screening_guidance_text = models.TextField(
        blank=True, default=DEFAULT_SCREENING_GUIDANCE_TEXT, help_text="Rappel affiché à l'organisation.",
    )

    class Meta:
        verbose_name = "réglages des offres d'emploi"
        verbose_name_plural = "réglages des offres d'emploi"

    def __str__(self):
        return "Réglages des offres d'emploi"


class JobOffer(BaseModel):
    STATUS_DRAFT = 'DRAFT'
    STATUS_PUBLISHED = 'PUBLISHED'
    STATUS_CLOSED = 'CLOSED'
    STATUS_CHOICES = ((STATUS_DRAFT, "Brouillon"), (STATUS_PUBLISHED, "Publiée"), (STATUS_CLOSED, "Fermée"))
    CONTRACT_CHOICES = (
        ('CDI', "CDI"), ('CDD', "CDD"), ('STAGE', "Stage"), ('FREELANCE', "Mission indépendante"),
        ('TEMPORAIRE', "Travail temporaire"), ('BENEVOLAT', "Bénévolat"),
    )

    organization_id = models.UUIDField(db_index=True)
    created_by_id = models.UUIDField(null=True, blank=True)
    title = models.CharField(max_length=150)
    contract_type = models.CharField(max_length=20, choices=CONTRACT_CHOICES)
    city_id = models.UUIDField(null=True, blank=True)
    description = models.TextField()
    requirements_essential = models.TextField(blank=True, default='')
    requirements_preferred = models.TextField(blank=True, default='')
    salary_text = models.CharField(max_length=120, blank=True, default='')
    deadline = models.DateTimeField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PUBLISHED)
    published_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    # Liste ordonnée de {id, kind, text, required, options}, écrite en bloc par `screening.py`.
    screening_questions = models.JSONField(default=list, blank=True)
    screening_version = models.PositiveIntegerField(default=0)  # +1 à chaque changement de la liste

    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne (apps.common.locking)

    class Meta:
        verbose_name = "offre d'emploi"
        verbose_name_plural = "offres d'emploi"
        ordering = ['-created_at', 'id']
        indexes = [models.Index(fields=['status', 'deadline'], name='job_offer_open')]

    def __str__(self):
        return self.title


class JobApplication(BaseModel):
    STATUS_RECEIVED = 'RECEIVED'
    STATUS_WITHDRAWN = 'WITHDRAWN'
    STATUS_CHOICES = (
        (STATUS_RECEIVED, "Reçue"), ('SHORTLISTED', "Présélectionnée"), ('INTERVIEW', "Entretien"),
        ('SELECTED', "Retenue"), ('REJECTED', "Non retenue"), (STATUS_WITHDRAWN, "Retirée"),
    )

    offer = models.ForeignKey(JobOffer, on_delete=models.CASCADE, related_name='applications')
    candidate_id = models.UUIDField(db_index=True)
    message = models.TextField(blank=True, default='')
    cv = models.FileField(upload_to=cv_upload_to, storage=PrivateDocumentStorage(), max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RECEIVED)
    status_changed_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField()
    consent_at = models.DateTimeField()
    consent_version = models.CharField(max_length=20)

    lock_seq = models.PositiveIntegerField(default=0)  # verrou de ligne (apps.common.locking)

    class Meta:
        verbose_name = "candidature"
        ordering = ['-applied_at', 'id']
        constraints = [
            models.UniqueConstraint(fields=['offer', 'candidate_id'], name='job_application_unique_candidate'),
        ]

    def __str__(self):
        return f"Candidature {self.pk}"


@receiver(post_delete, sender=JobApplication)
def _delete_cv_file(sender, instance, **kwargs):
    delete_file_after_commit(instance.cv)
