"""ECA-02 (ADR 0013), étape 3 : suppression des colonnes en clair `amount`, `currency` et `note`.

Garde : la migration échoue s'il reste une soumission non chiffrée. Procédure : `migrate tenders 0003`, puis
`python manage.py encrypt_tender_submissions`, puis `migrate`. Retour arrière (dev et test seulement,
refusé ailleurs) : `migrate tenders 0003` recrée les colonnes vides, puis `encrypt_tender_submissions --reverse --yes`
restaure les valeurs en clair.

La garde de retour arrière est posée en DERNIÈRE opération (son inverse s'exécute donc en premier) : sous MySQL, le DDL
n'est pas transactionnel, et un refus arrivant après la recréation des colonnes laisserait le schéma à moitié revenu.
Elle reste aussi en tête (inverse de la première opération), par défense en profondeur.
"""
from django.db import migrations, models


def refuse_if_plaintext_remains(apps, schema_editor):
    submission = apps.get_model('tenders', 'TenderSubmission')
    rows = submission.objects.using(schema_editor.connection.alias)
    not_encrypted = rows.filter(wrapped_dek='').count()
    empty_payload = rows.exclude(wrapped_dek='').filter(payload_enc='').count()
    problems = []
    if not_encrypted:
        problems.append(
            f"{not_encrypted} soumission(s) d'appel d'offres ne sont pas chiffrées : lancez d'abord "
            "« python manage.py encrypt_tender_submissions » (migration 0003 appliquée), puis relancez migrate."
        )
    if empty_payload:
        problems.append(
            f"{empty_payload} soumission(s) ont une clé de données mais un contenu chiffré vide (ligne incohérente, "
            "la commande de chiffrement ne la corrige pas) : examinez-les avant de supprimer les colonnes en clair."
        )
    if problems:
        raise RuntimeError(' '.join(problems))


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
        # Inverse exécuté EN PREMIER lors d'un retour arrière : refus avant tout DDL.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_in_production),
    ]
