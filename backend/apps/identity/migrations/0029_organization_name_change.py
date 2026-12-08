"""Changement de nom d'une organisation (L1-20-B5 ; ADR 0011 D9, §4.7, §4.8, §10.1, numérotée 0029 : l'ADR disait 0027).

Ajoute `Organization.legal_name`, les modèles `OrganizationNameChangeRequest` (permission `review_organizationnamechangerequest`)
et `OrganizationNameHistory`, `KycDocument.name_change_request` et le type de pièce `NAME_CHANGE_PROOF`, les réglages
`display_name_change_requires_document` (défaut vrai) et `name_change_request_ttl_days` (défaut 60, provisoire).

Retour arrière : les pièces rattachées à une demande de changement de nom (justificatifs, mais aussi RCCM ou arrêté déposés
pour une demande) sont SUPPRIMÉES avec leur fichier privé avant le retrait de la colonne : le code d'avant 0029 les verrait
comme des pièces ordinaires (badge, verrou du nom) alors qu'elles n'ont jamais été décidées pour le nom affiché. Les
dénominations légales, les demandes et l'historique des noms sont perdus avec leurs tables et colonnes (les noms d'affichage
déjà appliqués restent dans `Organization.name`).
"""
from django.conf import settings
import django.core.validators
from django.db import migrations, models
import django.db.models.deletion
import uuid


def forward_noop(apps, schema_editor):
    return None


def drop_attached_documents(apps, schema_editor):
    """Retour arrière : supprime les pièces rattachées à une demande de nom (et tout justificatif), fichiers compris."""
    KycDocument = apps.get_model('identity', 'KycDocument')
    attached = KycDocument.objects.filter(name_change_request__isnull=False) | KycDocument.objects.filter(
        document_type='NAME_CHANGE_PROOF',
    )
    for document in list(attached.distinct()):
        stored = document.file
        if stored and stored.name:
            try:
                stored.delete(save=False)
            except OSError:
                pass  # fichier déjà absent : la ligne part quand même
        document.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('identity', '0028_organization_restoration'),
    ]

    operations = [
        migrations.CreateModel(
            name='OrganizationNameChangeRequest',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('change_type', models.CharField(choices=[('TYPO_CORRECTION', "Correction d'une faute de frappe"), ('DISPLAY_NAME_CHANGE', "Changement du nom d'affichage"), ('LEGAL_NAME_CHANGE', 'Changement de la dénomination légale')], max_length=30)),
                ('current_display_name', models.CharField(max_length=255)),
                ('current_legal_name', models.CharField(blank=True, default='', max_length=255)),
                ('proposed_display_name', models.CharField(blank=True, default='', max_length=255)),
                ('proposed_legal_name', models.CharField(blank=True, default='', max_length=255)),
                ('reason_code', models.CharField(choices=[('typo', "Faute de frappe ou d'orthographe"), ('rebranding', 'Nouveau nom commercial'), ('legal_rename', 'Changement de dénomination enregistré'), ('legal_form_change', 'Changement de forme juridique'), ('other', 'Autre raison')], max_length=30)),
                ('requester_note', models.CharField(blank=True, default='', max_length=500)),
                ('status', models.CharField(choices=[('DOCUMENTS_REQUIRED', 'Pièces à fournir'), ('PENDING_REVIEW', "En cours d'examen"), ('COMPLETED', 'Appliquée'), ('REJECTED', 'Refusée'), ('CANCELLED', 'Annulée'), ('VOID', 'Sans suite')], default='PENDING_REVIEW', max_length=20)),
                ('decision_reason', models.CharField(blank=True, choices=[('approved', 'Approuvée'), ('documents_insufficient', 'Pièces insuffisantes'), ('authority_not_established', 'Autorité non établie'), ('new_entity_required', 'Nouvelle entité requise'), ('protected_name_conflict', 'Conflit avec un nom protégé'), ('other', 'Autre motif')], default='', max_length=30)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('applied_at', models.DateTimeField(blank=True, null=True)),
                ('void_reason', models.CharField(blank=True, choices=[('organization_unavailable', 'Organisation indisponible'), ('name_changed_meanwhile', 'Nom modifié entre-temps'), ('superseded', 'Remplacée'), ('expired', 'Échue')], default='', max_length=30)),
            ],
            options={
                'verbose_name': "Demande de changement de nom d'organisation",
                'verbose_name_plural': "Demandes de changement de nom d'organisation",
                'permissions': [('review_organizationnamechangerequest', "Peut examiner et décider d'une demande de changement de nom")],
            },
        ),
        migrations.AddField(
            model_name='identitysettings',
            name='display_name_change_requires_document',
            field=models.BooleanField(default=True, help_text="Un changement du nom d'affichage exige au moins un justificatif validé avant d'être approuvé. Un changement de dénomination légale en exige toujours un ; une correction de faute de frappe, jamais."),
        ),
        migrations.AddField(
            model_name='identitysettings',
            name='name_change_request_ttl_days',
            field=models.PositiveSmallIntegerField(default=60, help_text="Durée, en jours, pendant laquelle une demande de changement de nom reste ouverte avant d'être classée sans suite (7 à 365). Valeur provisoire, à confirmer.", validators=[django.core.validators.MinValueValidator(7), django.core.validators.MaxValueValidator(365)]),
        ),
        migrations.AddField(
            model_name='organization',
            name='legal_name',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AlterField(
            model_name='kycdocument',
            name='document_type',
            field=models.CharField(choices=[('RCCM', 'RCCM'), ('ID_NATIONALE', 'Identification nationale'), ('PIECE_GERANT', "Pièce d'identité du gérant"), ('ARRETE_ONG', "Arrêté d'enregistrement de l'ONG"), ('NAME_CHANGE_PROOF', 'Justificatif de changement de nom')], max_length=20),
        ),
        migrations.CreateModel(
            name='OrganizationNameHistory',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('old_display_name', models.CharField(blank=True, default='', max_length=255)),
                ('new_display_name', models.CharField(blank=True, default='', max_length=255)),
                ('old_legal_name', models.CharField(blank=True, default='', max_length=255)),
                ('new_legal_name', models.CharField(blank=True, default='', max_length=255)),
                ('change_type', models.CharField(choices=[('TYPO_CORRECTION', "Correction d'une faute de frappe"), ('DISPLAY_NAME_CHANGE', "Changement du nom d'affichage"), ('LEGAL_NAME_CHANGE', 'Changement de la dénomination légale'), ('FREE_EDIT', 'Modification ordinaire')], max_length=30)),
                ('applied_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='name_history', to='identity.organization')),
                ('request', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='history', to='identity.organizationnamechangerequest')),
            ],
            options={
                'verbose_name': "Historique de nom d'organisation",
                'verbose_name_plural': "Historique des noms d'organisation",
            },
        ),
        migrations.AddField(
            model_name='organizationnamechangerequest',
            name='organization',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='name_change_requests', to='identity.organization'),
        ),
        migrations.AddField(
            model_name='organizationnamechangerequest',
            name='requested_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='organizationnamechangerequest',
            name='reviewed_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='kycdocument',
            name='name_change_request',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='documents', to='identity.organizationnamechangerequest'),
        ),
        migrations.AddIndex(
            model_name='organizationnamehistory',
            index=models.Index(fields=['organization', 'created_at'], name='orgnamehist_org'),
        ),
        migrations.AddIndex(
            model_name='organizationnamechangerequest',
            index=models.Index(fields=['organization', 'status'], name='orgname_org_status'),
        ),
        migrations.AddIndex(
            model_name='organizationnamechangerequest',
            index=models.Index(fields=['status', 'created_at'], name='orgname_status_created'),
        ),
        migrations.RunPython(forward_noop, drop_attached_documents),
    ]
