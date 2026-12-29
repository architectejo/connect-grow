"""Semis : formules de promotion DE DÉMONSTRATION de 24 heures et de 3 jours (ECA-08-S1, PRM-001).

Prix fictifs (`is_demo` : jamais vendables en production), modifiables au back-office comme le coût en crédits
(règle 11). Les formules de démonstration de 7 et 30 jours sont décalées dans la liste pour qu'elle reste triée par
durée, sauf si leur ordre a été réglé au back-office. Une formule existant déjà sous le même code n'est pas touchée.
Retour arrière : supprime les formules semées jamais utilisées, désactive les autres (historique conservé). Une
formule ainsi désactivée le reste si la migration est réappliquée : il faut la réactiver au back-office.
"""
from django.db import migrations

# (code, nom, description, jours, rang, {devise: prix})
PACKAGES = (
    ('BOOST_24H_DEMO', "Boost 24 heures (démo)", "Mise en avant « Sponsorisé » pendant 24 heures (prix fictif).", 1, 0,
     {'USD': '1.00', 'CDF': '2800.00'}),
    ('BOOST_3_DEMO', "Boost 3 jours (démo)", "Mise en avant « Sponsorisé » pendant 3 jours (prix fictif).", 3, 1,
     {'USD': '2.00', 'CDF': '5500.00'}),
)
# (code, rang semé par 0003, rang après insertion des formules courtes)
REORDERED = (('BOOST_7_DEMO', 0, 2), ('BOOST_30_DEMO', 1, 3))


def seed(apps, schema_editor):
    Package = apps.get_model('payments', 'PromotionPackage')
    PackagePrice = apps.get_model('payments', 'PromotionPackagePrice')
    for code, before, after in REORDERED:
        Package.objects.filter(code=code, is_demo=True, sort_order=before).update(sort_order=after)
    for code, name, description, days, order, prices in PACKAGES:
        package, created = Package.objects.get_or_create(code=code, defaults={
            'name': name, 'description': description, 'duration_days': days, 'is_demo': True, 'sort_order': order,
            'credit_cost': 1})
        if created:
            for currency, amount in prices.items():
                PackagePrice.objects.create(package=package, currency=currency, amount=amount)


def unseed(apps, schema_editor):
    Package = apps.get_model('payments', 'PromotionPackage')
    PackagePrice = apps.get_model('payments', 'PromotionPackagePrice')
    Promotion = apps.get_model('payments', 'Promotion')
    for package in Package.objects.filter(code__in=[p[0] for p in PACKAGES], is_demo=True):
        if Promotion.objects.filter(package=package).exists():
            Package.objects.filter(pk=package.pk).update(is_active=False)
        else:
            PackagePrice.objects.filter(package=package).delete()
            package.delete()
    for code, before, after in REORDERED:
        Package.objects.filter(code=code, is_demo=True, sort_order=after).update(sort_order=before)


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0007_seed_credit_cost'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
