"""Semis : interrupteurs d'objets payés, réglages, capacités, plans et formules de promotion DE DÉMONSTRATION.

Les prix, quotas et durées ci-dessous sont des valeurs INDICATIVES de démonstration (doc 05 §19 « TBD » : le client
n'a pas encore donné ses prix). Ils sont marqués `is_demo` (jamais vendables en production) et modifiables dans le
back-office (règle 11). Retour arrière : supprime exactement les lignes semées.
"""
from django.db import migrations
from django.utils import timezone

PLAN_CODES = ('FREE', 'PLAN_PRO_DEMO', 'PLAN_PREMIUM_DEMO')
PACKAGE_CODES = ('BOOST_7_DEMO', 'BOOST_30_DEMO')

CAPABILITIES = (
    ('CAP-PUB-LISTING', "Offres actives", 'COUNT'),
    ('CAP-TEAM-MEMBER', "Membres d'équipe", 'COUNT'),
    ('CAP-PROMO-CREDIT', "Crédits de promotion", 'COUNT'),
    ('CAP-ANALYTICS', "Niveau de statistiques", 'LEVEL'),
)
# (code produit, nom, description, période, [(capacité, limite, illimité, niveau)], {devise: prix})
PLANS = (
    ('FREE', "Gratuit", "Socle gratuit (valeurs de démonstration).", None, True, (
        ('CAP-PUB-LISTING', 10, False, ''), ('CAP-TEAM-MEMBER', 3, False, ''),
        ('CAP-PROMO-CREDIT', 0, False, ''), ('CAP-ANALYTICS', None, False, 'BASIC'),
    ), {}),
    ('PLAN_PRO_DEMO', "Pro (démo)", "Plan indicatif de démonstration : prix et quotas fictifs.", 30, False, (
        ('CAP-PUB-LISTING', 50, False, ''), ('CAP-TEAM-MEMBER', 10, False, ''),
        ('CAP-PROMO-CREDIT', 2, False, ''), ('CAP-ANALYTICS', None, False, 'STANDARD'),
    ), {'USD': '10.00', 'CDF': '28000.00'}),
    ('PLAN_PREMIUM_DEMO', "Premium (démo)", "Plan indicatif de démonstration : prix et quotas fictifs.", 30, False, (
        ('CAP-PUB-LISTING', None, True, ''), ('CAP-TEAM-MEMBER', 50, False, ''),
        ('CAP-PROMO-CREDIT', 5, False, ''), ('CAP-ANALYTICS', None, False, 'ADVANCED'),
    ), {'USD': '25.00', 'CDF': '70000.00'}),
)
PACKAGES = (
    ('BOOST_7_DEMO', "Boost 7 jours (démo)", "Mise en avant « Sponsorisé » pendant 7 jours (prix fictif).", 7,
     {'USD': '3.00', 'CDF': '8500.00'}),
    ('BOOST_30_DEMO', "Boost 30 jours (démo)", "Mise en avant « Sponsorisé » pendant 30 jours (prix fictif).", 30,
     {'USD': '10.00', 'CDF': '28000.00'}),
)


def seed(apps, schema_editor):
    PurposeSwitch = apps.get_model('payments', 'PurposeSwitch')
    PaymentsSettings = apps.get_model('payments', 'PaymentsSettings')
    PromotionsSettings = apps.get_model('payments', 'PromotionsSettings')
    Capability = apps.get_model('payments', 'Capability')
    Product = apps.get_model('payments', 'Product')
    Version = apps.get_model('payments', 'ProductVersion')
    VersionCap = apps.get_model('payments', 'ProductVersionCapability')
    Price = apps.get_model('payments', 'ProductPrice')
    Package = apps.get_model('payments', 'PromotionPackage')
    PackagePrice = apps.get_model('payments', 'PromotionPackagePrice')
    import uuid

    for purpose, enabled in (('plan', True), ('promotion', True), ('ticket', False), ('subscription', False),
                             ('donation', False)):
        PurposeSwitch.objects.get_or_create(purpose_type=purpose, defaults={'enabled': enabled})
    PaymentsSettings.objects.get_or_create(pk=uuid.UUID(int=1))
    PromotionsSettings.objects.get_or_create(pk=uuid.UUID(int=1))
    caps = {}
    for code, label, limit_type in CAPABILITIES:
        caps[code], _ = Capability.objects.get_or_create(code=code, defaults={'label': label, 'limit_type': limit_type})
    for order, (code, name, description, period, is_free, limits, prices) in enumerate(PLANS):
        product, _ = Product.objects.get_or_create(
            code=code, defaults={'family': 'PLAN', 'is_free': is_free, 'is_demo': True, 'sort_order': order})
        version, _ = Version.objects.get_or_create(product=product, version=1, defaults={
            'status': 'PUBLISHED', 'name': name, 'description': description, 'period_days': period,
            'eligible_holder_types': ['USER', 'PROVIDER', 'ORGANIZATION'], 'published_at': timezone.now(),
        })
        for cap_code, limit, unlimited, level in limits:
            VersionCap.objects.get_or_create(version=version, capability=caps[cap_code], defaults={
                'limit_int': limit, 'unlimited': unlimited, 'level_code': level, 'is_provisional': True})
        for currency, amount in prices.items():
            Price.objects.get_or_create(version=version, currency=currency, defaults={'amount': amount})
    for order, (code, name, description, days, prices) in enumerate(PACKAGES):
        package, _ = Package.objects.get_or_create(code=code, defaults={
            'name': name, 'description': description, 'duration_days': days, 'is_demo': True, 'sort_order': order})
        for currency, amount in prices.items():
            PackagePrice.objects.get_or_create(package=package, currency=currency, defaults={'amount': amount})


def unseed(apps, schema_editor):
    """Supprime les lignes semées, si elles n'ont pas déjà servi (une version achetée est protégée)."""
    Product = apps.get_model('payments', 'Product')
    Version = apps.get_model('payments', 'ProductVersion')
    VersionCap = apps.get_model('payments', 'ProductVersionCapability')
    Price = apps.get_model('payments', 'ProductPrice')
    Package = apps.get_model('payments', 'PromotionPackage')
    PackagePrice = apps.get_model('payments', 'PromotionPackagePrice')
    Capability = apps.get_model('payments', 'Capability')
    PurposeSwitch = apps.get_model('payments', 'PurposeSwitch')
    versions = Version.objects.filter(product__code__in=PLAN_CODES)
    Price.objects.filter(version__in=versions).delete()
    VersionCap.objects.filter(version__in=versions).delete()
    versions.delete()
    Product.objects.filter(code__in=PLAN_CODES).delete()
    PackagePrice.objects.filter(package__code__in=PACKAGE_CODES).delete()
    Package.objects.filter(code__in=PACKAGE_CODES).delete()
    Capability.objects.filter(code__in=[c[0] for c in CAPABILITIES]).delete()
    PurposeSwitch.objects.filter(purpose_type__in=('plan', 'promotion', 'ticket', 'subscription', 'donation')).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('payments', '0002_replace_transaction'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
