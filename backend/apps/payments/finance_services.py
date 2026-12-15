"""Tableau de bord finance en lecture seule et exports CSV (L1-15).

Aucune donnée personnelle : ni payeur, ni numéro de téléphone, ni identifiant de contexte. Les montants viennent du
journal des paiements ; la plateforme ne prélève aucune commission (règle 6) : seul le montant de l'objet payé et les
frais du fournisseur, déjà portés par le paiement, sont restitués. Les statuts de paiement et de remboursement restent
distincts (règle 8).
"""
import csv
import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from apps.common.exception_handler import CodedAPIException
from apps.identity import step_up
from apps.moderation.services import record_audit

from . import states
from .models import Payment, ProviderEvent, ReconciliationCase, ReconciliationRun, Refund

VIEW_PERM = 'payments.view_finance_dashboard'
EXPORT_PERM = 'payments.export_finance'
DEFAULT_DAYS = 30
MAX_DAYS = 366
MAX_EXPORT_ROWS = 50000
GROUPINGS = ('day', 'month')
EXPORT_KINDS = ('payments', 'refunds', 'cases')


def ensure_can_view(user):
    if user is None or not user.is_active or not user.has_perm(VIEW_PERM):
        raise CodedAPIException("Action réservée au personnel financier.", 'DENY_PERMISSION', 403)


def ensure_can_export(user):
    if user is None or not user.is_active or not user.has_perm(EXPORT_PERM):
        raise CodedAPIException("Action réservée au personnel financier.", 'DENY_PERMISSION', 403)
    step_up.ensure_step_up(user)


def parse_period(params):
    """`from` / `to` (AAAA-MM-JJ, bornes incluses), 30 derniers jours par défaut. Renvoie des datetimes [début, fin[."""
    def one(name, default):
        raw = params.get(name)
        if not raw:
            return default
        try:
            return date.fromisoformat(raw)
        except ValueError:
            raise CodedAPIException({name: ["Date invalide (AAAA-MM-JJ)."]}, 'invalid', 400) from None

    today = timezone.localdate()
    end = one('to', today)
    start = one('from', end - timedelta(days=DEFAULT_DAYS - 1))
    if start > end:
        raise CodedAPIException({'from': ["La date de début est après la date de fin."]}, 'invalid', 400)
    if (end - start).days >= MAX_DAYS:
        raise CodedAPIException({'from': [f"La période ne peut pas dépasser {MAX_DAYS} jours."]}, 'invalid', 400)
    tz = timezone.get_current_timezone()
    return (start, end,
            timezone.make_aware(datetime.combine(start, time.min), tz),
            timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz))


def _money(value):
    return str(Decimal(value if value is not None else 0).quantize(Decimal('0.01')))


def build_dashboard(params):
    start, end, lo, hi = parse_period(params)
    grouping = params.get('group_by', 'day')
    if grouping not in GROUPINGS:
        raise CodedAPIException({'group_by': ["Valeurs permises : day, month."]}, 'invalid', 400)
    ok = Payment.objects.filter(status=states.SUCCESSFUL, confirmed_at__gte=lo, confirmed_at__lt=hi)

    by_purpose = {}
    for row in ok.values('purpose_type', 'currency').annotate(n=Count('id'), items=Sum('item_amount'),
                                                                fees=Sum('provider_fee'), total=Sum('total_amount')):
        by_purpose[(row['purpose_type'], row['currency'])] = row
    receipts = []
    purposes = list(states.PURPOSES) + sorted({p for p, _ in by_purpose} - set(states.PURPOSES))
    for purpose in purposes:  # tous les types, y compris à zéro : le tableau ne cache pas une ligne vide
        for currency in states.CURRENCIES:
            row = by_purpose.get((purpose, currency))
            receipts.append({
                'purpose_type': purpose, 'currency': currency, 'count': row['n'] if row else 0,
                'item_amount': _money(row and row['items']), 'provider_fee': _money(row and row['fees']),
                'total_amount': _money(row and row['total']),
            })

    trunc = TruncMonth if grouping == 'month' else TruncDate
    series = [
        {'period': row['period'].isoformat() if row['period'] else None, 'currency': row['currency'],
         'count': row['n'], 'total_amount': _money(row['total'])}
        for row in ok.annotate(period=trunc('confirmed_at')).values('period', 'currency')
        .annotate(n=Count('id'), total=Sum('total_amount')).order_by('period', 'currency')
    ]

    payments = Payment.objects.filter(created_at__gte=lo, created_at__lt=hi)
    payment_statuses = {s: 0 for s in states.PAYMENT_STATUSES}
    payment_statuses.update(dict(payments.values_list('status').annotate(n=Count('id'))))

    refunds = Refund.objects.filter(created_at__gte=lo, created_at__lt=hi)
    refund_statuses = {s: {'count': 0} for s in states.REFUND_STATUSES}
    for row in refunds.values('status', 'currency').annotate(n=Count('id'), amount=Sum('amount')):
        bucket = refund_statuses[row['status']]
        bucket['count'] += row['n']
        bucket.setdefault('by_currency', {})[row['currency']] = _money(row['amount'])

    events = ProviderEvent.objects.filter(created_at__gte=lo, created_at__lt=hi)
    outcomes = {(k or 'unprocessed'): n for k, n in events.values_list('outcome').annotate(n=Count('id'))}
    open_cases = dict(ReconciliationCase.objects.filter(status='OPEN').values_list('case_type').annotate(n=Count('id')))
    runs = ReconciliationRun.objects.order_by('-run_date', '-created_at')[:5]

    return {
        'period': {'from': start.isoformat(), 'to': end.isoformat(), 'group_by': grouping},
        'receipts_by_purpose': receipts,
        'receipts_series': series,
        'payment_statuses': payment_statuses,
        'refund_statuses': refund_statuses,
        'reconciliation': {
            'payments_to_reconcile': Payment.objects.filter(status=states.RECONCILIATION_REQUIRED).count(),
            'open_cases_by_type': open_cases,
            'open_cases_total': sum(open_cases.values()),
            'webhook_outcomes': outcomes,
            'last_runs': [
                {'provider': r.provider, 'run_date': r.run_date.isoformat(), 'status': r.status,
                 'local_count': r.local_count, 'provider_count': r.provider_count, 'cases_opened': r.cases_opened}
                for r in runs
            ],
        },
    }


_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def csv_safe(value):
    """Neutralise l'injection de formule (tableur) : toute cellule TEXTE commençant par `= + - @ tab CR` reçoit une
    apostrophe. Les nombres (Decimal, int) passent tels quels : un montant n'est jamais une chaîne ici."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _rows(kind, lo, hi):
    header, rows = _raw_rows(kind, lo, hi)
    return header, (tuple(csv_safe(cell) for cell in row) for row in rows)


def _raw_rows(kind, lo, hi):
    if kind == 'payments':
        header = ['reference', 'purpose_type', 'currency', 'method', 'provider', 'status', 'item_amount',
                  'provider_fee', 'total_amount', 'created_at', 'confirmed_at']
        qs = Payment.objects.filter(created_at__gte=lo, created_at__lt=hi).order_by('created_at', 'id')
        rows = ((p.public_reference, p.purpose_type, p.currency, p.method, p.provider, p.status, p.item_amount,
                 p.provider_fee, p.total_amount, p.created_at.isoformat(),
                 p.confirmed_at.isoformat() if p.confirmed_at else '') for p in qs[:MAX_EXPORT_ROWS])
    elif kind == 'refunds':
        header = ['reference', 'payment_reference', 'currency', 'amount', 'status', 'reason_code', 'source',
                  'created_at', 'refunded_at']
        qs = Refund.objects.filter(created_at__gte=lo, created_at__lt=hi).select_related('payment').order_by(
            'created_at', 'id')
        rows = ((r.public_reference, r.payment.public_reference, r.currency, r.amount, r.status, r.reason_code,
                 r.source, r.created_at.isoformat(), r.refunded_at.isoformat() if r.refunded_at else '')
                for r in qs[:MAX_EXPORT_ROWS])
    else:
        header = ['case_type', 'status', 'detail_code', 'payment_reference', 'created_at', 'resolved_at']
        qs = ReconciliationCase.objects.filter(created_at__gte=lo, created_at__lt=hi).select_related('payment').order_by(
            'created_at', 'id')
        rows = ((c.case_type, c.status, c.detail_code, c.payment.public_reference if c.payment else '',
                 c.created_at.isoformat(), c.resolved_at.isoformat() if c.resolved_at else '')
                for c in qs[:MAX_EXPORT_ROWS])
    return header, rows


def export_csv(actor, params):
    """CSV d'un journal financier (sans donnée personnelle). Le droit et la seconde authentification sont exigés, et
    l'export est journalisé (règle 12)."""
    ensure_can_export(actor)
    kind = params.get('kind', 'payments')
    if kind not in EXPORT_KINDS:
        raise CodedAPIException({'kind': ["Valeurs permises : payments, refunds, cases."]}, 'invalid', 400)
    start, end, lo, hi = parse_period(params)
    header, rows = _rows(kind, lo, hi)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    count = 0
    for row in rows:
        writer.writerow(row)
        count += 1
    record_audit(actor, 'FINANCE_EXPORT', details=f"kind={kind} from={start} to={end} rows={count}")
    return buffer.getvalue(), f"finance-{kind}-{start}-{end}.csv"
