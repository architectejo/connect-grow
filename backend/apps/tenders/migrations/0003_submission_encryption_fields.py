"""ECA-02 (ADR 0013), étape 1 : colonnes du contenu chiffré ; `amount` et `currency` deviennent tolérants au vide.

Les colonnes en clair restent jusqu'à la migration 0004, le temps de lancer `encrypt_tender_submissions`."""
from django.db import migrations, models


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
            field=models.CharField(blank=True, default='', max_length=3),
        ),
    ]
