"""ECA-02 (ADR 0013), étape 3 : suppression des colonnes en clair `amount`, `currency` et `note`.

Garde : la migration échoue s'il reste une soumission non chiffrée. Procédure : `migrate tenders 0003`, puis
`python manage.py encrypt_tender_submissions`, puis `migrate`. Retour arrière : `encrypt_tender_submissions --reverse`
(hors production) avant `migrate tenders 0003`, sans quoi les valeurs en clair ne sont pas restaurées."""
from django.db import migrations, models


def refuse_if_plaintext_remains(apps, schema_editor):
    submission = apps.get_model('tenders', 'TenderSubmission')
    remaining = submission.objects.using(schema_editor.connection.alias).filter(wrapped_dek='').count()
    if remaining:
        raise RuntimeError(
            f"{remaining} soumission(s) d'appel d'offres ne sont pas chiffrées : lancez d'abord "
            "« python manage.py encrypt_tender_submissions » (migration 0003 appliquée), puis relancez migrate."
        )


class Migration(migrations.Migration):

    dependencies = [
        ('tenders', '0003_submission_encryption_fields'),
    ]

    operations = [
        migrations.RunPython(refuse_if_plaintext_remains, migrations.RunPython.noop),
        migrations.RemoveField(model_name='tendersubmission', name='amount'),
        migrations.RemoveField(model_name='tendersubmission', name='currency'),
        migrations.RemoveField(model_name='tendersubmission', name='note'),
    ]
