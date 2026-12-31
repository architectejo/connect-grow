"""Questions de présélection d'une offre (ECA-09-S2) : normalisation, contrôles et termes refusés.

Appelé par `services.py`, qui gère les droits, le verrou de l'offre et le journal. Chaque question est reconstruite champ
par champ : il n'existe ni « bonne réponse », ni question éliminatoire, ni note (règle 4, CDC §3.13).
"""
import re
import unicodedata
import uuid

from rest_framework import serializers, status

from apps.common.exception_handler import CodedAPIException

KIND_YES_NO = 'YES_NO'
KIND_SINGLE_CHOICE = 'SINGLE_CHOICE'
KIND_SHORT_TEXT = 'SHORT_TEXT'
KINDS = (KIND_YES_NO, KIND_SINGLE_CHOICE, KIND_SHORT_TEXT)

FIELD = 'screening_questions'


class TermRefused(Exception):
    """Interne : au moins un terme refusé. Interceptée HORS de la transaction pour que le journal survive au refus."""

    def __init__(self, errors, terms):
        super().__init__(errors)
        self.errors = errors
        self.terms = terms


def _clean(value):
    """Espaces et retours à la ligne réduits à un espace ; toute autre valeur est laissée au contrôle de forme."""
    return ' '.join(value.split()) if isinstance(value, str) else value


def _normalize(item):
    """Normalisation tolérante (aucune erreur ici) : sert d'abord à savoir si la liste change."""
    if not isinstance(item, dict):
        return None
    options = item.get('options')
    if options is None:
        options = []
    elif isinstance(options, list):
        options = [_clean(option) for option in options]
    return {
        'id': item.get('id'), 'kind': item.get('kind'), 'text': _clean(item.get('text')),
        'required': item.get('required', False), 'options': options,
    }


def _content(question):
    """Ce qui fait une question, sans son identifiant."""
    if question is None:
        return None
    return (question['kind'], question['text'], question['required'], question['options'])


def _unstorable(value):
    """Caractère nul ou substitution isolée : la base ou l'encodage de la réponse les refuseraient."""
    return isinstance(value, str) and any(char == '\x00' or '\ud800' <= char <= '\udfff' for char in value)


def _form_error(question):
    if question is None:
        return "la question est mal formée."
    if question['kind'] not in KINDS:
        return "le type de question est inconnu."
    if not isinstance(question['text'], str) or not question['text']:
        return "le texte est obligatoire."
    if _unstorable(question['text']):
        return "le texte contient un caractère non permis."
    if not isinstance(question['required'], bool):
        return "le caractère obligatoire doit valoir vrai ou faux."
    options = question['options']
    if question['kind'] != KIND_SINGLE_CHOICE:
        return "les choix sont réservés aux questions à choix unique." if options != [] else None
    if not isinstance(options, list) or len(options) < 2:
        return "il faut au moins deux choix."
    if not all(isinstance(option, str) and option for option in options):
        return "chaque choix doit être un texte non vide."
    if any(_unstorable(option) for option in options):
        return "un choix contient un caractère non permis."
    if len({option.casefold() for option in options}) != len(options):
        return "deux choix sont identiques."
    return None


def _limit_error(settings_row, question):
    if len(question['text']) > settings_row.screening_question_max_length:
        return f"le texte ne doit pas dépasser {settings_row.screening_question_max_length} caractères."
    if len(question['options']) > settings_row.screening_max_options:
        return f"{settings_row.screening_max_options} choix au plus."
    if any(len(option) > settings_row.screening_option_max_length for option in question['options']):
        return f"un choix ne doit pas dépasser {settings_row.screening_option_max_length} caractères."
    return None


def _words(value):
    """Mots comparables : sans accents ni caractères invisibles, sans casse, coupés sur tout le reste."""
    decomposed = unicodedata.normalize('NFKD', value)
    kept = ''.join(char for char in decomposed if unicodedata.category(char) not in ('Mn', 'Cf'))
    return re.findall(r'[^\W_]+', kept.casefold())


def _refused_term(settings_row, question):
    """Premier terme réglé présent dans le texte ou un choix, en mots entiers et contigus ; sinon `None`."""
    texts = [_words(value) for value in (question['text'], *question['options'])]
    for line in settings_row.screening_forbidden_terms.splitlines():
        term = _words(line)
        if not term:
            continue
        size = len(term)
        if any(words[start:start + size] == term for words in texts for start in range(len(words) - size + 1)):
            return line.strip()
    return None


def resolve(settings_row, current, incoming, *, has_applications):
    """Nouvelle liste à enregistrer, ou `None` si rien ne change (rien n'est alors contrôlé ni écrit).

    `has_applications` : fonction sans argument, vraie si l'offre a une candidature, retirée comprise. Elle doit être
    appelée sous le verrou de l'offre.
    """
    questions = [_normalize(item) for item in incoming]
    existing = [_content(question) for question in current]
    if [_content(question) for question in questions] == existing:
        return None
    if not settings_row.screening_questions_enabled:
        raise CodedAPIException(
            "Les questions de présélection ne sont pas disponibles.", 'screening_disabled', status.HTTP_409_CONFLICT,
        )
    if has_applications():
        raise CodedAPIException(
            "Une candidature a déjà été reçue : les questions ne peuvent plus être modifiées. "
            "Publiez une nouvelle offre pour les changer.",
            'screening_questions_locked', status.HTTP_409_CONFLICT,
        )
    # Une limite abaissée ne bloque pas l'existant : on garde au moins le nombre actuel.
    maximum = max(settings_row.screening_max_questions, len(current))
    if len(questions) > maximum:
        raise serializers.ValidationError({FIELD: [f"{maximum} questions au plus."]})
    errors = [
        f"Question {number} : {error}"
        for number, error in enumerate((_form_error(question) for question in questions), start=1) if error
    ]
    if errors:
        raise serializers.ValidationError({FIELD: errors})

    terms = []
    for number, question in enumerate(questions, start=1):
        if _content(question) in existing:  # question inchangée : ni longueurs ni termes revus
            continue
        error = _limit_error(settings_row, question)
        if error:
            errors.append(f"Question {number} : {error}")
        term = _refused_term(settings_row, question)
        if term:
            errors.append(f"Question {number} : le terme « {term} » n'est pas permis.")
            if term not in terms:
                terms.append(term)
    if terms:
        raise TermRefused(errors, terms)
    if errors:
        raise serializers.ValidationError({FIELD: errors})

    known, used, rows = {question['id'] for question in current}, set(), []
    for question in questions:
        identifier = question['id']
        if not isinstance(identifier, str) or identifier not in known or identifier in used:
            identifier = str(uuid.uuid4())
        used.add(identifier)
        rows.append({
            'id': identifier, 'kind': question['kind'], 'text': question['text'], 'required': question['required'],
            'options': list(question['options']),
        })
    return rows
