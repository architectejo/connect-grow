"""Nomination d'un administrateur principal et niveau d'assurance (L1-01-B9, ADR 0010 D5, D6, §4.4 à §4.7, §10).

Ajouts purs : `Organization.assurance_level` (défaut STANDARD) et permission `set_assurance_level` ; table
`HighAssuranceCategory` (aucune valeur semée : liste fournie par le client) ; table `PrimaryAdminNomination` (index,
permission `review_primaryadminnomination`) ; réglages `primary_admin_nomination_ttl_days` (7) et
`primary_admin_review_ttl_days` (30) ; permission `change_creation_review_settings` des seuils de revue de création
(groupe Vérification) ; modèle mandataire `OrganizationCreationReview` (file de revue de l'admin, aucune table).
Retour arrière : suppression des tables et des champs (aucune donnée de production, ADR 0002) ; les nominations
ouvertes disparaissent avec leur table, sans effet sur les rôles (aucun rôle ne change avant l'aboutissement)."""

from django.conf import settings
import django.core.validators
from django.db import migrations, models
import django.db.models.deletion
import uuid


class Migration(migrations.Migration):

    dependencies = [
        ('identity', '0022_creation_review_max_pending'),
    ]

    operations = [
        migrations.CreateModel(
            name='HighAssuranceCategory',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('category_id', models.UUIDField(unique=True)),
                ('level', models.CharField(choices=[('ENHANCED', 'Vérification renforcée'), ('PRE_VERIFICATION', 'Vérification préalable')], default='ENHANCED', max_length=20)),
                ('note', models.CharField(blank=True, default='', max_length=120)),
            ],
            options={
                'verbose_name': 'Catégorie à vérification renforcée',
                'verbose_name_plural': 'Catégories à vérification renforcée',
            },
        ),
        migrations.CreateModel(
            name='OrganizationCreationReview',
            fields=[
            ],
            options={
                'verbose_name': 'Organisation retenue en revue de création',
                'verbose_name_plural': 'File de revue : créations retenues',
                'proxy': True,
                'indexes': [],
                'constraints': [],
            },
            bases=('identity.organization',),
        ),
        migrations.AlterModelOptions(
            name='identitysettings',
            options={'permissions': [('change_creation_review_settings', 'Peut modifier les seuils internes de revue de création')], 'verbose_name': "Paramètres d'identité", 'verbose_name_plural': "Paramètres d'identité"},
        ),
        migrations.AlterModelOptions(
            name='organization',
            options={'permissions': [('suspend_organization', 'Peut suspendre et réactiver une organisation'), ('review_organization_creation', "Peut lever la revue de création d'une organisation"), ('set_assurance_level', "Peut fixer le niveau d'assurance d'une organisation")]},
        ),
        migrations.AddField(
            model_name='identitysettings',
            name='primary_admin_nomination_ttl_days',
            field=models.PositiveSmallIntegerField(default=7, help_text="Délai laissé à la personne proposée pour accepter une nomination d'administrateur principal, en jours (1 à 30). Valeur provisoire, à confirmer.", validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(30)]),
        ),
        migrations.AddField(
            model_name='identitysettings',
            name='primary_admin_review_ttl_days',
            field=models.PositiveSmallIntegerField(default=30, help_text="Délai laissé à l'équipe Vérification pour décider d'une nomination acceptée, en jours (1 à 180). Valeur provisoire, à confirmer.", validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(180)]),
        ),
        migrations.AddField(
            model_name='organization',
            name='assurance_level',
            field=models.CharField(choices=[('STANDARD', 'Standard'), ('ENHANCED', 'Vérification renforcée'), ('PRE_VERIFICATION', 'Vérification préalable')], default='STANDARD', max_length=20),
        ),
        migrations.CreateModel(
            name='PrimaryAdminNomination',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('kind', models.CharField(choices=[('PROMOTE', 'Administrateur principal supplémentaire'), ('TRANSFER', "Remplacement de l'initiateur")], max_length=10)),
                ('initiator_new_role', models.CharField(blank=True, choices=[('OWNER', 'Administrateur principal'), ('ADMIN', 'Administrateur'), ('EDITOR', 'Éditeur'), ('ANALYST', 'Analyste'), ('MEMBER', 'Membre')], default='', max_length=20)),
                ('status', models.CharField(choices=[('PENDING_ACCEPTANCE', "En attente d'acceptation"), ('PENDING_REVIEW', 'En attente de vérification'), ('COMPLETED', 'Aboutie'), ('DECLINED', 'Refusée par la personne proposée'), ('CANCELLED', 'Annulée'), ('REJECTED', "Rejetée par l'équipe Vérification"), ('EXPIRED', 'Expirée'), ('VOID', 'Invalidée')], default='PENDING_ACCEPTANCE', max_length=20)),
                ('requires_review', models.BooleanField(default=False)),
                ('expires_at', models.DateTimeField()),
                ('accepted_at', models.DateTimeField(blank=True, null=True)),
                ('review_reason', models.CharField(blank=True, default='', max_length=30)),
                ('closed_at', models.DateTimeField(blank=True, null=True)),
                ('void_reason', models.CharField(blank=True, default='', max_length=30)),
                ('closed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('initiated_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='primary_admin_nominations', to='identity.organization')),
                ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('target_membership', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='identity.membership')),
                ('target_user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': "Nomination d'administrateur principal",
                'verbose_name_plural': "Nominations d'administrateur principal",
                'permissions': [('review_primaryadminnomination', "Peut décider d'une nomination d'administrateur principal")],
            },
        ),
        migrations.AddIndex(
            model_name='primaryadminnomination',
            index=models.Index(fields=['organization', 'status'], name='pan_org_status'),
        ),
        migrations.AddIndex(
            model_name='primaryadminnomination',
            index=models.Index(fields=['target_user', 'status'], name='pan_target_status'),
        ),
        migrations.AddIndex(
            model_name='primaryadminnomination',
            index=models.Index(fields=['status', 'expires_at'], name='pan_status_expires'),
        ),
    ]
