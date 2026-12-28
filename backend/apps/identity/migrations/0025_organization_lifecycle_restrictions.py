"""Cycle de vie et restrictions des organisations (L1-17-B1 ; ADR 0011 §4, §10 ; décisions client Q17, Q33, Q34).

Étendre puis contracter (ADR 0011 §2.4) : cette migration AJOUTE `lifecycle_status` et ses champs, les tables
`RestrictionCategory`, `OrganizationRestriction` et `OrganizationLifecycleTransition`, sème les catégories puis CONVERTIT
le statut unique ; `0026` retire ensuite `status` et `suspension_reason`.

Conversion sans perte (§10.2, idempotente, par lots de 500) :
- `ARCHIVED` : cycle de vie `ARCHIVED`, motif `legacy_status`, transition `ACTIVE -> ARCHIVED` (acteur nul) ;
- `SUSPENDED` : cycle de vie `ACTIVE` et une restriction `FULL_SUSPENSION` de divulgation limitée (la suspension d'une
  organisation convertie vient souvent de la sanction d'une AUTRE personne : aucun motif n'est révélé, règle 10) ;
  catégorie `verification_identity` pour l'ancien motif `verification`, `other` pour les autres ; `starts_at` = dernière
  modification de la ligne (meilleure approximation). Aucune `AuditLog` : aucune action humaine.

Retour arrière : le statut unique est RECONSTRUIT (`FULL_SUSPENSION` effective -> `SUSPENDED` et motif de sa catégorie ;
`ARCHIVED` -> `ARCHIVED` ; `ACTIVE` et `DORMANT` -> `ACTIVE`), puis restrictions et transitions sont supprimées. Échec
explicite, transaction annulée, comptages seulement, s'il existe : une organisation `CLOSING` ou `ERASED`, une restriction
en vigueur autre que `FULL_SUSPENSION`, ou une organisation à la fois archivée et suspendue (non représentables par
l'ancien statut).
"""

from django.conf import settings
import django.core.validators
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError
import django.db.models.deletion
import django.utils.timezone
import uuid



BATCH = 500

# Catégories provisoires (ADR 0011 §4.3, taxonomie finale = DOC-01). Textes neutres : l'analyste rédige les explications
# avant la production. `legacy_code` : correspondance des anciens motifs de suspension.
SEED_CATEGORIES = (
    ('verification_identity', "Vérification et identité", 'verification'),
    ('security_integrity', "Sécurité et intégrité", ''),
    ('publication_content', "Publication et contenu", ''),
    ('commercial_activity', "Activités commerciales, Marketplace et services", ''),
    ('payments_financial_risk', "Paiements, transactions et risques financiers", ''),
    ('recruitment_regulated', "Recrutement, prestations et activités réglementées", ''),
    ('trust_fraud_impersonation', "Confiance, fraude, usurpation et comportement abusif", ''),
    ('governance', "Gouvernance de l'organisation", ''),
    ('other', "Autre motif", 'other'),
)
NEUTRAL_EXPLANATION = "Cette mesure s'applique à votre organisation. Contactez l'aide Connecte+ pour en savoir plus."


def seed_categories(apps, schema_editor):
    RestrictionCategory = apps.get_model('identity', 'RestrictionCategory')
    for position, (code, label, legacy_code) in enumerate(SEED_CATEGORIES, start=1):
        RestrictionCategory.objects.get_or_create(code=code, defaults={
            'label': label, 'explanation': NEUTRAL_EXPLANATION, 'default_required_action': 'CONTACT_SUPPORT',
            'position': position, 'is_active': True, 'legacy_code': legacy_code,
        })


def unseed_categories(apps, schema_editor):
    apps.get_model('identity', 'RestrictionCategory').objects.filter(
        code__in=[code for code, _, _ in SEED_CATEGORIES],
    ).delete()


def _batches(queryset):
    """Lots de 500 par identifiant croissant (un lot ne dépend pas de l'écriture du précédent)."""
    last = None
    while True:
        page = queryset.order_by('pk')
        if last is not None:
            page = page.filter(pk__gt=last)
        rows = list(page[:BATCH])
        if not rows:
            return
        yield rows
        last = rows[-1].pk


def convert_status_to_lifecycle(apps, schema_editor):
    Organization = apps.get_model('identity', 'Organization')
    Restriction = apps.get_model('identity', 'OrganizationRestriction')
    Transition = apps.get_model('identity', 'OrganizationLifecycleTransition')
    Category = apps.get_model('identity', 'RestrictionCategory')
    verification = Category.objects.get(code='verification_identity')
    other = Category.objects.get(code='other')

    for rows in _batches(Organization.objects.exclude(status='ACTIVE')):
        for organization in rows:
            if organization.status == 'ARCHIVED':
                if organization.lifecycle_status == 'ARCHIVED':
                    continue  # déjà converti (idempotence)
                Organization.objects.filter(pk=organization.pk).update(
                    lifecycle_status='ARCHIVED', lifecycle_reason='legacy_status',
                    lifecycle_changed_at=organization.updated_at,
                )
                Transition.objects.create(
                    organization_id=organization.pk, from_status='ACTIVE', to_status='ARCHIVED',
                    reason='legacy_status', actor=None,
                )
            elif organization.status == 'SUSPENDED':
                if Restriction.objects.filter(organization_id=organization.pk, source_type='legacy_status').exists():
                    continue
                category = verification if organization.suspension_reason == 'verification' else other
                Restriction.objects.create(
                    organization_id=organization.pk, measure='FULL_SUSPENSION', scope_type='ORGANIZATION',
                    category=category, communicated_reason='', disclosure='LIMITED',
                    required_action='CONTACT_SUPPORT', appeal_mode='SUPPORT_REQUEST', status='ACTIVE',
                    starts_at=organization.updated_at, source_type='legacy_status', imposed_by=None,
                )
                Organization.objects.filter(pk=organization.pk).update(
                    active_restriction_measures='FULL_SUSPENSION', public_visibility_blocked=True,
                )


def rebuild_status_from_lifecycle(apps, schema_editor):
    Organization = apps.get_model('identity', 'Organization')
    Restriction = apps.get_model('identity', 'OrganizationRestriction')
    Transition = apps.get_model('identity', 'OrganizationLifecycleTransition')

    unsupported = Organization.objects.filter(lifecycle_status__in=['CLOSING', 'ERASED']).count()
    targeted = Restriction.objects.filter(status='ACTIVE').exclude(measure='FULL_SUSPENSION').count()
    suspended_ids = set(
        Restriction.objects.filter(status='ACTIVE', measure='FULL_SUSPENSION').values_list('organization_id', flat=True)
    )
    both = Organization.objects.filter(lifecycle_status='ARCHIVED', pk__in=suspended_ids).count()
    if unsupported or targeted or both:
        raise IrreversibleError(
            "Retour arrière impossible : l'ancien statut ne sait pas représenter "
            f"{unsupported} organisation(s) en fermeture ou effacée(s), {targeted} restriction(s) ciblée(s) en vigueur "
            f"et {both} organisation(s) à la fois archivée(s) et suspendue(s)."
        )

    legacy_by_category = {
        category_id: legacy
        for category_id, legacy in apps.get_model('identity', 'RestrictionCategory').objects.values_list(
            'pk', 'legacy_code')
    }
    reasons = {}
    for organization_id, category_id in Restriction.objects.filter(
        status='ACTIVE', measure='FULL_SUSPENSION',
    ).order_by('starts_at', 'pk').values_list('organization_id', 'category_id'):
        reasons.setdefault(organization_id, legacy_by_category.get(category_id) or 'other')

    for rows in _batches(Organization.objects.all()):
        for organization in rows:
            if organization.pk in reasons:
                status, reason = 'SUSPENDED', reasons[organization.pk]
            elif organization.lifecycle_status == 'ARCHIVED':
                status, reason = 'ARCHIVED', ''
            else:
                status, reason = 'ACTIVE', ''
            Organization.objects.filter(pk=organization.pk).update(status=status, suspension_reason=reason)
    Restriction.objects.all().delete()
    Transition.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('identity', '0024_primary_admin_state'),
        # `moderation.0005` lit l'ancien `Organization.status` : elle doit s'exécuter AVANT son retrait (0026).
        ('moderation', '0005_audit_legacy_conversion'),
    ]

    operations = [
        migrations.CreateModel(
            name='OrganizationLifecycleTransition',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('from_status', models.CharField(max_length=12)),
                ('to_status', models.CharField(max_length=12)),
                ('reason', models.CharField(max_length=30)),
                ('request_id', models.UUIDField(blank=True, null=True)),
            ],
        ),
        migrations.CreateModel(
            name='OrganizationRestriction',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('measure', models.CharField(choices=[('FULL_SUSPENSION', 'Suspension totale'), ('PUBLICATION_BLOCK', 'Publication bloquée'), ('PUBLIC_VISIBILITY_HIDDEN', 'Visibilité publique masquée'), ('CONTACT_BLOCK', 'Contact bloqué'), ('MESSAGING_BLOCK', 'Messagerie bloquée'), ('REVIEW_REPLY_BLOCK', 'Réponse aux avis bloquée'), ('TEAM_CHANGES_BLOCK', "Changements d'équipe bloqués"), ('PROFILE_EDIT_BLOCK', 'Modification du profil bloquée')], max_length=30)),
                ('scope_type', models.CharField(choices=[('ORGANIZATION', "Toute l'organisation"), ('CITY', 'Ville'), ('UNIT', 'Unité')], default='ORGANIZATION', max_length=20)),
                ('scope_id', models.UUIDField(blank=True, null=True)),
                ('communicated_reason', models.CharField(blank=True, default='', max_length=500)),
                ('disclosure', models.CharField(choices=[('STANDARD', 'Standard'), ('LIMITED', 'Divulgation limitée')], default='STANDARD', max_length=10)),
                ('required_action', models.CharField(choices=[('NONE', 'Aucune'), ('CONTACT_SUPPORT', "Contacter l'aide"), ('SUBMIT_DOCUMENTS', 'Fournir des pièces'), ('REGULARIZE_GOVERNANCE', "Régulariser l'administration"), ('REMOVE_CONTENT', 'Retirer un contenu'), ('UPDATE_PROFILE', 'Mettre à jour le profil'), ('AWAIT_REVIEW', "Attendre l'examen")], default='CONTACT_SUPPORT', max_length=30)),
                ('required_action_detail', models.CharField(blank=True, default='', max_length=300)),
                ('appeal_mode', models.CharField(choices=[('NONE', 'Aucun recours'), ('SUPPORT_REQUEST', "Demande à l'aide")], default='SUPPORT_REQUEST', max_length=20)),
                ('appeal_deadline', models.DateTimeField(blank=True, null=True)),
                ('status', models.CharField(choices=[('ACTIVE', 'En vigueur'), ('LIFTED', 'Levée'), ('EXPIRED', 'Échue')], default='ACTIVE', max_length=10)),
                ('starts_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('ends_at', models.DateTimeField(blank=True, null=True)),
                ('source_type', models.CharField(choices=[('staff', 'Personnel'), ('report', 'Signalement'), ('governance', 'Gouvernance'), ('restoration', 'Restauration'), ('legacy_status', 'Ancien statut')], default='staff', max_length=20)),
                ('source_id', models.UUIDField(blank=True, null=True)),
                ('internal_note', models.TextField(blank=True, default='', validators=[django.core.validators.MaxLengthValidator(2000)])),
                ('lifted_at', models.DateTimeField(blank=True, null=True)),
                ('lift_reason', models.CharField(blank=True, default='', max_length=30)),
            ],
            options={
                'verbose_name': "Restriction d'organisation",
                'verbose_name_plural': "Restrictions d'organisation",
                'permissions': [('impose_organizationrestriction', 'Peut restreindre ou suspendre une organisation'), ('lift_organizationrestriction', "Peut lever la restriction d'une organisation")],
            },
        ),
        migrations.CreateModel(
            name='RestrictionCategory',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=40, unique=True)),
                ('label', models.CharField(max_length=120)),
                ('explanation', models.TextField(blank=True, validators=[django.core.validators.MaxLengthValidator(1000)])),
                ('default_required_action', models.CharField(default='CONTACT_SUPPORT', max_length=30)),
                ('position', models.PositiveSmallIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
                ('legacy_code', models.CharField(blank=True, default='', max_length=30)),
            ],
            options={
                'verbose_name': 'Catégorie de restriction',
                'verbose_name_plural': 'Catégories de restriction',
                'ordering': ('position', 'code'),
            },
        ),
        migrations.AlterModelOptions(
            name='organization',
            options={'permissions': [('suspend_organization', 'Peut suspendre et réactiver une organisation'), ('archive_organization_staff', 'Peut archiver une organisation par décision du personnel'), ('review_organization_creation', "Peut lever la revue de création d'une organisation"), ('set_assurance_level', "Peut fixer le niveau d'assurance d'une organisation")]},
        ),
        migrations.AddField(
            model_name='organization',
            name='active_restriction_measures',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='organization',
            name='closure_effective_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='organization',
            name='lifecycle_changed_at',
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name='organization',
            name='lifecycle_reason',
            field=models.CharField(blank=True, default='', max_length=30),
        ),
        migrations.AddField(
            model_name='organization',
            name='lifecycle_status',
            field=models.CharField(choices=[('ACTIVE', 'Active'), ('DORMANT', 'Dormante'), ('CLOSING', 'Fermeture en cours'), ('ARCHIVED', 'Archivée'), ('ERASED', 'Effacée')], default='ACTIVE', max_length=12),
        ),
        migrations.AddField(
            model_name='organization',
            name='public_visibility_blocked',
            field=models.BooleanField(default=False),
        ),
        migrations.AddIndex(
            model_name='organization',
            index=models.Index(fields=['lifecycle_status', 'org_type'], name='org_lifecycle_type'),
        ),
        migrations.AddField(
            model_name='organizationrestriction',
            name='category',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='restrictions', to='identity.restrictioncategory'),
        ),
        migrations.AddField(
            model_name='organizationrestriction',
            name='imposed_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='organizationrestriction',
            name='lifted_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='organizationrestriction',
            name='organization',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='restrictions', to='identity.organization'),
        ),
        migrations.AddField(
            model_name='organizationlifecycletransition',
            name='actor',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='organizationlifecycletransition',
            name='organization',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='lifecycle_transitions', to='identity.organization'),
        ),
        migrations.AddIndex(
            model_name='organizationrestriction',
            index=models.Index(fields=['organization', 'status'], name='orgrestr_org_status'),
        ),
        migrations.AddIndex(
            model_name='organizationrestriction',
            index=models.Index(fields=['status', 'ends_at'], name='orgrestr_status_ends'),
        ),
        migrations.AddConstraint(
            model_name='organizationrestriction',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('scope_id__isnull', True), ('scope_type', 'ORGANIZATION')), models.Q(models.Q(('scope_type', 'ORGANIZATION'), _negated=True), ('scope_id__isnull', False)), _connector='OR'), name='orgrestr_scope_consistent'),
        ),
        migrations.AddIndex(
            model_name='organizationlifecycletransition',
            index=models.Index(fields=['organization', 'created_at'], name='orglc_org_created'),
        ),
        migrations.RunPython(seed_categories, unseed_categories),
        migrations.RunPython(convert_status_to_lifecycle, rebuild_status_from_lifecycle),
    ]
