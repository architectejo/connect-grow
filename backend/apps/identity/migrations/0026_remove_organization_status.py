"""Retrait du statut unique des organisations (L1-17-B1 ; ADR 0011 §4.1, §10.1).

Contraction de `0025` : `status` et `suspension_reason` disparaissent (le cycle de vie et les restrictions les
remplacent), l'index `org_status_type` aussi, et la permission `suspend_organization` est retirée des options du modèle
(remplacée par `impose_organizationrestriction` et `lift_organizationrestriction`). Aucun lecteur ne peut plus lire le
statut périmé : tout oubli échoue aux tests.

Retour arrière : schéma seulement (`status` revient à `ACTIVE`, `suspension_reason` vide) ; les valeurs sont reconstruites
par le retour arrière de `0025`, qui s'exécute ensuite.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('identity', '0025_organization_lifecycle_restrictions'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='organization',
            options={'permissions': [('archive_organization_staff', 'Peut archiver une organisation par décision du personnel'), ('review_organization_creation', "Peut lever la revue de création d'une organisation"), ('set_assurance_level', "Peut fixer le niveau d'assurance d'une organisation")]},
        ),
        migrations.RemoveIndex(
            model_name='organization',
            name='org_status_type',
        ),
        migrations.RemoveField(
            model_name='organization',
            name='status',
        ),
        migrations.RemoveField(
            model_name='organization',
            name='suspension_reason',
        ),
    ]
