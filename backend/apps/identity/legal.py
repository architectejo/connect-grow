"""Textes légaux versionnés et trace de leur acceptation (CDC v1.2 §2.1, réponse client Q6, ECA-04).

Les textes sont des fichiers Markdown du dépôt (`legal_texts/`), servis tels quels ; leur version en vigueur est
`models.LEGAL_TEXT_VERSIONS`. Les chemins viennent d'un dictionnaire fixe : aucun chemin n'est construit à partir
d'une donnée de la requête.
"""
from functools import lru_cache
from pathlib import Path

from django.utils import timezone

from .models import LEGAL_DOCUMENT_CGU, LEGAL_DOCUMENT_PRIVACY, LEGAL_TEXT_VERSIONS, LegalAcceptance

LEGAL_TEXTS_DIR = Path(__file__).resolve().parent / 'legal_texts'
LEGAL_TEXT_FILES = {
    LEGAL_DOCUMENT_CGU: LEGAL_TEXTS_DIR / 'cgu.md',
    LEGAL_DOCUMENT_PRIVACY: LEGAL_TEXTS_DIR / 'confidentialite.md',
}


def current_versions():
    """Copie des versions en vigueur, par document."""
    return dict(LEGAL_TEXT_VERSIONS)


@lru_cache(maxsize=None)
def _read_text(kind):
    return LEGAL_TEXT_FILES[kind].read_text(encoding='utf-8')


def get_legal_text(kind):
    """`{'kind', 'version', 'body'}` du texte demandé, ou None si le document est inconnu."""
    if kind not in LEGAL_TEXT_FILES:
        return None
    return {'kind': kind, 'version': LEGAL_TEXT_VERSIONS[kind], 'body': _read_text(kind)}


def record_acceptances(user, versions, source=LegalAcceptance.SOURCE_REGISTER):
    """Enregistre l'acceptation de chaque document (`{document: version}`) à la même date. À appeler dans la
    transaction qui crée ou modifie le compte."""
    now = timezone.now()
    LegalAcceptance.objects.bulk_create([
        LegalAcceptance(user=user, document=document, version=version, accepted_at=now, source=source)
        for document, version in versions.items()
    ])


def ensure_acceptances(user, versions, source):
    """Comme `record_acceptances`, mais n'enregistre que les couples (document, version) pas encore acceptés par
    ce compte : idempotent (utilisé par `seed_demo`, relançable)."""
    already = set(LegalAcceptance.objects.filter(user=user).values_list('document', 'version'))
    missing = {document: version for document, version in versions.items() if (document, version) not in already}
    if missing:
        record_acceptances(user, missing, source=source)
    return missing


def get_acceptance_status(user):
    """Dernière acceptation par document, versions en vigueur et indicateur « à jour »."""
    latest = {}
    for acceptance in LegalAcceptance.objects.filter(user=user).order_by('document', '-accepted_at', '-created_at'):
        latest.setdefault(acceptance.document, acceptance)
    current = current_versions()
    acceptances = [
        {'document': document, 'version': latest[document].version, 'accepted_at': latest[document].accepted_at}
        for document in LEGAL_TEXT_FILES if document in latest
    ]
    up_to_date = all(document in latest and latest[document].version == version for document, version in current.items())
    return {'acceptances': acceptances, 'current': current, 'up_to_date': up_to_date}
