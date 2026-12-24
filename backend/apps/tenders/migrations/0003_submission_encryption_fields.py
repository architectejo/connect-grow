"""ECA-02 (ADR 0013), étape 1 : colonnes du contenu chiffré ; `amount`, `currency` et `note` deviennent nullables : pendant la fenêtre 0003 -> 0004, le code courant (qui ne
connaît plus ces colonnes) peut insérer des soumissions.

Les colonnes en clair restent jusqu'à la migration 0004, le temps de lancer `encrypt_tender_submissions`.

Retour arrière refusé tant qu'il reste des lignes chiffrées : il supprimerait les colonnes chiffrées (contenu perdu) et
remettrait `amount` non nul sur des lignes qui n'en ont plus. La garde est la DERNIÈRE opération (son inverse s'exécute
en premier), donc avant tout DDL, ce qui compte sous MySQL (DDL non transactionnel)."""
from django.db import migrations, models


def refuse_if_encrypted_rows(apps, schema_editor):
    submission = apps.get_model('tenders', 'TenderSubmission')
    encrypted = submission.objects.using(schema_editor.connection.alias).exclude(wrapped_dek='').count()
    if encrypted:
        raise RuntimeError(
            f"Retour arrière de la migration 0003 refusé : {encrypted} soumission(s) chiffrée(s) perdraient leur contenu. "
            "En dev/test seulement : « python manage.py encrypt_tender_submissions --reverse --yes » d'abord."
        )


class Migration(migrations.Migration):

    dependencies = [
        ('tenders', '0002_tender_lock_seq'),
    ]

    operations = [
        migrations.AddField(
            model_name='tendersubmission',
            name='payload_enc',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='tendersubmission',
            name='wrapped_dek',
            field=models.CharField(blank=True, default='', max_length=200),
        ),
        migrations.AddField(
            model_name='tendersubmission',
            name='key_version',
            field=models.CharField(blank=True, db_index=True, default='', max_length=20),
        ),
        migrations.AlterField(
            model_name='tendersubmission',
            name='amount',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        migrations.AlterField(
            model_name='tendersubmission',
            name='currency',
            field=models.CharField(blank=True, default='', max_length=3, null=True),
        ),
        migrations.AlterField(
            model_name='tendersubmission',
            name='note',
            field=models.TextField(blank=True, default='', null=True),
        ),
        # Inverse exécuté EN PREMIER lors d'un retour arrière : refus avant tout DDL.
        migrations.RunPython(migrations.RunPython.noop, refuse_if_encrypted_rows),
    ]
