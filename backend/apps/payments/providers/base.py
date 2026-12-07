"""Interface du fournisseur de paiement (ADR 0009 §12). Aucun appel réel sans autorisation explicite.

`payments.services` ne parle qu'à cette interface. Les secrets viennent de l'environnement ; une signature
se vérifie en temps constant ; un événement ne se stocke qu'après vérification.
"""
import abc
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional


class ProviderError(Exception):
    """Erreur du fournisseur."""


class ProviderTimeout(ProviderError):
    """Délai dépassé ou fournisseur injoignable : l'état distant est INCONNU (jamais un échec supposé)."""


class ProviderRejected(ProviderError):
    """Refus définitif de la demande (numéro invalide…) : le paiement n'a pas été créé côté fournisseur."""


class InvalidSignature(Exception):
    """Signature absente, fausse ou hors fenêtre. `reason` : code court, sans donnée du corps."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class InvalidPayload(Exception):
    """Événement signé mais illisible."""


@dataclass(frozen=True)
class ChargeRequest:
    merchant_reference: str
    amount: Decimal
    currency: str
    method: str
    msisdn: str = field(default='', repr=False)  # jamais journalisé
    # Bénéficiaire d'un reversement direct (« TYPE:uuid ») ; vide quand les fonds sont destinés à la plateforme.
    beneficiary_reference: str = ''


@dataclass(frozen=True)
class ChargeResult:
    provider_reference: str


@dataclass(frozen=True)
class RemoteStatus:
    status: str  # SUCCESS, FAILED, PENDING, UNKNOWN
    amount: Optional[Decimal] = None
    currency: str = ''
    provider_reference: str = ''


@dataclass(frozen=True)
class RefundRequest:
    merchant_reference: str  # référence du remboursement chez nous
    payment_reference: str
    provider_payment_reference: str
    amount: Decimal
    currency: str
    scenario_hint: str = ''  # 4 derniers chiffres du numéro (faux fournisseur seulement)


@dataclass(frozen=True)
class ParsedEvent:
    event_id: str
    kind: str  # PAYMENT, REFUND
    outcome: str  # SUCCESS, FAILED
    merchant_reference: str
    provider_reference: str
    amount: Optional[Decimal]
    currency: str
    payload: dict  # liste blanche, stockable


@dataclass(frozen=True)
class StatementLine:
    merchant_reference: str
    provider_reference: str
    kind: str
    amount: Decimal
    currency: str
    status: str  # SUCCESS, FAILED, PENDING


class PaymentProvider(abc.ABC):
    name = ''
    supports_merchant_payout = False
    accepted_methods = ()

    @abc.abstractmethod
    def create_payment(self, request: ChargeRequest) -> ChargeResult:
        """DOIT être idempotent par `merchant_reference` : une retransmission après coupure ne débite jamais deux fois."""

    @abc.abstractmethod
    def fetch_status(self, merchant_reference: str) -> RemoteStatus: ...

    @abc.abstractmethod
    def verify_signature(self, raw_body: bytes, headers, tolerance_seconds: int, now: Optional[datetime] = None) -> None:
        """Lève `InvalidSignature`. Comparaison à temps constant."""

    @abc.abstractmethod
    def parse_event(self, raw_body: bytes) -> ParsedEvent:
        """Lève `InvalidPayload`."""

    @abc.abstractmethod
    def create_refund(self, request: RefundRequest) -> str:
        """Renvoie la référence fournisseur du remboursement."""

    @abc.abstractmethod
    def fetch_refund_status(self, merchant_reference: str) -> RemoteStatus: ...

    @abc.abstractmethod
    def fetch_statement(self, day: date) -> list: ...
