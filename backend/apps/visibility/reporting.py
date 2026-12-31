"""Statistiques de visibilité par offre, par contexte vendeur et par promotion, et export CSV (L1-14, CDC 3.6).

Couche de LECTURE qui assemble les compteurs de `visibility` avec ce que d'autres domaines exposent par leurs
`services.py` (favoris, contacts, abonnés, promotions). Aucun autre domaine n'importe ce module, et
`visibility.services` reste sans dépendance métier.

- Agrégats journaliers seulement : aucune donnée de visiteur, aucune ventilation par visiteur (règle 10).
- L'activité des fiches et les emplacements « Sponsorisé » sont dans des blocs séparés (règle 5).
- Aucune note ni score (règle 4).

L'autorisation est faite par l'appelant (les vues), avant tout appel.
"""
import csv
import io
from datetime import date, timedelta

from django.utils import timezone

from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER
from apps.follows import services as follows_services
from apps.marketplace import services as marketplace_services
from apps.payments import plans_services, promotions_services

from . import services

PERIOD_CHOICES = (7, 30, 90)
DEFAULT_PERIOD = 30
TOP_OFFERS_LIMIT = 5
PROMOTIONS_LIMIT = 50
FOLLOWABLE = (CONTEXT_ORGANIZATION, CONTEXT_PROVIDER)


def _days(start: date, end: date) -> list:
    return [start + timedelta(days=n) for n in range((end - start).days + 1)]


def _periods(length: int, end: date) -> tuple:
    """((début, fin) courant, (début, fin) précédent), de même longueur et contigus."""
    start = end - timedelta(days=length - 1)
    return (start, end), (start - timedelta(days=length), start - timedelta(days=1))


def _period_dict(start, end):
    return {'days': (end - start).days + 1, 'from': start.isoformat(), 'to': end.isoformat()}


def _comparison(current: int, previous: int) -> dict:
    change = round((current - previous) * 100 / previous, 1) if previous else None
    return {'current': current, 'previous': previous, 'change_percent': change}


def _activity(start, end, *, offer_id=None, seller=None, followers_of=None) -> list:
    """Une ligne par jour (jours sans activité compris). `new_followers` seulement si `followers_of`."""
    target = {'offer_id': offer_id, 'seller': seller}
    counters = services.get_counter_series(start, end, **target)
    favorites = marketplace_services.count_favorites_by_day(start, end, **target)
    followers = follows_services.count_new_followers_by_day(*followers_of, start, end) if followers_of else None
    today = timezone.localdate()
    rows = []
    for day in _days(start, end):
        counter = counters.get(day, {})
        contacts = counter.get('contacts', 0)
        if day == today:
            contacts = max(contacts, marketplace_services.count_contacts_on(day, **target))
        row = {
            'date': day.isoformat(), 'views': counter.get('views', 0), 'contacts': contacts,
            'shares': counter.get('shares', 0), 'favorites': favorites.get(day, 0),
        }
        if followers is not None:
            row['new_followers'] = followers.get(day, 0)
        rows.append(row)
    return rows


def _totals(current_rows, previous_rows) -> dict:
    metrics = [key for key in current_rows[0] if key != 'date']
    return {
        key: _comparison(sum(r[key] for r in current_rows), sum(r[key] for r in previous_rows)) for key in metrics
    }


def _sponsored_rows(promotion_ids, start, end) -> list:
    series = services.get_sponsored_series(promotion_ids, start, end)
    return [
        {'date': day.isoformat(), 'impressions': series.get(day, (0, 0))[0], 'clicks': series.get(day, (0, 0))[1]}
        for day in _days(start, end)
    ]


def _overlaps(promotion, start, end) -> bool:
    return (timezone.localtime(promotion.starts_at).date() <= end
            and (promotion.ends_at is None or timezone.localtime(promotion.ends_at).date() >= start))


def _sponsored_block(promotions, current, previous) -> dict:
    ids = [p.id for p in promotions]
    rows = _sponsored_rows(ids, *current)
    totals = _totals(rows, _sponsored_rows(ids, *previous))
    listed = [p for p in promotions if _overlaps(p, *current)][:PROMOTIONS_LIMIT]
    per_promotion = services.get_sponsored_totals([p.id for p in listed], *current)
    return {
        'label': promotions_services.SPONSORED_LABEL,
        'series': rows,
        'totals': totals,
        'promotions': [
            {
                'id': str(p.id), 'status': p.status, 'target_type': p.target_type, 'target_id': str(p.target_id),
                'starts_at': p.starts_at, 'ends_at': p.ends_at,
                'impressions': per_promotion.get(p.id, (0, 0))[0], 'clicks': per_promotion.get(p.id, (0, 0))[1],
            }
            for p in listed
        ],
    }


def offer_report(offer, days: int, today=None) -> dict:
    """`offer` : `marketplace.services.OfferInfo` déjà autorisée."""
    current, previous = _periods(days, today or timezone.localdate())
    rows = _activity(*current, offer_id=offer.id)
    promotions = promotions_services.list_started_promotions(
        offer.seller_context_type, offer.seller_context_id, target_offer_id=offer.id,
    )
    return {
        'scope': 'offer', 'id': str(offer.id), 'name': offer.title,
        'period': _period_dict(*current), 'previous_period': _period_dict(*previous),
        'series': rows,
        'totals': _totals(rows, _activity(*previous, offer_id=offer.id)),
        'sponsored': _sponsored_block(promotions, current, previous),
    }


def context_report(context_type, context_id, name: str, days: int, today=None) -> dict:
    """Profil ou organisation : toutes ses offres, abonnés (organisation et prestataire), offres les plus vues."""
    current, previous = _periods(days, today or timezone.localdate())
    seller = (context_type, context_id)
    followers_of = seller if context_type in FOLLOWABLE else None
    rows = _activity(*current, seller=seller, followers_of=followers_of)
    top = services.get_top_offers(seller, *current, limit=TOP_OFFERS_LIMIT)
    offers = marketplace_services.get_offers_by_ids([offer_id for offer_id, _, _ in top])
    return {
        'scope': 'context', 'context': {'type': context_type, 'id': str(context_id)}, 'name': name,
        'period': _period_dict(*current), 'previous_period': _period_dict(*previous),
        'series': rows,
        'totals': _totals(rows, _activity(*previous, seller=seller, followers_of=followers_of)),
        'followers_total': follows_services.followers_count(*seller) if followers_of else None,
        'top_offers': [
            {'id': str(offer_id), 'title': offers[offer_id].title, 'views': views, 'contacts': contacts}
            for offer_id, views, contacts in top if offer_id in offers
        ],
        'sponsored': _sponsored_block(
            promotions_services.list_started_promotions(context_type, context_id), current, previous,
        ),
    }


def _target_name(promotion) -> str:
    name = promotions_services.get_target_name(promotion.target_type, promotion.target_id)
    if name is not None:
        return name
    if promotion.target_type == 'OFFER':
        offer = marketplace_services.get_offer(promotion.target_id)
        return offer.title if offer else "Annonce supprimée"
    profile = marketplace_services.get_public_seller_profile(CONTEXT_ORGANIZATION, promotion.target_id)
    return profile.summary.display_name if profile else "Organisation"


def promotion_report(promotion, today=None) -> dict:
    """Affichages et clics pendant la période payée (bornée à aujourd'hui) ; activité de la cible comparée à la
    période de même longueur qui précède le démarrage. `promotion` : `PromotionStatsInfo` déjà autorisée."""
    report = {
        'scope': 'promotion', 'id': str(promotion.id), 'label': promotions_services.SPONSORED_LABEL,
        'status': promotion.status,
        'target': {'type': promotion.target_type, 'id': str(promotion.target_id), 'name': _target_name(promotion)},
        'starts_at': promotion.starts_at, 'ends_at': promotion.ends_at,
        'period': None, 'previous_period': None, 'series': [],
        'totals': {'impressions': 0, 'clicks': 0, 'click_rate_percent': None},
        'target_activity': None,
    }
    if promotion.starts_at is None:
        return report
    start = timezone.localtime(promotion.starts_at).date()
    end = today or timezone.localdate()
    if promotion.ends_at is not None:
        end = min(end, timezone.localtime(promotion.ends_at).date())
    end = max(end, start)
    current, previous = _periods((end - start).days + 1, end)
    rows = _sponsored_rows([promotion.id], *current)
    impressions, clicks = sum(r['impressions'] for r in rows), sum(r['clicks'] for r in rows)
    if promotion.target_type == 'OFFER':
        target = {'offer_id': promotion.target_id}
    elif promotion.target_type == 'ORGANIZATION':
        seller = (CONTEXT_ORGANIZATION, promotion.target_id)
        target = {'seller': seller, 'followers_of': seller}
    else:
        target = None  # aucun compteur d'activité pour ce type de cible (événement, emploi, campagne)
    report.update({
        'period': _period_dict(*current), 'previous_period': _period_dict(*previous), 'series': rows,
        'totals': {
            'impressions': impressions, 'clicks': clicks,
            'click_rate_percent': round(clicks * 100 / impressions, 1) if impressions else None,
        },
        'target_activity': (_totals(_activity(*current, **target), _activity(*previous, **target))
                            if target else None),
    })
    return report


# --- Export CSV ---------------------------------------------------------------------------------------------------

def csv_export_allowed(context_type, context_id) -> bool:
    """Droit COMMERCIAL (niveau de statistiques du plan), jamais une permission (règle 2) : s'ajoute à `stats.view`.
    Seuil réglé en back-office ; vide : ouvert à tous."""
    minimum = services.get_visibility_settings().csv_export_min_level
    if not minimum:
        return True
    limit = plans_services.get_effective_limits(
        context_type, context_id, codes={plans_services.CAP_ANALYTICS}, with_usage=False,
    ).get(plans_services.CAP_ANALYTICS)
    level = limit['level'] if limit else None
    order = plans_services.LEVEL_ORDER
    return level in order and order.index(level) >= order.index(minimum)


_FORMULA_PREFIXES = ('=', '+', '-', '@', '＝', '＋', '－', '＠')


def safe_cell(value):
    """Neutralise l'injection de formules dans un tableur : un texte qui commence (après d'éventuels espaces) par un
    caractère de formule, ou par un caractère de contrôle, est préfixé d'une apostrophe. Les retours à la ligne et
    tabulations sont remplacés par des espaces. Les nombres restent des nombres."""
    if not isinstance(value, str):
        return value
    starts_with_control = value[:1] in ('\t', '\r', '\n')
    text = ''.join(' ' if ord(char) < 32 else char for char in value)
    if starts_with_control or text.lstrip().startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


_ACTIVITY_COLUMNS = (
    ('views', "Vues"), ('contacts', "Contacts"), ('shares', "Partages"), ('favorites', "Favoris ajoutés"),
    ('new_followers', "Nouveaux abonnés"),
)
_SPONSORED_COLUMNS = (('impressions', "Affichages (Sponsorisé)"), ('clicks', "Clics (Sponsorisé)"))


def to_csv(report: dict) -> str:
    """Une ligne par jour, séparateur `;` (tableurs en français), marque d'ordre des octets UTF-8."""
    if report['scope'] == 'promotion':
        name, activity, sponsored = report['target']['name'], None, report['series']
    else:
        name, activity, sponsored = report['name'], report['series'], report['sponsored']['series']
    columns = [c for c in _ACTIVITY_COLUMNS if activity and c[0] in activity[0]]
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=';', lineterminator='\r\n')
    writer.writerow(["Date", "Élément"] + [label for _, label in columns + list(_SPONSORED_COLUMNS)])
    for index, row in enumerate(sponsored):
        values = [activity[index][key] for key, _ in columns] + [row[key] for key, _ in _SPONSORED_COLUMNS]
        writer.writerow([row['date'], safe_cell(name)] + values)
    return '﻿' + buffer.getvalue()
