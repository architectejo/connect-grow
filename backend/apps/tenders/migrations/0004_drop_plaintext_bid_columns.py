"""ECA-02 (ADR 0013), étape 3 : suppression des colonnes en clair `amount`, `currency` et `note`.

Garde : la migration échoue s'il reste une soumission non chiffrée. Procédure : `migrate tenders 0003`, puis
`python manage.py encrypt_tender_submissions`, puis `migrate`. Retour arrière (dev et test seulement,
refusé ailleurs) : `migrate tenders 0003` recrée les colonnes vides, puis `encrypt_tender_submissions --reverse --yes`
restaure les valeurs en clair."""
from django.db import migrations, models


def refuse_if_plaintext_remains(apps, schema_editor):
    submission = apps.get_model('tenders', 'TenderSubmission')
    remaining = submission.objects.using(schema_editor.connection.alias).filter(models.Q(wrapped_dek='') | models.Q(payload_enc='')).count()
    if remaining:
        raise RuntimeError(
            f"{remaining} soumission(s) d'appel d'offres ne sont pas chiffrées : lancez d'abord "
            "« python manage.py encrypt_tender_submissions » (migration 0003 appliquée), puis relancez migrate."
        )


def refuse_reverse_in_production(apps, schema_editor):
    from django.conf import settings

    if getattr(settings, 'DJANGO_ENV', 'production') not in ('dev', 'test'):
        raise RuntimeError(
            "Retour arrière de la migration 0004 refusé hors dev/test : les colonnes en clair ne se restaurent pas "
            "automatiquement. Procédure de mise au point : migrate tenders 0003 (colonnes recréées vides), puis "
            "« encrypt_tender_submissions --reverse --yes »."
        )


class Migration(migrations.Migration):

    dependencies = [
        ('tenders', '0003_submission_encryption_fields'),
    ]

    operations = [
        migrations.RunPython(refuse_if_plaintext_remains, refuse_reverse_in_production),
        migrations.RemoveField(model_name='tendersubmission', name='amount'),
        migrations.RemoveField(model_name='tendersubmission', name='currency'),
        migrations.RemoveField(model_name='tendersubmission', name='note'),
    ]
