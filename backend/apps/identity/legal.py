"""Textes légaux versionnés et trace de leur acceptation (CDC v1.2 §2.1, réponse client Q6, ECA-04, ECA-04b).

Les textes sont des fichiers Markdown du dépôt (`legal_texts/`), servis tels quels ; leur version en vigueur est
`models.LEGAL_TEXT_VERSIONS`. Les chemins viennent de registres fixes : aucun chemin n'est construit à partir
d'une donnée de la requête.

Publier une nouvelle version d'un document :
1. copier le fichier en vigueur, sans le modifier, dans `legal_texts/archive/` (ex. `cgu-2026-12-v1.md`) ;
2. ajouter cette version EN TÊTE de `LEGAL_TEXT_ARCHIVES[document]` ;
3. écrire le nouveau texte dans le fichier en vigueur, avec « Version <x> » en ligne 3 ;
4. changer la version de ce document, et de lui seul, dans `models.LEGAL_TEXT_VERSIONS` ;
5. ajouter l'empreinte du nouveau texte (`text_fingerprint(fichier)`) à `LEGAL_TEXT_FINGERPRINTS`, sans toucher aux
   empreintes déjà présentes.
Une version publiée ne se modifie pas et ne se réutilise pas : toute correction est une nouvelle version, que les
comptes existants acceptent par `POST me/legal/`. Un test compare chaque texte publié à son empreinte.
"""
import hashlib
from functools import lru_cache
from pathlib import Path

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from .models import LEGAL_DOCUMENT_CGU, LEGAL_DOCUMENT_PRIVACY, LEGAL_TEXT_VERSIONS, LegalAcceptance, User

LEGAL_TEXTS_DIR = Path(__file__).resolve().parent / 'legal_texts'
LEGAL_ARCHIVE_DIR = LEGAL_TEXTS_DIR / 'archive'
LEGAL_TEXT_FILES = {
    LEGAL_DOCUMENT_CGU: LEGAL_TEXTS_DIR / 'cgu.md',
    LEGAL_DOCUMENT_PRIVACY: LEGAL_TEXTS_DIR / 'confidentialite.md',
}
# Versions remplacées, de la plus récente à la plus ancienne : `(version, LEGAL_ARCHIVE_DIR / fichier)`.
LEGAL_TEXT_ARCHIVES = {
    LEGAL_DOCUMENT_CGU: (),
    LEGAL_DOCUMENT_PRIVACY: (),
}
# Empreinte (`text_fingerprint`) de chaque texte publié, en vigueur ou archivé : une ligne ne change jamais, car des
# comptes ont accepté exactement ce texte.
LEGAL_TEXT_FINGERPRINTS = {
    (LEGAL_DOCUMENT_CGU, '2026-12-v1'): '7dec8bf02aca3e31fd4e094aed43cb5a88745c155a9b363db5506db641d665c2',
    (LEGAL_DOCUMENT_PRIVACY, '2026-12-v1'): 'cefdf2caf20da56c170e349bdea1b8a4cf0fc62fb4ca6e95f10909d4508620c9',
}


def current_versions():
    """Copie des versions en vigueur, par document."""
    return dict(LEGAL_TEXT_VERSIONS)


@lru_cache(maxsize=None)
def _read_text(path):
    return path.read_text(encoding='utf-8')


def text_fingerprint(path):
    """SHA-256 du texte, fins de ligne normalisées en LF (Git peut les convertir selon le poste)."""
    text = path.read_text(encoding='utf-8')  # CRLF et CR lus comme LF
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _published_files(kind):
    """`{version: fichier}` d'un document connu, de la version en vigueur à la plus ancienne."""
    return dict([(LEGAL_TEXT_VERSIONS[kind], LEGAL_TEXT_FILES[kind]), *LEGAL_TEXT_ARCHIVES[kind]])


def get_legal_versions(kind):
    """`{'kind', 'current', 'versions'}` (de la plus récente à la plus ancienne), ou None si le document est inconnu."""
    if kind not in LEGAL_TEXT_FILES:
        return None
    return {'kind': kind, 'current': LEGAL_TEXT_VERSIONS[kind], 'versions': list(_published_files(kind))}


def get_legal_text(kind, version=None):
    """`{'kind', 'version', 'body', 'is_current'}` du texte demandé (version en vigueur par défaut), ou None si le
    document ou la version est inconnu."""
    if kind not in LEGAL_TEXT_FILES:
        return None
    current = LEGAL_TEXT_VERSIONS[kind]
    if version is None:
        version = current
    path = _published_files(kind).get(version)
    if path is None:
        return None
    return {'kind': kind, 'version': version, 'body': _read_text(path), 'is_current': version == current}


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
    ce compte : idempotent (utilisé par `seed_demo`, relançable, et par `reaccept`)."""
    already = set(LegalAcceptance.objects.filter(user=user).values_list('document', 'version'))
    missing = {document: version for document, version in versions.items() if (document, version) not in already}
    if missing:
        record_acceptances(user, missing, source=source)
    return missing


def reaccept(user, versions):
    """Acceptation, par un compte existant, des versions en vigueur (`{document: version}`, déjà contrôlées). 401 si le
    compte vient d'être supprimé."""
    with transaction.atomic():
        # Écriture neutre qui verrouille le compte (SQLite ignore `select_for_update` ; sous MySQL, verrou de ligne) : de
        # deux envois simultanés, le second attend le premier, puis lit ses lignes et n'en ajoute aucune. Aucune ligne
        # trouvée (Django compte aussi les lignes inchangées, y compris sous MySQL) : le compte a été supprimé entre-temps.
        if not User.objects.filter(pk=user.pk).update(is_active=F('is_active')):
            raise AuthenticationFailed("Ce compte n'existe plus.", 'user_not_found')
        ensure_acceptances(user, versions, source=LegalAcceptance.SOURCE_REACCEPT)


def get_acceptance_status(user):
    """Dernière acceptation par document, versions en vigueur et indicateur « à jour » (chaque version en vigueur a été
    acceptée, à quelque date que ce soit : une acceptation enregistrée n'est jamais redemandée)."""
    latest, accepted = {}, set()
    for acceptance in LegalAcceptance.objects.filter(user=user).order_by('document', '-accepted_at', '-created_at'):
        latest.setdefault(acceptance.document, acceptance)
        accepted.add((acceptance.document, acceptance.version))
    current = current_versions()
    acceptances = [
        {'document': document, 'version': latest[document].version, 'accepted_at': latest[document].accepted_at}
        for document in LEGAL_TEXT_FILES if document in latest
    ]
    up_to_date = accepted.issuperset(current.items())
    return {'acceptances': acceptances, 'current': current, 'up_to_date': up_to_date}
