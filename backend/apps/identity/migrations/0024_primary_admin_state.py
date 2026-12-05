"""État de gouvernance « administration à régulariser » (L1-01-B10 ; ADR 0010 D9, §4.5, §10 ; ADR 0011 pour l'index ;
décision client Q17).

- `Organization.primary_admin_state` (`OK` par défaut, `MISSING`) et `primary_admin_missing_since`, index
  `org_primary_admin_state` (sans `status`, ADR 0011).
- Rattrapage : toute organisation, quel que soit son statut, sans appartenance `OWNER` `ACTIVE` d'un compte actif passe
  à `MISSING`, datée du dernier mouvement d'un ancien siège d'administrateur principal (sinon de la migration). Aucun rôle ni statut ne change (aucune promotion, Q17). Les sanctions relèvent
  d'un autre domaine et ne sont pas lues ici : la première exécution de `sync_organization_governance` corrige.

Retour arrière : retrait des deux colonnes et de l'index. Sans perte d'information qui ne se recalcule pas (hors date
d'entrée dans l'état) : la visibilité publique reste calculée sur les administrateurs principaux effectifs."""
from django.db import migrations, models
from django.db.models import Exists, Max, OuterRef
from django.utils import timezone


def mark_organizations_without_primary_admin(apps, schema_editor):
    Organization = apps.get_model('identity', 'Organization')
    Membership = apps.get_model('identity', 'Membership')
    led = Membership.objects.filter(
        organization_id=OuterRef('pk'), role='OWNER', status='ACTIVE', user__is_active=True,
    )
    now = timezone.now()
    for organization in Organization.objects.filter(~Exists(led), primary_admin_state='OK'):
        # Date d'entrée estimée : dernier mouvement d'un ancien siège d'administrateur principal (sinon, la migration).
        last_move = Membership.objects.filter(organization_id=organization.pk, role='OWNER').aggregate(
            last=Max('updated_at'),
        )['last']
        Organization.objects.filter(pk=organization.pk).update(
            primary_admin_state='MISSING', primary_admin_missing_since=last_move or now,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('identity', '0023_primary_admin_nomination'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='primary_admin_missing_since',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='organization',
            name='primary_admin_state',
            field=models.CharField(
                choices=[('OK', 'Administration en place'), ('MISSING', 'Administration à régulariser')],
                default='OK', max_length=10,
            ),
        ),
        migrations.AddIndex(
            model_name='organization',
            index=models.Index(
                fields=['primary_admin_state', 'primary_admin_missing_since'], name='org_primary_admin_state',
            ),
        ),
        migrations.RunPython(mark_organizations_without_primary_admin, migrations.RunPython.noop),
    ]
