"""Limitation de débit des points d'entrée sensibles (OTP, connexion, jetons).

Deux mécanismes, tous deux adossés au cache Django (taux réglables dans
REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'], plafonds d'échecs dans les vues) :

- les throttles DRF « tout compter » (`IpThrottle`, `PerValueThrottle`, ...) ;
- le compteur d'ÉCHECS (`FailureLimiter`) pour la connexion et la confirmation de
  reset : seuls les échecs comptent, un succès remet à zéro, et un tiers ne peut
  pas verrouiller durablement le compte d'une victime depuis d'autres adresses.

Le cache de production devra être partagé entre processus (LocMem est par
processus : voir l'ADR 0002).
"""
import math
import time

from django.core.cache import cache
from rest_framework.exceptions import Throttled
from rest_framework.throttling import SimpleRateThrottle

from .identifiers import normalize_phone


class IpThrottle(SimpleRateThrottle):
    """Limite par adresse IP, que la requête soit authentifiée ou non (contrairement à
    AnonRateThrottle, qui ignore les requêtes authentifiées : un compte jetable
    contournerait la limite). L'IP vient de `get_ident`, donc de NUM_PROXIES."""

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': self.get_ident(request)}


class PerValueThrottle(SimpleRateThrottle):
    """Limite par valeur d'un champ du corps de la requête (numéro, identifiant...).
    Sans valeur exploitable : pas de limite ici (la vue renverra sa propre erreur)."""

    field = None

    def get_value(self, request):
        value = request.data.get(self.field) if hasattr(request.data, 'get') else None
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
        return None

    def get_cache_key(self, request, view):
        value = self.get_value(request)
        if value is None:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': value}


class UserWriteThrottle(SimpleRateThrottle):
    """Limite par utilisateur connecté, sur les seules méthodes qui modifient."""

    def allow_request(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        return super().allow_request(request, view)

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return None
        return self.cache_format % {'scope': self.scope, 'ident': request.user.pk}


class OtpRequestIpThrottle(IpThrottle):
    """Demandes de code OTP : par adresse IP."""

    scope = 'otp'


class OtpRequestPhoneThrottle(PerValueThrottle):
    """Demandes de code OTP : 3/h par couple (numéro, IP). Toutes les demandes comptent, car
    chacune coûte un SMS. Par couple, pour qu'un tiers ne puisse pas épuiser le quota horaire
    de la victime depuis d'autres adresses."""

    scope = 'otp_phone'
    field = 'phone'

    def get_value(self, request):
        value = super().get_value(request)
        return normalize_phone(value) if value else None

    def get_cache_key(self, request, view):
        value = self.get_value(request)
        if value is None:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': f"{value}|{self.get_ident(request)}"}


class OtpRequestPhoneDailyThrottle(OtpRequestPhoneThrottle):
    """Demandes de code OTP : plafond journalier par numéro seul, toutes adresses confondues
    (borne le coût SMS total d'un numéro). Risque assumé : un tiers peut épuiser ce plafond
    pour une victime (voir ADR 0002)."""

    scope = 'otp_phone_day'

    def get_cache_key(self, request, view):
        value = self.get_value(request)
        if value is None:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': value}


class RegisterIpThrottle(IpThrottle):
    """Inscription : par adresse IP (freine l'énumération des e-mails, voir l'ADR 0002)."""

    scope = 'register'


class ProfileWriteThrottle(UserWriteThrottle):
    """Écritures du profil (`PATCH me/`) et réacceptation des textes légaux (`POST me/legal/`) : quota commun, par
    utilisateur. Le profil est aussi limité par IP (`ProfileWriteIpThrottle`), pas la réacceptation."""

    scope = 'profile_write'


class ProfileWriteIpThrottle(IpThrottle):
    """Écritures du profil : par IP, pour qu'un lot de comptes jetables ne contourne pas la limite."""

    scope = 'profile_write_ip'

    def allow_request(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return True
        return super().allow_request(request, view)


class OtpConfirmIpThrottle(IpThrottle):
    """Confirmation de réinitialisation du mot de passe : par adresse IP."""

    scope = 'otp_confirm'


class LoginIpThrottle(IpThrottle):
    """Connexion : par adresse IP (toutes requêtes). Les échecs par identifiant sont
    comptés à part par FailureLimiter."""

    scope = 'login'


class RefreshIpThrottle(IpThrottle):
    """Renouvellement de jeton : scope distinct, par adresse IP."""

    scope = 'refresh'


class LogoutIpThrottle(IpThrottle):
    """Déconnexion (publique) : scope distinct, par adresse IP."""

    scope = 'logout'


class ChangePasswordThrottle(UserWriteThrottle):
    """Changement de mot de passe : par utilisateur."""

    scope = 'change_password'


class KycWriteThrottle(UserWriteThrottle):
    """Dépôt et suppression de pièces KYC : par utilisateur."""

    scope = 'kyc_write'


class KycDownloadThrottle(SimpleRateThrottle):
    """Téléchargement de pièces KYC par un examinateur : toutes requêtes comptées, par utilisateur (frein à l'exfiltration
    de pièces d'identité, règle 10 ; chaque téléchargement reste journalisé). Taux : `kyc_download`."""

    scope = 'kyc_download'

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return None
        return self.cache_format % {'scope': self.scope, 'ident': request.user.pk}


class ContactSettingsThrottle(UserWriteThrottle):
    """Écritures des réglages de contact vendeur (numéro, code, canaux) : par utilisateur."""

    scope = 'contact_settings'


class ProviderWriteThrottle(UserWriteThrottle):
    """Activation, modification et archivage du profil prestataire : par utilisateur."""

    scope = 'provider_write'


class OrganizationCreateThrottle(UserWriteThrottle):
    """Création d'organisation : 5/jour par compte (anti-abus, ADR 0006, 9.2)."""

    scope = 'org_create'


# Taux de repli de `org_create_burst` (ADR 0010 §9.3, valeur provisoire QG-1) tant que
# REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'] ne le déclare pas : une entrée du réglage l'emporte toujours.
ORG_CREATE_BURST_FALLBACK_RATE = '2/hour'


class OrganizationCreateBurstThrottle(UserWriteThrottle):
    """Création d'organisation en rafale : 2/heure par compte, en plus de `org_create` (ADR 0010 D8, §9.3). Le 429
    porte `Retry-After` et un message générique, sans valeur de quota (Q22).

    Ne compte que les créations EFFECTIVES (correction de relecture B8) : `allow_request` vérifie le quota sans rien
    enregistrer ; la vue appelle `record` après une création réussie (ni un refus, ni une double soumission
    idempotente ne consomment le quota). `org_create` (5/jour), lui, compte toutes les tentatives : sonder le plafond
    reste coûteux. Limite : deux créations strictement simultanées peuvent passer la vérification ensemble (une de
    plus au pire)."""

    scope = 'org_create_burst'

    def get_rate(self):
        return self.THROTTLE_RATES.get(self.scope, ORG_CREATE_BURST_FALLBACK_RATE)

    def _live_history(self):
        self.now = self.timer()
        return [stamp for stamp in self.cache.get(self.key, []) if stamp > self.now - self.duration]

    def allow_request(self, request, view):
        if request.method in ('GET', 'HEAD', 'OPTIONS') or self.rate is None:
            return True
        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True
        self.history = self._live_history()
        if len(self.history) >= self.num_requests:
            return self.throttle_failure()
        return True

    def record(self, request, view):
        """Enregistre une création réussie (appelée par la vue après le service)."""
        if self.rate is None:
            return
        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return
        self.history = self._live_history()
        self.history.insert(0, self.now)
        self.cache.set(self.key, self.history, self.duration)


class OrganizationListThrottle(IpThrottle):
    """Liste publique des organisations (recherche, filtres) : par adresse IP, anonymes compris."""

    scope = 'org_list'


class OrganizationWriteThrottle(UserWriteThrottle):
    """Modification, archivage et sortie d'une organisation : 30/h par compte (ADR 0006, 9.2)."""

    scope = 'org_write'


class OrganizationSensitiveThrottle(UserWriteThrottle):
    """Opérations sensibles d'équipe (création d'une nomination d'administrateur principal, rétrogradation d'un
    administrateur principal, confirmation d'une invitation Administrateur) : 10/h par compte (ADR 0008 §8.3,
    ADR 0010 §9.3). Un PATCH de rôle n'est compté que s'il porte une ressaisie de mot de passe ou vise OWNER : un
    `role=OWNER`, pourtant refusé (`use_primary_admin_nomination`), consomme le quota par choix assumé, pour rendre
    coûteux le sondage de cette voie ; un changement de rôle ordinaire ne relève que de `org_write`."""

    scope = 'org_sensitive'

    def allow_request(self, request, view):
        if request.method == 'POST':
            return super().allow_request(request, view)  # nomination, confirmation d'invitation
        if request.method == 'PATCH':
            data = request.data if hasattr(request.data, 'get') else {}
            if 'password' in data or data.get('role') == 'OWNER':
                return super().allow_request(request, view)
        return True  # DELETE de membre et PATCH ordinaire : `org_write` seul


class InvitationCreateThrottle(UserWriteThrottle):
    """Création d'invitation : 20/h par compte, écritures seulement (ADR 0008, 8.3)."""

    scope = 'invitation_create'


class InvitationCreateOrgThrottle(SimpleRateThrottle):
    """Création d'invitation : 50/jour par organisation (identifiant du chemin), écritures seulement (ADR 0008, 8.3).
    Sans identifiant d'organisation dans le chemin, pas de limite ici.

    NON compté avant l'autorisation (audit S2 M1) : un compte quelconque connaissant l'UUID d'une organisation
    n'en épuiserait sinon le quota. `allow_request` laisse donc toujours passer ; la vue appelle `enforce` une fois
    l'autorisation réussie (crochet de `create_invitation`), ce qui compte alors la création."""

    scope = 'invitation_create_org'

    def allow_request(self, request, view):
        return True

    def enforce(self, request, view):
        """Compte la création pour l'organisation du chemin ; lève `Throttled` (429) si le quota est atteint."""
        if not super().allow_request(request, view):
            raise Throttled(wait=self.wait())

    def get_cache_key(self, request, view):
        organization_id = (getattr(view, 'kwargs', None) or {}).get('pk')
        if not organization_id:
            return None
        return self.cache_format % {'scope': self.scope, 'ident': str(organization_id).lower()}


# Taux de repli des scopes d'ADR 0010 §9.3 (valeurs provisoires, QG-1) tant que REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
# ne les déclare pas : une entrée du réglage l'emporte toujours.
NOMINATION_CREATE_ORG_FALLBACK_RATE = '5/day'
STAFF_REVIEW_FALLBACK_RATE = '300/hour'


class NominationCreateOrgThrottle(InvitationCreateOrgThrottle):
    """Création de nomination d'administrateur principal : 5/jour par organisation (ADR 0010 §9.3). Comme
    `invitation_create_org`, compté seulement APRÈS l'autorisation (`enforce`, appelé par le service) : un compte
    quelconque connaissant l'UUID d'une organisation n'en épuise pas le quota."""

    scope = 'nomination_create_org'

    def get_rate(self):
        return self.THROTTLE_RATES.get(self.scope, NOMINATION_CREATE_ORG_FALLBACK_RATE)


class StaffReviewThrottle(UserWriteThrottle):
    """Décisions du personnel (revue des nominations) : 300/heure par compte (ADR 0010 §9.3)."""

    scope = 'staff_review'

    def get_rate(self):
        return self.THROTTLE_RATES.get(self.scope, STAFF_REVIEW_FALLBACK_RATE)


class InvitationRedeemIpThrottle(IpThrottle):
    """Aperçu, acceptation et refus d'une invitation : 60/h par adresse IP (ADR 0008, 8.3)."""

    scope = 'invitation_redeem'


class InvitationRedeemUserThrottle(SimpleRateThrottle):
    """Aperçu, acceptation et refus d'une invitation : 30/h par compte, toutes requêtes comptées (ADR 0008, 8.3)."""

    scope = 'invitation_redeem_user'

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return None
        return self.cache_format % {'scope': self.scope, 'ident': request.user.pk}


class ContextsListThrottle(SimpleRateThrottle):
    """Lecture de la liste des contextes (appelée à chaque chargement du front) : par utilisateur."""

    scope = 'contexts'

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return None
        return self.cache_format % {'scope': self.scope, 'ident': request.user.pk}


class AccountBlockersThrottle(SimpleRateThrottle):
    """Lecture des blocages de suppression de compte (ADR 0008, 8.3) : 120/h par compte."""

    scope = 'account_blockers'

    def get_cache_key(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return None
        return self.cache_format % {'scope': self.scope, 'ident': request.user.pk}


class FailureLimiter:
    """Compteur d'ÉCHECS par clé (couple identifiant+IP), avec délai croissant.

    Au-delà de `threshold` échecs, les tentatives sont refusées (429) pendant un délai qui
    double à chaque palier de `threshold` échecs supplémentaires (base_delay, 2x, 4x...,
    plafonné à max_delay), mesuré depuis le dernier échec. Un succès efface le compteur ;
    les compteurs expirent seuls après `window` secondes.

    Seul le couple (identifiant, IP) est limité : un tiers qui martèle un compte depuis
    d'autres adresses ne bloque pas son titulaire. Contrepartie : un bourrage réparti sur de
    très nombreuses IP n'est freiné que par le throttle par IP (voir l'ADR 0002).

    Le compteur s'incrémente de façon atomique (cache.add puis cache.incr). Le cache de
    production doit être partagé entre processus.
    """

    def __init__(self, name, threshold=5, base_delay=15 * 60, max_delay=24 * 3600, window=24 * 3600):
        self.name = name
        self.threshold = threshold
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.window = window

    def _keys(self, key):
        base = f"fail:{self.name}:{key}"
        return base, f"{base}:last"

    def delay_for(self, count):
        steps = max(0, (count - self.threshold) // self.threshold)
        return min(self.base_delay * (2 ** steps), self.max_delay)

    def check(self, key):
        """Lève Throttled (429, Retry-After) si le délai en cours n'est pas écoulé."""
        count_key, last_key = self._keys(key)
        count = cache.get(count_key, 0)
        if count < self.threshold:
            return
        last = cache.get(last_key)
        if last is None:
            return
        remaining = last + self.delay_for(count) - time.time()
        if remaining > 0:
            raise Throttled(wait=max(1, math.ceil(remaining)))

    def acquire(self, key):
        """Variante ATOMIQUE de `check` + `failure` : la tentative est comptée AVANT d'être vérifiée (`cache.add` /
        `cache.incr`), si bien que des requêtes parallèles ne partagent pas le même compteur lu. Au-delà de
        `threshold` tentatives non effacées, lève `Throttled` (429, Retry-After) ; la tentative refusée est retirée
        du compteur. Un succès appelle `success(key)` qui efface tout ; un échec n'a rien à faire (déjà compté).
        Le cache de production doit être partagé entre processus (sinon le compteur est par processus)."""
        count_key, last_key = self._keys(key)
        if cache.add(count_key, 1, self.window):
            count = 1
        else:
            try:
                count = cache.incr(count_key)
            except ValueError:  # expiré entre add et incr
                cache.add(count_key, 1, self.window)
                count = 1
        before = count - 1
        now = time.time()
        if before >= self.threshold:
            last = cache.get(last_key)
            remaining = (last + self.delay_for(before) - now) if last is not None else 0
            if remaining > 0:
                try:
                    cache.decr(count_key)
                except ValueError:
                    pass
                raise Throttled(wait=max(1, math.ceil(remaining)))
        cache.set(last_key, now, self.window)

    def failure(self, key):
        count_key, last_key = self._keys(key)
        if not cache.add(count_key, 1, self.window):
            try:
                cache.incr(count_key)
            except ValueError:  # expiré entre add et incr
                cache.add(count_key, 1, self.window)
        cache.set(last_key, time.time(), self.window)

    def success(self, key):
        cache.delete_many(self._keys(key))
