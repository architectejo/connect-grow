"""Données FICTIVES de démonstration des modules récents : géolocalisation, diffusion sociale, support, push, KYB,
interrupteurs et comptes du personnel (DEMO-4). Idempotent. Passe par les `services.py` (aucun modèle importé)."""
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.exceptions import APIException

from apps.common.contexts import CONTEXT_ORGANIZATION
from apps.geo import services as geo_services
from apps.identity import services as identity_services
from apps.moderation.services import record_audit
from apps.notifications import services as notification_services
from apps.platform_core import features
from apps.social import services as social_services
from apps.social.providers import FakeSocialProvider, SocialDeliveryError
from apps.support import services as support_services

PDF = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n'

# Positions approximatives du centre des communes de Kinshasa (latitude, longitude) ; le service les arrondit encore.
COMMUNE_POINTS = {
    'Gombe': (-4.3095, 15.3004), 'Limete': (-4.3367, 15.3500), 'Lemba': (-4.3860, 15.3190),
    'Ngaliema': (-4.3500, 15.2400), 'Kalamu': (-4.3470, 15.3070), 'Bandalungwa': (-4.3380, 15.2960),
    'Kasa-Vubu': (-4.3400, 15.3130), 'Makala': (-4.3920, 15.2900), 'Kintambo': (-4.3210, 15.2700),
    'Barumbu': (-4.3000, 15.3250), 'Lingwala': (-4.3180, 15.2950), 'Matete': (-4.3830, 15.3420),
    'Ngaba': (-4.3990, 15.3100),
}
STAFF_GROUPS = {'support': 'Support', 'finance': 'Finance', 'verif': 'Vérification', 'admin': 'Administrateur'}
GEO_VISITOR = 'alice'
KYB_ORGANIZATIONS = ('tech', 'mode', 'ong')
KYB_VALIDITY_MONTHS = 12  # durée de validité des pièces de démonstration (réglée via le service identity)
KYB_AGES_DAYS =(10, 150, 340, 60)  # ancienneté de la décision : plus elle est vieille, plus l'expiration est proche
SOCIAL_ORGANIZATION = 'tech'
DEMO_USER = 'alice'
PUSH_ENDPOINT = 'https://push.example.com/demo/alice-navigateur'
TICKETS = (
    ('ACCOUNT', "Je ne reçois pas mon code de confirmation",
     "Bonjour, je n'ai pas reçu le code par SMS à l'inscription. Pouvez-vous m'aider ?", None),
    ('VERIFICATION', "Que signifie le badge de vérification ?",
     "Bonjour, je voudrais comprendre ce que le badge de mon organisation garantit.",
     "Bonjour, le badge indique précisément quelles pièces ont été contrôlées (par exemple le RCCM). Il ne s'achète "
     "pas et n'est pas une garantie de qualité. N'hésitez pas à nous réécrire."),
)


class _FirstAttemptFails(FakeSocialProvider):
    """Faux fournisseur : la première publication échoue (pour montrer une publication relançable)."""

    def __init__(self):
        self.failed = False

    def publish(self, **kwargs):
        if not self.failed:
            self.failed = True
            raise SocialDeliveryError("Page injoignable (échec simulé pour la démonstration).")
        return super().publish(**kwargs)


def staff_groups(users):
    """Comptes du personnel : groupes de `setup_roles` et accès au back-office."""
    for key, group_name in STAFF_GROUPS.items():
        user = users[key]
        group = Group.objects.filter(name=group_name).first()
        if group is None:
            raise RuntimeError(f"Groupe « {group_name} » absent : lancez setup_roles.")
        user.groups.add(group)
        if not user.is_staff:
            user.is_staff = True
            user.save(update_fields=['is_staff'])


def feature_switches():
    """Tous les interrupteurs du catalogue allumés (changement journalisé)."""
    for item in features.get_all():
        if not item['enabled']:
            features.set_enabled(
                item['key'], True,
                on_change=lambda flag, old: record_audit(
                    None, 'SETTINGS_CHANGED', target=flag, details=f'feature={flag.key}; enabled=True'),
            )


def geo(users, sellers, offers, offer_specs, organization_specs, organizations, warnings):
    """Positions approximatives des offres et des organisations, puis consentement du compte visiteur."""
    visitor = users[GEO_VISITOR]
    if geo_services.has_consent(visitor):
        return  # déjà fait : le consentement est posé en dernier
    for index, spec in enumerate(offer_specs):
        title, commune = spec[1], spec[3]
        if title not in offers or commune not in COMMUNE_POINTS:
            continue
        lat, lng = COMMUNE_POINTS[commune]
        shift = (index % 5 - 2) * 0.004  # évite d'empiler les offres d'une même commune
        actor = sellers[offers[title][1]][2]
        geo_services.set_point(actor, 'OFFER', offers[title][0].pk, lat + shift, lng - shift)
    for spec in organization_specs:
        if spec['commune'] in COMMUNE_POINTS:
            lat, lng = COMMUNE_POINTS[spec['commune']]
            organization_id = organizations[spec['key']]
            geo_services.set_point(users[spec['owner']], 'ORGANIZATION', organization_id, lat, lng,
                                   context=(CONTEXT_ORGANIZATION, organization_id))
    geo_services.set_consent(visitor, True)


def connect_social(users, organizations, organization_specs):
    """Page Facebook fictive de l'organisation principale (avant la création des contenus qu'elle relaie)."""
    owner = users[next(s['owner'] for s in organization_specs if s['key'] == SOCIAL_ORGANIZATION)]
    organization_id = organizations[SOCIAL_ORGANIZATION]
    if social_services.get_connection(owner, organization_id) is None:
        social_services.connect(
            owner, organization_id, page_id='demo-page-fictive', page_name="Démo Fleuve Informatique (page fictive)",
            token='jeton-fictif-de-demonstration',
            options={'publish_events': True, 'publish_campaigns': True, 'publish_jobs': True},
        )


def publish_social(users, organizations, organization_specs, warnings):
    """Envoie les publications en file avec le faux fournisseur ; la première échoue (relançable). Une fois."""
    owner = users[next(s['owner'] for s in organization_specs if s['key'] == SOCIAL_ORGANIZATION)]
    posts = list(social_services.posts_of(owner, organizations[SOCIAL_ORGANIZATION]))
    if not posts or any(post.status != 'PENDING' for post in posts):
        return
    if len(posts) < 2:
        warnings.append("Moins de deux publications sociales en file : l'échec relançable n'a pas pu être montré.")
    social_services.publish_pending(provider=_FirstAttemptFails())


def support(users, warnings):
    user, staff = users[DEMO_USER], users['support']
    known = {ticket.subject for ticket in support_services.tickets_of(user)}
    for category, subject, body, answer in TICKETS:
        if subject in known:
            continue
        try:
            ticket, _ = support_services.create_ticket(user, subject=subject, category=category, body=body)
            if answer:
                support_services.staff_reply(staff, ticket.pk, answer)
                support_services.staff_set_status(staff, ticket.pk, 'RESOLVED')
        except APIException as exc:
            warnings.append(f"Demande de support « {subject} » non créée : {exc.detail}")


def push_and_preferences(users):
    user = users[DEMO_USER]
    notification_services.register_push_subscription(
        user, PUSH_ENDPOINT, 'cle-p256dh-fictive', 'cle-auth-fictive', 'Navigateur de démonstration')
    notification_services.set_channel_preferences(user, [
        {'notification_type': notification_services.EXPIRATION, 'push_enabled': False},
        {'notification_type': notification_services.COMMENT, 'email_enabled': False},
    ], digest_enabled=True)


def kyb(users, organizations, organization_specs, days_ago, warnings):
    """Pièces KYB déposées par le propriétaire et validées par le compte « verif », à des dates variées : si la durée de
    validité est configurée dans le back-office, les expirations diffèrent (l'une proche)."""
    reviewer = users['verif']
    owners = {spec['key']: users[spec['owner']] for spec in organization_specs}
    spec_types = {spec['key']: spec['type'] for spec in organization_specs}
    for key in KYB_ORGANIZATIONS:
        owner, organization_id = owners[key], organizations[key]
        try:
            state = identity_services.get_organization_verification(owner, organization_id)
            for requirement in state['requirements']:  # durée de validité réglée par le service, avant les décisions
                identity_services.set_requirement_validity(
                    spec_types[key], requirement['document_type'], KYB_VALIDITY_MONTHS, actor=reviewer)
            missing = [r['document_type'] for r in state['requirements'] if r['status'] == 'MANQUANTE']
            for index, document_type in enumerate(missing):
                document = identity_services.submit_kyb_document(
                    owner, organization_id, document_type,
                    SimpleUploadedFile('piece-fictive.pdf', PDF, content_type='application/pdf'))
                with days_ago(KYB_AGES_DAYS[index % len(KYB_AGES_DAYS)]):
                    identity_services.decide_kyc_document(document.pk, reviewer, 'VALIDE')
        except Exception as exc:  # une pièce refusée ne doit pas arrêter la démonstration
            warnings.append(f"Pièces KYB de l'organisation « {key} » incomplètes : {getattr(exc, 'detail', exc)}")
