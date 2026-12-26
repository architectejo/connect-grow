"""Semis : les formules de promotion DE DÉMONSTRATION coûtent 1 crédit de plan (ECA-03 Q4). Les formules réelles ne
sont jamais touchées : `credit_cost` se règle au back-office (règle 11). Retour arrière : remet la valeur à vide pour
les formules de démonstration."""
from django.db import migrations


def seed(apps, schema_editor):
    Package = apps.get_model('payments', 'PromotionPackage')
    Package.objects.filter(is_demo=True, credit_cost__isnull=True).update(credit_cost=1)


def unseed(apps, schema_editor):
    Package = apps.get_model('payments', 'PromotionPackage')
    Package.objects.filter(is_demo=True).update(credit_cost=None)


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0006_promotion_credits'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
