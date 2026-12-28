"""Données de démonstration : `python manage.py seed_demo` (développement seulement).

Placée dans `common` (code partagé) : elle orchestre tous les domaines, ce que `platform_core` n'a pas le droit de
faire. Elle passe par les `services.py` (aucun import de modèle métier) ; l'existant se retrouve par les relations
inverses du compte (`offers_created`, `memberships`). Le contenu est dans `apps/common/demo_data.py`.

- Idempotente : relancer ne duplique rien.
- Les règles métier s'appliquent : le droit d'avis exige un contact remis et ses délais ; une promotion n'est active
  qu'après le webhook signé du faux fournisseur (aucun statut forcé).
- Pour que ces délais soient respectés sans attendre, les créations « anciennes » (comptes, contacts, avis) sont
  faites avec une horloge reculée (`_days_ago`).
"""
import io
import random
import secrets
import unicodedata
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test import override_settings
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont
from rest_framework.exceptions import APIException

from apps.catalog import services as catalog_services
from apps.common import demo_data as data
from apps.common.contexts import CONTEXT_ORGANIZATION, CONTEXT_PROVIDER, CONTEXT_USER
from apps.events import services as events_services
from apps.follows import services as follows_services
from apps.identity import legal as identity_legal
from apps.identity import services as identity_services
from apps.marketplace import services as marketplace_services
from apps.messaging import services as messaging_services
from apps.payments import conf as payments_conf
from apps.payments import promotions_services
from apps.payments import services as payment_services
from apps.platform_core import quotas
from apps.platform_core import services as outbox_services
from apps.reviews import services as reviews_services
from apps.visibility import services as visibility_services

ACCOUNT_AGE_DAYS = 45
ORGANIZATION_AGE_DAYS = 40
CONTACT_AGE_DAYS = 6
DEFAULT_HISTORY_DAYS = 21
PROMOTION_PACKAGE = 'BOOST_30_DEMO'
PROMOTION_AGE_DAYS = 10  # promotions démarrées dans le passé : leurs graphiques ont un historique
PROMOTION_MSISDN = '+243000000001'  # numéro de test du faux fournisseur : les 4 derniers chiffres 0001 = succès


@contextmanager
def _days_ago(days):
    """Recule `timezone.now()` le temps d'une création : l'historique de démonstration respecte les délais métier."""
    real_now = timezone.now
    offset = timedelta(days=days)
    with mock.patch('django.utils.timezone.now', lambda: real_now() - offset):
        yield


def _drain_outbox():
    """Diffuse les événements en attente (la diffusion peut en publier d'autres)."""
    for _ in range(50):
        if not outbox_services.dispatch_due(limit=500)['done']:
            return


_FONT_CANDIDATES = ('arial.ttf', 'segoeui.ttf', 'DejaVuSans.ttf', 'LiberationSans-Regular.ttf', 'FreeSans.ttf')


def _font(size):
    """Police TrueType système (accents) ; repli sur la police intégrée, signalé par `accents=False`."""
    for candidate in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, size), True
        except OSError:
            continue
    return ImageFont.load_default(size=size), False


def _strip_accents(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text) if unicodedata.category(c) != 'Mn')


def _picture(label, color, name, size=(960, 720)):
    """Image générée localement (aucun téléchargement) : fond uni, formes et libellé."""
    rng = random.Random(label)
    image = Image.new('RGB', size, color)
    draw = ImageDraw.Draw(image, 'RGBA')
    width, height = size
    for _ in range(7):
        x, y = rng.randint(-100, width), rng.randint(-100, height)
        radius = rng.randint(60, 260)
        draw.ellipse((x, y, x + radius, y + radius), fill=(255, 255, 255, rng.randint(18, 55)))
    font, accents = _font(max(width // 22, 28))
    footer_font, _ = _font(24)
    footer = "Image de démonstration"
    if not accents:  # police sans glyphes accentués : texte normalisé plutôt que des carrés
        label, footer = _strip_accents(label), _strip_accents(footer)
    lines, line = [], ''
    for word in label.split():
        candidate = f'{line} {word}'.strip()
        if draw.textlength(candidate, font=font) > width * 0.85 and line:
            lines.append(line)
            line = word
        else:
            line = candidate
    lines.append(line)
    top = height // 2 - len(lines) * font.size // 2
    for index, text in enumerate(lines):
        draw.text((width // 2, top + index * font.size * 1.3), text, font=font, fill='white', anchor='mm')
    draw.text((width // 2, height - 40), footer, font=footer_font,
              fill=(255, 255, 255, 190), anchor='mm')
    buffer = io.BytesIO()
    image.save(buffer, format='JPEG', quality=85)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/jpeg')


class Command(BaseCommand):
    help = "Crée des données FICTIVES de démonstration (développement seulement, idempotente)."

    def add_arguments(self, parser):
        parser.add_argument('--password', help="Mot de passe commun des comptes de démonstration. Absent : généré et "
                                               "affiché une fois si des comptes sont créés.")
        parser.add_argument('--days', type=int, default=DEFAULT_HISTORY_DAYS,
                            help="Jours d'historique de vues pour les graphiques (1 à 30).")

    def handle(self, *args, **options):
        if not settings.DEBUG or payments_conf.environment() == 'production':
            raise CommandError("seed_demo est réservée au développement (DEBUG=True et DJANGO_ENV différent de "
                               "production).")
        if not 1 <= options['days'] <= 30:
            raise CommandError("--days doit être compris entre 1 et 30.")
        self.days = options['days']
        self.warnings = []

        call_command('seed_catalog', verbosity=0)
        call_command('seed_event_categories', verbosity=0)
        call_command('setup_roles', verbosity=0)
        self._load_catalog()
        users, password = self._accounts(options['password'])
        from apps.common import demo_modules  # DEMO-4 : modules récents
        demo_modules.staff_groups(users)
        organizations = self._organizations(users, password)
        sellers = self._sellers(users, organizations)
        offers = self._offers(sellers)
        _drain_outbox()
        demo_modules.connect_social(users, organizations, data.ORGANIZATIONS)  # avant les contenus qu'elle relaie
        self._follows_and_posts(users, organizations, sellers)
        self._favorites(users, offers)
        self._contacts_and_reviews(users, sellers, offers)
        # Une seule transaction pour des centaines de petites écritures (sinon plusieurs minutes sous SQLite).
        with transaction.atomic():
            self._statistics(offers)
            _drain_outbox()
        # La commande livre elle-même les webhooks : l'envoi différé (`PAYMENTS_FAKE_AUTO_DELIVER`) écrirait en
        # parallèle depuis un autre fil et verrouillerait la base SQLite.
        with override_settings(PAYMENTS_FAKE_AUTO_DELIVER=False):
            self._promotions(users, organizations, offers)
            self._events(users, sellers)
            from apps.common import demo_recruitment  # DEMO-E : emplois et appels d'offres
            demo_recruitment.seed(users, organizations, {s['key']: users[s['owner']] for s in data.ORGANIZATIONS}, self.warnings.append)
            from apps.common import demo_giving  # DEMO-H : campagnes ONG, dons et abonnements
            self.giving = demo_giving.seed(users, organizations, sellers, _picture, _drain_outbox, self.warnings.append)
        self._help_center()
        _drain_outbox()
        demo_modules.publish_social(users, organizations, data.ORGANIZATIONS, self.warnings)
        demo_modules.geo(users, sellers, offers, data.OFFERS, data.ORGANIZATIONS, organizations, self.warnings)
        demo_modules.support(users, self.warnings)
        demo_modules.push_and_preferences(users)
        demo_modules.kyb(users, organizations, data.ORGANIZATIONS, _days_ago, self.warnings)
        demo_modules.feature_switches()
        _drain_outbox()
        marketplace_services.refresh_all_scores()
        self._report(users, organizations, offers, password)

    def _help_center(self):
        """L1-21 : quelques articles d'aide (modifiables en back-office). Idempotent."""
        from apps.support.models import HelpArticle, HelpCategory

        content = {
            ('demarrer', "Démarrer", 1): [
                ('creer-un-compte', "Comment créer un compte ?", "Un seul compte, plusieurs contextes.",
                 "Inscrivez-vous avec votre téléphone ou votre e-mail, puis confirmez le code reçu. Vous pourrez ensuite "
                 "ajouter un profil prestataire ou créer une organisation depuis les paramètres.", True),
                ('mot-de-passe-oublie', "J'ai oublié mon mot de passe", "Réinitialisez-le avec un code.",
                 "Utilisez « Mot de passe oublié » sur la page de connexion. Le support ne vous demandera jamais votre mot de passe.", True),
            ],
            ('verification', "Vérification et badges", 2): [
                ('verification-badge', "Que signifie un badge de vérification ?", "Un badge dit ce qui a été vérifié.",
                 "Chaque badge indique précisément l'élément contrôlé. La vérification ne s'achète pas et n'est pas une garantie de qualité.", True),
            ],
            ('promotion', "Promotion et paiements", 3): [
                ('contenu-sponsorise', "Pourquoi « Sponsorisé » ?", "Les contenus promus sont toujours signalés.",
                 "Une promotion est payante, libellée « Sponsorisé » et séparée du classement organique.", False),
            ],
        }
        for (slug, name, position), articles in content.items():
            category, _ = HelpCategory.objects.get_or_create(slug=slug, defaults={'name': name, 'position': position})
            for index, (a_slug, title, summary, body, faq) in enumerate(articles):
                HelpArticle.objects.get_or_create(slug=a_slug, defaults={
                    'category': category, 'title': title, 'summary': summary, 'body': body, 'is_faq': faq,
                    'is_published': True, 'position': index})

    # --- Référentiels -------------------------------------------------------------------------------

    def _load_catalog(self):
        self.city_id = catalog_services.get_city_id_by_slug('kinshasa')
        if self.city_id is None:
            raise CommandError("Ville « kinshasa » absente du catalogue.")
        communes = catalog_services.get_communes_by_ids(catalog_services.get_commune_ids_for_city(self.city_id))
        self.communes = {commune.name: commune.id for commune in communes.values()}

    def _category(self, slug):
        category_id = catalog_services.get_category_id_by_slug(slug)
        if category_id is None:
            raise CommandError(f"Catégorie « {slug} » absente du catalogue.")
        return category_id

    def _commune(self, name):
        if name not in self.communes:
            raise CommandError(f"Commune « {name} » absente du catalogue.")
        return self.communes[name]

    # --- Comptes ------------------------------------------------------------------------------------

    def _accounts(self, password):
        User = get_user_model()
        emails = {key: f'demo.{key}@{data.EMAIL_DOMAIN}' for key in data.ACCOUNTS}
        existing = {u.email: u for u in User.objects.filter(email__in=emails.values())}
        generated = False
        if password is not None:
            try:
                identity_services.validate_new_password(password)
            except APIException as exc:
                raise CommandError("Mot de passe refusé : " + ' '.join(str(m) for m in exc.detail))
        elif len(existing) < len(emails):
            password, generated = 'Demo-' + secrets.token_urlsafe(12), True

        users = {}
        for key, (full_name, phone, commune) in data.ACCOUNTS.items():
            user = existing.get(emails[key])
            if user is None:
                if User.objects.filter(phone=phone).exists():
                    raise CommandError(f"Le numéro fictif {phone} est déjà pris par un autre compte de cette base.")
                with _days_ago(ACCOUNT_AGE_DAYS):
                    user = User.objects.create_user(
                        email=emails[key], phone=phone, password=password, full_name=full_name, phone_verified=True,
                        city_id=self.city_id, commune_id=self._commune(commune),
                    )
            elif password is not None:
                user.set_password(password)
                user.save(update_fields=['password'])
            # Acceptation des textes légaux en vigueur, comme à l'inscription (ECA-04) ; sans doublon si relancée.
            identity_legal.ensure_acceptances(user, identity_legal.current_versions(), source='seed')
            users[key] = user
        self.password_generated = generated
        return users, password

    # --- Organisations, équipes, prestataire ---------------------------------------------------------

    def _organizations(self, users, password):
        result = {}
        for spec in data.ORGANIZATIONS:
            owner = users[spec['owner']]
            organization_id = owner.memberships.filter(
                organization__name=spec['name'],
            ).values_list('organization_id', flat=True).first()
            if organization_id is None:
                with _days_ago(ORGANIZATION_AGE_DAYS):
                    organization_id = identity_services.create_organization(
                        owner, spec['name'], spec['type'], description=spec['description'],
                        category_ids=[self._category(slug) for slug in spec['categories']],
                        city_id=self.city_id, commune_id=self._commune(spec['commune']),
                        logo=_picture(spec['name'], spec['color'], f"logo-{spec['key']}.jpg", size=(512, 512)),
                    ).pk
            result[spec['key']] = organization_id
            for account, role in spec['team']:
                self._join(owner, organization_id, users[account], role, password)
        return result

    def _join(self, owner, organization_id, user, role, password):
        """Entrée dans l'équipe par le vrai parcours : invitation, acceptation, confirmation (rôle Administrateur)."""
        if user.memberships.filter(organization_id=organization_id).exists():
            return
        if identity_services.requires_confirmation(role) and password is None:
            self.warnings.append(f"{user.email} non ajouté comme {role} : relancez avec --password.")
            return
        try:
            _, token = identity_services.create_invitation(owner, organization_id, role)
            acceptance = identity_services.accept_invitation(user, token)
            if acceptance.status == identity_services.ACCEPTANCE_AWAITING_CONFIRMATION:
                identity_services.confirm_invitation(
                    owner, organization_id, acceptance.invitation.pk, confirm=True, password=password,
                    code=acceptance.confirmation_code,
                )
        except APIException as exc:
            self.warnings.append(f"{user.email} non ajouté comme {role} : {exc.detail}")

    def _sellers(self, users, organizations):
        """{clé: (type de contexte, identifiant, compte qui agit)}."""
        sellers = {
            spec['key']: (CONTEXT_ORGANIZATION, organizations[spec['key']], users[spec['owner']])
            for spec in data.ORGANIZATIONS
        }
        provider_user = users[data.PROVIDER['account']]
        profile, _ = identity_services.activate_provider(
            provider_user, data.PROVIDER['name'], data.PROVIDER['bio'],
            [self._category(slug) for slug in data.PROVIDER['categories']],
        )
        sellers['provider'] = (CONTEXT_PROVIDER, profile.pk, provider_user)
        for key, user in users.items():
            sellers.setdefault(key, (CONTEXT_USER, user.pk, user))
        return sellers

    # --- Offres ---------------------------------------------------------------------------------------

    def _offers(self, sellers):
        """{titre: (offre, vendeur, ancienneté en jours)}."""
        colors = {spec['key']: spec['color'] for spec in data.ORGANIZATIONS}
        offers = {}
        for index, (seller, title, category, commune, kind, price, currency, condition) in enumerate(data.OFFERS):
            context_type, context_id, actor = sellers[seller]
            age = 4 + (index * 7) % 27
            if title == data.FLAGSHIP_OFFER:
                age = 28
            offer = actor.offers_created.filter(
                title=title, seller_context_type=context_type, seller_context_id=context_id,
            ).first()
            if offer is None:
                color = colors.get(seller, (30 + (index * 47) % 120, 60 + (index * 29) % 100, 90 + (index * 13) % 100))
                with _days_ago(age):
                    try:
                        offer = marketplace_services.create_offer(
                            actor=actor, context_type=context_type, context_id=context_id, data={
                                'title': title,
                                'description': f"{title}. Annonce fictive publiée pour la démonstration de Connecte+, "
                                               f"à {commune} (Kinshasa). Contactez le vendeur pour les détails.",
                                'category_id': self._category(category), 'commune_id': self._commune(commune),
                                'offer_type': kind, 'price': Decimal(price or '0'), 'currency': currency,
                                'is_quote_only': price is None, 'condition': condition,
                                'is_price_negotiable': index % 3 == 0, 'is_exchangeable': False,
                                'main_image': _picture(title, color, f'demo-offer-{index}.jpg'),
                            },
                        )
                    except quotas.EntitlementDenied as exc:
                        # Le quota s'applique aussi à la démonstration (ECA-03) : aucun vendeur de `demo_data` ne
                        # dépasse la formule gratuite. Un refus vient d'une base retouchée à la main (offres ajoutées,
                        # limite abaissée) : on s'arrête net plutôt que de contourner la règle.
                        raise CommandError(
                            f"Offre de démonstration « {title} » refusée : limite d'offres actives atteinte pour ce "
                            f"vendeur ({exc.extra['entitlement']['used']} sur {exc.extra['entitlement']['limit']}). "
                            "Archivez des offres de ce vendeur, ou coupez l'application des quotas au back-office "
                            "(réglages des quotas), puis relancez."
                        ) from exc
                    if title == data.FLAGSHIP_OFFER:
                        marketplace_services.add_offer_images(offer, actor=actor, files=[
                            _picture(f"{title} vue {n}", color, f'demo-offer-{index}-{n}.jpg') for n in (2, 3)
                        ])
            offers[title] = (offer, seller, age)
        return offers

    # --- Suivi, publications, favoris -----------------------------------------------------------------

    def _follows_and_posts(self, users, organizations, sellers):
        # Abonnements d'abord : les abonnés reçoivent la notification des publications.
        for index, (account, target) in enumerate(data.FOLLOWS):
            context_type, context_id, _ = sellers[target]
            try:
                with _days_ago((index * 5) % 23):  # courbe des abonnés
                    follows_services.follow(users[account], context_type, context_id)
            except APIException as exc:
                self.warnings.append(f"Abonnement {account} -> {target} impossible : {exc.detail}")
        for spec in data.ORGANIZATIONS:
            organization_id = organizations[spec['key']]
            known = set(
                follows_services.public_posts(CONTEXT_ORGANIZATION, organization_id).values_list('body', flat=True)
            )
            total = len(spec['posts'])
            for index, body in enumerate(spec['posts']):
                if body in known:
                    continue
                image = _picture(spec['name'], spec['color'], f"post-{spec['key']}.jpg") if index == 0 else None
                with _days_ago((total - index) * 3 - 2):
                    follows_services.create_post(users[spec['owner']], organization_id, body=body, image=image)
        _drain_outbox()

    def _favorites(self, users, offers):
        titles = [data.FLAGSHIP_OFFER, "Ensemble en pagne cousu sur mesure", "Vélo de ville en bon état"]
        for account in ('chantal', 'david', 'esther'):
            for title in titles:
                offer = offers[title][0]
                if offer.seller_context_id != users[account].pk and offer.is_active and not offer.is_deleted:
                    with _days_ago((len(account) + len(title)) % 9):  # courbe des favoris
                        marketplace_services.add_favorite(users[account], offer)

    # --- Contacts et avis -----------------------------------------------------------------------------

    def _contacts_and_reviews(self, users, sellers, offers):
        wanted = [(author, title) for author, title, *_ in data.REVIEWS] + list(data.EXTRA_CONTACTS)
        new_contacts = []
        with _days_ago(CONTACT_AGE_DAYS):
            for account, title in wanted:
                offer = offers[title][0]
                if marketplace_services.get_review_contact(offer.pk, users[account].pk) is not None:
                    continue
                try:
                    marketplace_services.create_contact_event(
                        offer=offer, sender=users[account], message=data.CONTACT_MESSAGE,
                    )
                    new_contacts.append((account, title))
                except (marketplace_services.MarketplaceError, APIException) as exc:
                    self.warnings.append(f"Contact de {account} pour « {title} » impossible : {exc}")
            # Conversation, notification et preuve de remise sont créées à la diffusion.
            _drain_outbox()

        for account, title in new_contacts:
            if (account, title) not in data.EXTRA_CONTACTS:
                continue
            offer, seller, _ = offers[title]
            context_type, context_id, actor = sellers[seller]
            participants = [users[account].pk] if context_type == CONTEXT_ORGANIZATION else [users[account].pk, actor.pk]
            conversation = messaging_services.get_or_create_offer_conversation(
                offer_id=offer.pk, user_ids=participants, seller_context=(context_type, context_id),
            )
            messaging_services.send_message(conversation=conversation, sender=actor, content=data.CONTACT_REPLY)

        for index, (account, title, offer_rating, seller_rating, content, reply) in enumerate(data.REVIEWS):
            offer, seller, _ = offers[title]
            user = users[account]
            try:
                with _days_ago(index % 4):
                    eligibility = reviews_services.get_eligibility(user, offer.pk)
                    if not eligibility.can_review:
                        if eligibility.reason != 'already_reviewed':
                            self.warnings.append(f"Avis de {account} sur « {title} » refusé : {eligibility.reason}")
                        continue
                    review = reviews_services.create_review(
                        user, offer_id=offer.pk, offer_rating=offer_rating, seller_rating=seller_rating,
                        content=content,
                    )
                    if reply:
                        reviews_services.reply_to_review(review, sellers[seller][2], reply)
            except (reviews_services.ReviewError, APIException) as exc:
                self.warnings.append(f"Avis de {account} sur « {title} » impossible : {exc}")
        _drain_outbox()

    # --- Statistiques ---------------------------------------------------------------------------------

    def _statistics(self, offers):
        """Vues, partages et contacts journaliers (graphiques du tableau de bord). Une offre qui a déjà des vues
        n'est pas retouchée."""
        today = timezone.localdate()
        contacts = {}
        for title, (offer, _, age) in offers.items():
            if visibility_services.total_views(offer.pk):
                continue
            rng = random.Random(title)
            owner = {'seller_context_type': offer.seller_context_type, 'seller_context_id': offer.seller_context_id}
            flagship = title == data.FLAGSHIP_OFFER
            span = min(self.days, age + 1)
            for back in range(span - 1, -1, -1):
                day = today - timedelta(days=back)
                views = rng.randint(1, 4)
                if flagship:
                    # Tendance à la hausse, avec un pic aujourd'hui (badge « Tendance »).
                    views = 18 if back == 0 else 3 + (span - back) // 4 + rng.randint(0, 2)
                for number in range(views):
                    visibility_services.record_view(
                        offer_id=offer.pk, viewer_key=visibility_services.build_viewer_key(None, f'demo-{back}-{number}'),
                        day=day, **owner,
                    )
                if flagship and back % 3 == 0:
                    visibility_services.record_share(offer_id=offer.pk, actor_key=f'demo-{back}', day=day, **owner)
                # Les contacts d'aujourd'hui et d'hier restent calculés par la commande `refresh_daily_contacts`.
                if back > 1 and rng.random() < (0.6 if flagship else 0.15):
                    contacts.setdefault(day, []).append(
                        (offer.pk, offer.seller_context_type, offer.seller_context_id, rng.randint(1, 2)),
                    )
        for day, rows in contacts.items():
            visibility_services.set_daily_contacts(day, rows)

    # --- Promotions (vrai parcours de paiement) ---------------------------------------------------------

    def _promotions(self, users, organizations, offers):
        provider_ready = (
            payments_conf.provider_name() == 'fake' and payments_conf.fake_provider_allowed()
            and bool(payments_conf.fake_webhook_secret())
        )
        self.promotions = []
        if not provider_ready:
            self.warnings.append(
                "Promotions sautées : le faux fournisseur de paiement n'est pas activé. Ajoutez dans .env "
                "PAYMENTS_PROVIDER=fake, PAYMENTS_ALLOW_FAKE_PROVIDER=True, PAYMENTS_FAKE_WEBHOOK_SECRET=<secret "
                "au choix> (avec DJANGO_ENV=dev), puis relancez seed_demo."
            )
            return
        offer, seller, _ = offers[data.FLAGSHIP_OFFER]
        organization_id = organizations[data.PROMOTED_ORGANIZATION]
        targets = (
            ('OFFER', offer.pk, seller, 'demo-seed-offer', f"offre « {offer.title} »"),
            ('ORGANIZATION', organization_id, data.PROMOTED_ORGANIZATION, 'demo-seed-organization',
             "organisation « Boutique Exemple Mabele »"),
        )
        owners = {spec['key']: users[spec['owner']] for spec in data.ORGANIZATIONS}
        for target_type, target_id, organization_key, key, label in targets:
            owner = owners[organization_key]
            try:
                self._buy_promotion(owner, organizations[organization_key], target_type, target_id, key, label)
            except APIException as exc:
                self.warnings.append(f"Promotion de l'{label} impossible : {exc.detail}")

    def _buy_promotion(self, owner, organization_id, target_type, target_id, key, label):
        with _days_ago(PROMOTION_AGE_DAYS):
            ctx = identity_services.authorize_on(
                owner, CONTEXT_ORGANIZATION, organization_id, 'org.edit_profile',
            )
            promotion, _ = promotions_services.create_promotion(
                user=owner, ctx=ctx, target_type=target_type, target_id=target_id,
                package_code=PROMOTION_PACKAGE, currency='USD', city_id=None, category_id=None, method='MPESA',
                msisdn=PROMOTION_MSISDN, idempotency_key=key,
            )
            payment = payment_services.get_payment(promotion.payment_id) if promotion.payment_id else None
            if promotion.status == 'PENDING_PAYMENT' and payment is not None:
                # Le faux fournisseur envoie son webhook SIGNÉ à la vue du webhook, comme un vrai opérateur.
                call_command('fake_provider_deliver', payment=payment.public_reference, stdout=io.StringIO())
                _drain_outbox()
                promotion.refresh_from_db()
        self.promotions.append((label, promotion.status))
        if promotion.status != 'ACTIVE':
            self.warnings.append(f"Promotion de l'{label} au statut {promotion.status}.")
        elif promotion.starts_at is not None:
            self._sponsored_history(promotion, key)

    def _sponsored_history(self, promotion, key):
        """Affichages et clics FICTIFS depuis le démarrage (sans effet si la promotion en a déjà)."""
        rng = random.Random(key)
        today = timezone.localdate()
        day, rows = timezone.localtime(promotion.starts_at).date(), []
        while day <= today:
            impressions = 25 + len(rows) * 4 + rng.randint(0, 20)
            rows.append((day, impressions, max(1, impressions * rng.randint(3, 9) // 100)))
            day += timedelta(days=1)
        visibility_services.set_sponsored_history(promotion.pk, rows)

    # --- Événements et billets (DEMO-D) ----------------------------------------------------------------

    def _events(self, users, sellers):
        """Événements publiés puis billets obtenus par le vrai parcours. Retrouvés par titre : rien n'est dupliqué."""
        first_slot = timezone.localtime().replace(hour=15, minute=0, second=0, microsecond=0)
        events = {}
        for spec in data.EVENTS:
            context_type, context_id, actor = sellers[spec['organizer']]
            event = events_services.find_event(context_type, context_id, spec['title'])
            try:
                if event is None:
                    ctx = identity_services.authorize_on(actor, context_type, context_id, events_services.CAP_CREATE)
                    starts_at = first_slot + timedelta(days=spec['in_days'])
                    event = events_services.create_event(actor, ctx, {
                        'title': spec['title'],
                        'description': f"{spec['title']}. Événement fictif publié pour la démonstration de Connecte+.",
                        'city_id': self.city_id, 'commune_id': self._commune(spec['commune']),
                        'category_id': events_services.get_category_id_by_slug(spec['category']),
                        'venue_name': spec['venue'], 'starts_at': starts_at,
                        'ends_at': starts_at + timedelta(hours=spec['hours']),
                        'image': _picture(spec['title'], spec['color'], f"event-{spec['key']}.jpg"),
                    })
                    for name, price, currency, quota in spec['types']:
                        events_services.create_ticket_type(actor, event.pk, {
                            'name': name, 'price': Decimal(price), 'currency': currency, 'quota': quota,
                        })
                    event = events_services.publish(actor, event.pk)
                elif event.category_id is None:  # semé avant les catégories
                    self._categorize_event(actor, event, spec)
                events[spec['key']] = event
            except APIException as exc:
                self.warnings.append(f"Événement « {spec['title']} » non créé : {exc.detail}")
        self.events_count = len(events)
        self._ticket_orders(users, events)

    def _categorize_event(self, actor, event, spec):
        """Un refus (événement annulé ou terminé) n'écarte pas l'événement du reste de la démonstration."""
        try:
            events_services.update_event(
                actor, event.pk, {'category_id': events_services.get_category_id_by_slug(spec['category'])})
        except APIException as exc:
            self.warnings.append(f"Catégorie de l'événement « {spec['title']} » non renseignée : {exc.detail}")

    def _ticket_orders(self, users, events):
        provider_ready = (
            payments_conf.provider_name() == 'fake' and payments_conf.fake_provider_allowed()
            and bool(payments_conf.fake_webhook_secret())
        )
        if provider_ready:
            # Interrupteur « billets » : éteint par défaut, allumé pour la démonstration (journalisé).
            payment_services.set_purpose_enabled('ticket', True)
        skipped = 0
        for account, key, type_name, quantity in data.TICKET_ORDERS:
            event = events.get(key)
            ticket_type = events_services.find_ticket_type_by_name(event.pk, type_name) if event else None
            if ticket_type is None:
                continue
            if ticket_type.price > 0 and not provider_ready:
                skipped += 1
                continue
            try:
                result = events_services.create_order(
                    user=users[account], event_id=event.pk, ticket_type_id=ticket_type.pk, quantity=quantity,
                    idempotency_key=f'demo-seed-ticket-{account}-{key}',
                    method='MPESA' if ticket_type.price > 0 else None,
                    msisdn=PROMOTION_MSISDN if ticket_type.price > 0 else '',
                )
                order = result.order
                if order.status == 'PENDING_PAYMENT' and order.payment_id:
                    payment = payment_services.get_payment(order.payment_id)
                    call_command('fake_provider_deliver', payment=payment.public_reference, stdout=io.StringIO())
                    _drain_outbox()
            except APIException as exc:
                self.warnings.append(f"Billet de {account} pour « {event.title} » non obtenu : {exc.detail}")
        if skipped:
            self.warnings.append(f"{skipped} achat(s) de billets payants sauté(s) : faux fournisseur non activé.")

    # --- Compte rendu -----------------------------------------------------------------------------------

    def _report(self, users, organizations, offers, password):
        write = self.stdout.write
        write(self.style.SUCCESS(
            f"Démonstration prête : {len(users)} comptes, {len(organizations)} organisations, {len(offers)} offres."
        ))
        for label, status in self.promotions:
            write(f"Promotion {status} : {label}")
        write(f"Événements : {self.events_count} publiés, billets de démonstration pour alice, benoit, chantal et david.")
        write(f"Campagnes ONG : {self.giving['campaigns']} (dons par webhook signé) ; formules d'abonnement : {self.giving['plans']}.")
        write("Comptes (connexion par e-mail) :")
        for key, user in users.items():
            write(f"  {user.email} : {data.ROLE_LABELS[key]}")
        if self.password_generated:
            write(f"Mot de passe commun (affiché une seule fois, notez-le) : {password}")
        elif password is not None:
            write("Mot de passe commun : celui passé par --password.")
        else:
            write("Mots de passe inchangés (relancez avec --password pour en définir un nouveau).")
        for warning in self.warnings:
            write(self.style.WARNING(warning))
