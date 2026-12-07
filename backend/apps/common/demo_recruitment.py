"""Données FICTIVES de démonstration : emplois, candidatures, appels d'offres (DEMO-E). Idempotent.

Séparé de `seed_demo` (un seul appel). Passe par les `services.py` : les règles métier s'appliquent.
"""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.identity import services as identity_services
from apps.jobs import services as jobs_services
from apps.tenders import services as tenders_services

PDF = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n'

# (organisation, intitulé, contrat, jours avant la date limite, description)
JOBS = (
    ('tech', "Technicien de maintenance informatique", 'CDI', 21,
     "Poste fictif : dépannage de postes et de réseaux chez nos clients de Kinshasa."),
    ('tech', "Stagiaire développeur web", 'STAGE', 14, "Stage fictif de six mois au sein de l'équipe technique."),
    ('mode', "Couturier ou couturière confirmé(e)", 'CDD', 30, "Poste fictif en atelier : coupe et finitions."),
    ('ong', "Animateur d'ateliers numériques", 'CDD', 25, "Poste fictif : animer des ateliers d'initiation."),
    ('ong', "Bénévole pour la journée de lecture", 'BENEVOLAT', 10, "Mission fictive de bénévolat à Makala."),
    ('auto', "Mécanicien automobile", 'CDI', 18, "Poste fictif : entretien et diagnostic de véhicules."),
)
# (compte, organisation, intitulé, message, statut final)
APPLICATIONS = (
    ('alice', 'tech', "Technicien de maintenance informatique", "Je suis disponible dès le mois prochain.", 'SHORTLISTED'),
    ('benoit', 'tech', "Technicien de maintenance informatique", "Trois ans d'expérience en réseaux.", 'INTERVIEW'),
    ('chantal', 'tech', "Technicien de maintenance informatique", "Candidature spontanée fictive.", None),
    ('david', 'tech', "Stagiaire développeur web", "Étudiant en dernière année d'informatique.", None),
    ('esther', 'mode', "Couturier ou couturière confirmé(e)", "Dix ans de couture sur mesure.", 'SELECTED'),
    ('alice', 'ong', "Bénévole pour la journée de lecture", "Je souhaite aider les enfants à lire.", None),
)
# (organisation émettrice, référence, objet, jours avant la clôture (négatif : déjà clos), description)
TENDERS = (
    ('ong', 'AO-2026-001', "Fourniture de vingt ordinateurs portables", 12,
     "Appel fictif : vingt ordinateurs portables pour nos salles d'initiation au numérique."),
    ('ong', 'AO-2026-002', "Impression de supports pédagogiques", 20,
     "Appel fictif : impression de cinq cents manuels d'alphabétisation."),
    ('mode', 'AO-2026-003', "Livraison de tissu wax en gros", -2,
     "Appel fictif, déjà clos : approvisionnement en tissu pour la saison."),
)
# (référence, soumissionnaire, montant, devise, note)
BIDS = (
    ('AO-2026-001', 'tech', '5200.00', 'USD', "Matériel reconditionné garanti un an."),
    ('AO-2026-001', 'auto', '5900.00', 'USD', "Livraison sous dix jours."),
    ('AO-2026-003', 'tech', '2100.00', 'USD', "Offre fictive."),
    ('AO-2026-003', 'events', '1950.00', 'USD', "Offre fictive, paiement à la livraison."),
)


@contextmanager
def _days_ago(days):
    real_now = timezone.now
    with mock.patch('django.utils.timezone.now', lambda: real_now() - timedelta(days=days)):
        yield


def _pdf(name):
    return SimpleUploadedFile(name, PDF, content_type='application/pdf')


def seed(users, organizations, owners, warn):
    """`users` : {clé de compte: User} ; `organizations` : {clé: id} ; `owners` : {clé d'organisation: User}.
    `warn(texte)` consigne un avertissement. Renvoie `(offres, candidatures, appels, soumissions)` créés ou présents."""
    offers, applications, tenders, bids = {}, 0, {}, 0
    for key, title, contract, days, description in JOBS:
        organization_id = organizations[key]
        offer_id = jobs_services.find_offer_id(organization_id, title)
        if offer_id is None:
            try:
                with _days_ago(5):
                    offer_id = jobs_services.create_offer(owners[key], organization_id, {
                        'title': title, 'contract_type': contract, 'description': description,
                        'requirements_essential': "Sérieux et goût du travail en équipe (démonstration).",
                        'salary_text': "Selon profil", 'deadline': timezone.now() + timedelta(days=days + 5),
                    }).pk
            except APIException as exc:
                warn(f"Offre d'emploi « {title} » non créée : {exc.detail}")
                continue
        offers[(key, title)] = offer_id
    for account, key, title, message, final_status in APPLICATIONS:
        offer_id = offers.get((key, title))
        if offer_id is None:
            continue
        user = users[account]
        try:
            if not jobs_services.has_application(user.pk, offer_id):
                jobs_services.apply(user, offer_id, cv=_pdf(f'cv-{account}.pdf'), message=message, consent=True)
            if final_status:
                application = jobs_services.get_my_application(user.pk, offer_id)
                jobs_services.set_application_status(owners[key], application.pk, final_status)
            applications += 1
        except APIException as exc:
            warn(f"Candidature de {account} pour « {title} » impossible : {exc.detail}")

    for key, reference, title, days, description in TENDERS:
        organization_id = organizations[key]
        tender_id = tenders_services.find_tender_id(organization_id, reference)
        if tender_id is None:
            offset = 6 if days < 0 else 0
            try:
                with _days_ago(offset):
                    tender_id = tenders_services.create_tender(owners[key], organization_id, {
                        'reference': reference, 'title': title, 'description': description,
                        'conditions': "Document PDF détaillant l'offre technique et financière (démonstration).",
                        'closes_at': timezone.now() + timedelta(days=days + offset),
                    }).pk
            except APIException as exc:
                warn(f"Appel d'offres {reference} non créé : {exc.detail}")
                continue
        tenders[reference] = (tender_id, days < 0)
    for reference, bidder_key, amount, currency, note in BIDS:
        found = tenders.get(reference)
        if found is None:
            continue
        tender_id, closed = found
        context_id = organizations[bidder_key]
        if tenders_services.has_submission(tender_id, CONTEXT_ORGANIZATION, context_id):
            bids += 1
            continue
        try:
            with _days_ago(4 if closed else 0):
                ctx = identity_services.authorize_on(
                    owners[bidder_key], CONTEXT_ORGANIZATION, context_id, tenders_services.CAP_MANAGE,
                )
                tenders_services.submit(
                    owners[bidder_key], ctx, tender_id, amount=Decimal(amount), currency=currency,
                    document=_pdf(f'offre-{bidder_key}.pdf'), note=note,
                )
            bids += 1
        except APIException as exc:
            warn(f"Soumission {bidder_key} pour {reference} impossible : {exc.detail}")
    tenders_services.open_due_tenders()
    return len(offers), applications, len(tenders), bids
