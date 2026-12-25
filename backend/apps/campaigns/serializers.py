"""Entrées (validation DRF) et représentations JSON (dictionnaires explicites : rien d'autre ne sort).

Aucune liste de donateurs publique (règle 10) : la fiche publique ne porte que le total et le nombre de dons.
"""
from decimal import Decimal

from rest_framework import serializers

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_USER
from apps.common.image_uploads import validate_uploaded_image
from apps.identity import services as identity_services
from apps.payments import services as payment_services
from apps.payments.serializers import payment_dict

from . import services


class CampaignInput(serializers.Serializer):
    title = serializers.CharField(min_length=5, max_length=150)
    description = serializers.CharField(min_length=20, max_length=5000)
    funds_use = serializers.CharField(min_length=10, max_length=1000)
    goal_amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    currency = serializers.ChoiceField(choices=('USD', 'CDF'))
    starts_at = serializers.DateTimeField(required=False, allow_null=True)
    ends_at = serializers.DateTimeField()
    image = serializers.ImageField(required=False, allow_null=True, validators=[validate_uploaded_image])
    donations_enabled = serializers.BooleanField(required=False)


class DonationInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    currency = serializers.ChoiceField(choices=('USD', 'CDF'), required=False)
    anonymous = serializers.BooleanField(required=False, default=False)
    message = serializers.CharField(max_length=300, required=False, allow_blank=True, default='')


class SuspendInput(serializers.Serializer):
    reason_code = serializers.CharField(max_length=30, required=False, allow_blank=True)


def iso(value):
    return serializers.DateTimeField().to_representation(value) if value else None


def _absolute(request, path):
    return request.build_absolute_uri(path) if path else None


def _organization(request, summary, organization_id, with_photo=True):
    data = {'id': str(organization_id), 'display_name': summary.display_name if summary else None}
    if with_photo:
        data['photo'] = _absolute(request, summary.photo) if summary else None
    return data


class CampaignPresenter:
    """Prépare en lot les organisations et totaux d'une page de campagnes (pas de N+1 externe)."""

    def __init__(self, request, campaigns):
        campaigns = list(campaigns)
        self.request = request
        self.config = services.get_settings()
        self.organizations = identity_services.get_seller_summaries(
            [(CONTEXT_ORGANIZATION, c.organization_id) for c in campaigns])
        ids = [c.pk for c in campaigns]
        self.totals = services.totals_by_campaign(ids)
        self.management = services.counts_for_management(ids)

    def card(self, campaign):
        total, count = self.totals[campaign.pk]
        summary = self.organizations.get((CONTEXT_ORGANIZATION, campaign.organization_id))
        return {
            'id': str(campaign.pk), 'title': campaign.title, 'status': campaign.status,
            'image': _absolute(self.request, campaign.image.url if campaign.image else None),
            'organization': _organization(self.request, summary, campaign.organization_id),
            'goal_amount': str(campaign.goal_amount), 'currency': campaign.currency,
            'collected_amount': str(total), 'donations_count': count,
            'progress_percent': int(total * 100 / campaign.goal_amount) if campaign.goal_amount > 0 else 0,
            'starts_at': iso(campaign.starts_at), 'ends_at': iso(campaign.ends_at),
            'donations_open': services.closed_reason(campaign, self.config) is None,
        }

    def detail(self, campaign, managed=False):
        reason = services.closed_reason(campaign, self.config)
        minimum, maximum = services.amount_limits(campaign.currency, self.config)
        data = {
            **self.card(campaign), 'description': campaign.description, 'funds_use': campaign.funds_use,
            'closed_at': iso(campaign.closed_at),
            'donation': {
                'open': reason is None, 'closed_reason': reason, 'min_amount': str(minimum),
                'max_amount': str(maximum), 'suggested_amounts': services.suggested_amounts(campaign.currency, self.config),
            },
        }
        if managed:
            counts = self.management[campaign.pk]
            data.update(
                donations_enabled=campaign.donations_enabled, status_reason=campaign.status_reason,
                published_at=iso(campaign.published_at), suspended_at=iso(campaign.suspended_at),
                pending_donations=counts['pending'], anonymous_donations_count=counts['anonymous'],
            )
        return data


class DonationPresenter:
    """Dons d'une page, avec organisations et paiements lus par lot."""

    def __init__(self, request, donations):
        donations = list(donations)
        self.request = request
        self.organizations = identity_services.get_seller_summaries(
            [(CONTEXT_ORGANIZATION, d.campaign.organization_id) for d in donations])
        self.payments = payment_services.get_payments_by_ids([d.payment_id for d in donations if d.payment_id])

    def donation(self, donation):
        campaign = donation.campaign
        payment = self.payments.get(donation.payment_id) if donation.payment_id else None
        summary = self.organizations.get((CONTEXT_ORGANIZATION, campaign.organization_id))
        return {
            'id': str(donation.pk), 'status': donation.status, 'status_reason': donation.status_reason,
            'campaign': {
                'id': str(campaign.pk), 'title': campaign.title, 'status': campaign.status,
                'organization': _organization(self.request, summary, campaign.organization_id, with_photo=False),
            },
            'amount': str(donation.amount), 'currency': donation.currency, 'anonymous': donation.is_anonymous,
            'message': donation.message, 'created_at': iso(donation.created_at),
            'confirmed_at': iso(donation.confirmed_at),
            'payment': payment_dict(payment) if payment else None,
        }


def managed_donations(donations):
    """Vue de l'ONG : nom d'affichage public pour un don non anonyme, rien pour un don anonyme (règle 10)."""
    donations = list(donations)
    named = [(CONTEXT_USER, d.donor_id) for d in donations if not d.is_anonymous]
    summaries = identity_services.get_seller_summaries(named) if named else {}
    rows = []
    for donation in donations:
        summary = None if donation.is_anonymous else summaries.get((CONTEXT_USER, donation.donor_id))
        rows.append({
            'id': str(donation.pk), 'status': donation.status, 'amount': str(donation.amount),
            'currency': donation.currency, 'anonymous': donation.is_anonymous,
            'donor': {'display_name': summary.display_name} if summary else None,
            'message': donation.message, 'confirmed_at': iso(donation.confirmed_at),
        })
    return rows
