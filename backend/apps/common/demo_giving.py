"""Données FICTIVES de démonstration : campagnes ONG, dons et abonnements aux services (DEMO-H). Idempotent.

Séparé de `seed_demo` (un seul appel). Passe par les `services.py` : les règles métier s'appliquent, et chaque don ou
période payée est confirmé par le VRAI parcours (le faux fournisseur envoie son webhook signé à la vue du webhook).
Aucune commission, aucun portefeuille : le reversement direct à l'organisation ou au prestataire est simulé.
"""
import io
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.campaigns import services as campaigns_services
from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.identity import services as identity_services
from apps.payments import conf as payments_conf
from apps.payments import services as payment_services
from apps.subscriptions import services as subscriptions_services

PAYER_MSISDN = '+243000000001'  # numéro de test du faux fournisseur : 0001 = succès

# (clé, titre, description, utilisation des fonds, objectif, devise, jours avant la fin, publiée)
CAMPAIGNS = (
    ('livres', "Des livres pour Makala",
     "Campagne fictive de démonstration : constituer une bibliothèque de quartier à Makala pour les enfants et les "
     "adultes en alphabétisation.",
     "Achat de livres et de rayonnages, rémunération de deux animateurs pendant six mois.",
     '2000.00', 'USD', 60, True),
    ('eau', "Eau potable pour l'école de Makala",
     "Campagne fictive de démonstration : installer un point d'eau potable dans l'école partenaire de l'ONG.",
     "Forage, pompe, réservoir et entretien pendant un an.",
     '5000000.00', 'CDF', 45, True),
    ('ordinateurs', "Ordinateurs pour la salle numérique",
     "Campagne fictive en brouillon : équiper la salle d'initiation au numérique (à publier pendant la démonstration).",
     "Dix ordinateurs reconditionnés, onduleurs et câblage.",
     '3000.00', 'USD', 90, False),
)
# (compte, campagne, montant, anonyme, message). Un seul parcours de dons : la campagne « livres ».
DONATIONS = (
    ('alice', 'livres', '25.00', False, "Bon courage à toute l'équipe !"),
    ('benoit', 'livres', '50.00', True, ""),
    ('chantal', 'livres', '10.00', False, ""),
    ('david', 'livres', '100.00', True, "Pour les enfants de Makala."),
)
# (propriétaire : clé d'organisation ou 'provider', nom, description, prix, devise, périodicité)
PLANS = (
    ('tech', "Maintenance informatique mensuelle",
     "Formule fictive : une visite de maintenance et l'assistance à distance chaque mois.", '30.00', 'USD', 'MONTHLY'),
    ('tech', "Pack sécurité annuel",
     "Formule fictive : audit annuel, sauvegardes et antivirus pour un petit bureau.", '250.00', 'USD', 'ANNUAL'),
    ('provider', "Contrôle électrique trimestriel",
     "Formule fictive : contrôle de l'installation électrique de la maison chaque trimestre.", '45000.00', 'CDF',
     'QUARTERLY'),
)
# (compte, indice de la formule, jours écoulés depuis la souscription). 25 jours sur une formule mensuelle : la fenêtre
# de renouvellement est ouverte (démonstration du rappel et du renouvellement par un nouveau paiement).
SUBSCRIPTIONS = (
    ('chantal', 0, 25),
    ('david', 0, 3),
    ('esther', 2, 3),
    ('alice', 1, 3),
)


@contextmanager
def _days_ago(days):
    real_now = timezone.now
    offset = timedelta(days=days)
    with mock.patch('django.utils.timezone.now', lambda: real_now() - offset):
        yield


def _provider_ready():
    return (payments_conf.provider_name() == 'fake' and payments_conf.fake_provider_allowed()
            and bool(payments_conf.fake_webhook_secret()))


def _deliver(payment_id, drain):
    """Le faux fournisseur envoie son webhook SIGNÉ à la vue du webhook, comme un vrai opérateur."""
    payment = payment_services.get_payment(payment_id)
    call_command('fake_provider_deliver', payment=payment.public_reference, stdout=io.StringIO())
    drain()


def seed(users, organizations, sellers, picture, drain, warn) -> dict:
    """Crée campagnes, dons, formules et abonnements. Renvoie des compteurs pour le compte rendu de `seed_demo`."""
    ready = _provider_ready()
    if ready:
        # Interrupteurs « dons » et « abonnements » : éteints par défaut, allumés pour la démonstration (journalisé).
        payment_services.set_purpose_enabled('donation', True)
        payment_services.set_purpose_enabled('subscription', True)
    else:
        warn("Dons et abonnements payants sautés : le faux fournisseur de paiement n'est pas activé.")
    campaigns = _campaigns(users, organizations, picture, warn)
    if ready:
        _donations(users, campaigns, drain, warn)
    plans = _plans(sellers, warn)
    if ready:
        _subscriptions(users, plans, drain, warn)
    return {'campaigns': len(campaigns), 'plans': len(plans)}


def _campaigns(users, organizations, picture, warn) -> dict:
    owner, organization_id = users['gerant.ong'], organizations['ong']
    result = {}
    for key, title, description, funds_use, goal, currency, days, published in CAMPAIGNS:
        try:
            campaign = campaigns_services.find_campaign(organization_id, title)
            if campaign is None:
                ctx = identity_services.authorize_on(owner, CONTEXT_ORGANIZATION, organization_id, 'org.edit_profile')
                campaign = campaigns_services.create_campaign(owner, ctx, {
                    'title': title, 'description': description, 'funds_use': funds_use, 'goal_amount': Decimal(goal),
                    'currency': currency, 'ends_at': timezone.now() + timedelta(days=days),
                    'image': picture(title, (21, 128, 94), f'campaign-{key}.jpg'),
                })
                if published:
                    campaign = campaigns_services.publish(owner, campaign.pk)
            result[key] = campaign
        except APIException as exc:
            warn(f"Campagne « {title} » non créée : {exc.detail}")
    return result


def _donations(users, campaigns, drain, warn):
    for account, key, amount, anonymous, message in DONATIONS:
        campaign = campaigns.get(key)
        if campaign is None:
            continue
        try:
            result = campaigns_services.create_donation(
                user=users[account], campaign_id=campaign.pk, amount=Decimal(amount), anonymous=anonymous,
                message=message, idempotency_key=f'demo-seed-donation-{account}-{key}', method='MPESA',
                msisdn=PAYER_MSISDN,
            )
            donation = result.donation
            if donation.status == 'PENDING_PAYMENT' and donation.payment_id:
                _deliver(donation.payment_id, drain)
        except APIException as exc:
            warn(f"Don de {account} pour « {campaign.title} » non obtenu : {exc.detail}")


def _plans(sellers, warn) -> list:
    plans = []
    for owner_key, name, description, price, currency, period in PLANS:
        context_type, context_id, actor = sellers[owner_key]
        try:
            plan = subscriptions_services.find_plan(context_type, context_id, name)
            if plan is None:
                ctx = identity_services.authorize_on(actor, context_type, context_id, subscriptions_services.CAP_CREATE)
                plan = subscriptions_services.create_plan(actor, ctx, {
                    'name': name, 'description': description, 'price': Decimal(price), 'currency': currency,
                    'period': period,
                })
            plans.append(plan)
        except APIException as exc:
            warn(f"Formule « {name} » non créée : {exc.detail}")
            plans.append(None)
    return plans


def _subscriptions(users, plans, drain, warn):
    for account, index, age in SUBSCRIPTIONS:
        plan = plans[index] if index < len(plans) else None
        if plan is None:
            continue
        try:
            # L'horloge reculée donne une période déjà entamée ; le webhook reste signé et vérifié comme d'habitude.
            with _days_ago(age):
                result = subscriptions_services.subscribe(
                    user=users[account], plan_id=plan.pk, idempotency_key=f'demo-seed-subscription-{account}-{index}',
                    method='MPESA', msisdn=PAYER_MSISDN,
                )
                charge = subscriptions_services.first_charge(result.subscription.pk)
                if charge is not None and charge.status == 'PENDING_PAYMENT' and charge.payment_id:
                    _deliver(charge.payment_id, drain)
        except APIException as exc:
            warn(f"Abonnement de {account} à « {plan.name} » non obtenu : {exc.detail}")
