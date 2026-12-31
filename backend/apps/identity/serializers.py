from django.urls import reverse
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import update_last_login
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.settings import api_settings

from apps.catalog import services as catalog_services
from apps.common.image_uploads import delete_image_after_commit, validate_uploaded_image
from apps.common.serializers import PreloadingListSerializer

from . import legal
from .account_lock import account_deleted, lock_and_reload_account
from .models import (
    LEGAL_DOCUMENT_CGU, LEGAL_DOCUMENT_PRIVACY, KycDecision, KycDocument, OtpCode, StaffStepUp, User, normalize_email,
    phone_validator,
)
from .permissions import REVIEW_KYC_PERMISSION
from .services import validate_new_password
from .step_up import is_backoffice_staff


OTP_REJECTED = "Code invalide ou expiré."
TERMS_NOT_ACCEPTED = "Veuillez accepter la version en vigueur des conditions générales d'utilisation."
PRIVACY_NOT_ACCEPTED = "Veuillez accepter la version en vigueur de la politique de confidentialité."
# Champ d'inscription -> (document légal, message si la version en vigueur n'est pas acceptée). ECA-04.
LEGAL_ACCEPTANCE_FIELDS = {
    'accepted_terms_version': (LEGAL_DOCUMENT_CGU, TERMS_NOT_ACCEPTED),
    'accepted_privacy_version': (LEGAL_DOCUMENT_PRIVACY, PRIVACY_NOT_ACCEPTED),
}


def validate_accepted_versions(submitted):
    """Chaque champ de `LEGAL_ACCEPTANCE_FIELDS` doit valoir la version en vigueur de son document : renvoie
    `{document: version}`, sinon 400 avec un message par champ (inscription et réacceptation, ECA-04)."""
    current = legal.current_versions()
    errors = {
        field: message for field, (document, message) in LEGAL_ACCEPTANCE_FIELDS.items()
        if submitted.get(field) != current[document]
    }
    if errors:
        raise serializers.ValidationError(errors)
    return {document: submitted[field] for field, (document, _) in LEGAL_ACCEPTANCE_FIELDS.items()}


class LegalReacceptanceSerializer(serializers.Serializer):
    """Corps de `POST me/legal/`. Mêmes champs qu'à l'inscription : l'absence est refusée par
    `validate_accepted_versions`, avec le même message. `validated_data` vaut `{document: version}`."""

    accepted_terms_version = serializers.CharField(required=False, allow_blank=True, max_length=20)
    accepted_privacy_version = serializers.CharField(required=False, allow_blank=True, max_length=20)

    def validate(self, attrs):
        return validate_accepted_versions(attrs)


class CityCommuneNamesMixin:
    """Noms de ville et de commune lus par lot dans le catalogue (plus de jointure ORM)."""

    CATALOG_CONTEXT_KEY = 'identity_catalog'

    @classmethod
    def preload(cls, users, context):
        context[cls.CATALOG_CONTEXT_KEY] = {
            'cities': catalog_services.get_cities_by_ids(u.city_id for u in users if u.city_id),
            'communes': catalog_services.get_communes_by_ids(u.commune_id for u in users if u.commune_id),
        }

    def _catalog(self, obj):
        cache = self.context.get(self.CATALOG_CONTEXT_KEY)
        if cache is None:
            self.preload([obj], self.context)
            cache = self.context[self.CATALOG_CONTEXT_KEY]
        return cache

    def get_ville_name(self, obj):
        city = self._catalog(obj)['cities'].get(obj.city_id)
        return city.name if city else None

    def get_commune_name(self, obj):
        commune = self._catalog(obj)['communes'].get(obj.commune_id)
        return commune.name if commune else None


class UserListSerializer(PreloadingListSerializer):
    pass


class UserSerializer(CityCommuneNamesMixin, serializers.ModelSerializer):
    # Clés JSON `ville` / `commune` conservées (UUID du domaine catalog).
    ville = serializers.UUIDField(source='city_id', required=False, allow_null=True)
    commune = serializers.UUIDField(source='commune_id', required=False, allow_null=True)
    ville_name = serializers.SerializerMethodField()
    commune_name = serializers.SerializerMethodField()
    # E-mail déclaré à la main (pas d'UniqueValidator du modèle, sensible à la casse) : l'unicité
    # insensible à la casse est contrôlée dans validate_email sur la forme normalisée.
    email = serializers.EmailField(required=False, allow_null=True, allow_blank=True, max_length=254)
    # Fourni uniquement lors d'une inscription/modification par téléphone (CDC 3.1) ;
    # ce n'est pas un champ du modèle, il est retiré dans validate().
    otp_code = serializers.CharField(write_only=True, required=False, allow_blank=True)
    # Ancien mot de passe : exigé pour CHANGER le numéro de téléphone d'un compte existant (S-DONNÉES-1 : un jeton volé
    # ne suffit pas à rediriger les codes SMS).
    current_password = serializers.CharField(write_only=True, required=False, allow_blank=True, trim_whitespace=False)
    # Versions des CGU et de la politique de confidentialité acceptées (ECA-04) : exigées à la création seulement
    # (contrôle dans validate()), ignorées sur PATCH /me/. Ce ne sont pas des champs du modèle.
    accepted_terms_version = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=20)
    accepted_privacy_version = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=20)
    staff = serializers.SerializerMethodField()

    def get_staff(self, obj):
        """Droits du personnel pour le front (masquer des liens) ; l'autorisation reste côté serveur. Même règle que les
        vues : `has_perm` sur un compte actif (un superutilisateur passe, comme côté serveur)."""
        is_staff = bool(obj.is_staff and obj.is_active)

        def allowed(perm):
            return bool(obj.is_active and obj.has_perm(perm))
        return {'is_staff': is_staff, 'backoffice': {
            'features': allowed('platform_core.change_featureflag'),
            'finance': allowed('payments.view_finance_dashboard'),
            'finance_export': allowed('payments.export_finance'),
        }}

    class Meta:
        model = User
        fields = [
            'id',
            'staff',
            'email',
            'photo',
            'full_name',
            'ville',
            'ville_name',
            'commune',
            'commune_name',
            'phone',
            'phone_verified',
            'password',
            'otp_code',
            'current_password',
            'accepted_terms_version',
            'accepted_privacy_version',
            'date_joined'
        ]
        extra_kwargs = {
            'photo': {'validators': [validate_uploaded_image]},
            'password': {'write_only': True},  # Sécurité : ne jamais renvoyer le mot de passe
            'phone_verified': {'read_only': True},
            # Pas d'UniqueValidator sur le téléphone : il dirait qui est inscrit (oracle
            # d'existence). L'unicité est contrôlée dans validate(), APRÈS la preuve de
            # possession du numéro par OTP, avec une réponse neutre. Le format reste vérifié.
            'phone': {'validators': [phone_validator]},
        }
        list_serializer_class = UserListSerializer

    def validate_email(self, value):
        email = normalize_email(value)
        if email:
            others = User.objects.filter(email__iexact=email)
            if self.instance is not None:
                others = others.exclude(pk=self.instance.pk)
            if others.exists():
                raise serializers.ValidationError("Un utilisateur avec cette adresse e-mail existe déjà.")
        return email

    def validate_password(self, value):
        if self.instance is not None:
            return value  # refusé dans validate() : le mot de passe ne se change pas ici
        data = getattr(self, 'initial_data', {})
        candidate = User(
            email=data.get('email') or None, phone=data.get('phone') or None,
            full_name=data.get('full_name') or '',
        )
        validate_new_password(value, candidate)
        return value

    def validate_ville(self, value):
        if value is not None and not catalog_services.city_exists(value):
            raise serializers.ValidationError("Ville introuvable.")
        return value

    def validate_commune(self, value):
        if value is not None and not catalog_services.commune_exists(value):
            raise serializers.ValidationError("Commune introuvable.")
        return value

    def validate(self, attrs):
        """Si un téléphone est fourni (à la création ou pour le changer), il doit
        être accompagné d'un code OTP valide (purpose=REGISTER) — CDC 3.1."""
        if self.instance is not None and 'password' in attrs:
            # Le mot de passe ne se change que par /change-password/ (ancien mot de passe
            # exigé) ou par la réinitialisation OTP, jamais par la mise à jour du profil.
            raise serializers.ValidationError(
                {'password': "Utilisez « Changer le mot de passe » pour modifier votre mot de passe."}
            )

        # Vides normalisés en NULL (l'unicité ne porte que sur les valeurs renseignées).
        for field in ('email', 'phone'):
            if field in attrs and not attrs[field]:
                attrs[field] = None
        if self.instance is None and not attrs.get('email') and not attrs.get('phone'):
            raise serializers.ValidationError("Un e-mail ou un numéro de téléphone est obligatoire.")

        self._validate_city_and_commune(attrs)
        # Avant la vérification de l'OTP : un refus pour textes non acceptés ne consomme pas le code.
        self._accepted_legal_versions = self._validate_legal_acceptance(attrs)

        phone = attrs.get('phone')
        otp_code = attrs.pop('otp_code', None)
        current_password = attrs.pop('current_password', None)

        self._phone_just_verified = False
        # Un numéro inchangé (PATCH /me/ qui renvoie le même numéro) ne redemande pas d'OTP.
        phone_unchanged = self.instance is not None and phone == self.instance.phone
        if phone and not phone_unchanged:
            if self.instance is not None:
                self._check_phone_change_allowed(current_password)
            if not otp_code:
                raise serializers.ValidationError(
                    {'otp_code': "Un code de vérification est requis pour ce numéro de téléphone."}
                )
            otp = (
                OtpCode.objects.filter(phone=phone, purpose=OtpCode.PURPOSE_REGISTER, is_used=False)
                .order_by('-created_at')
                .first()
            )
            if not otp or not otp.verify(otp_code):
                raise serializers.ValidationError({'otp_code': OTP_REJECTED})
            # Numéro déjà pris : même réponse que pour un code faux (aucune confirmation
            # d'existence). Un OTP REGISTER n'est émis que pour un numéro libre ; ce cas
            # ne survient donc qu'en course ou par un code obtenu avant l'inscription d'un autre.
            others = User.objects.filter(phone=phone)
            if self.instance is not None:
                others = others.exclude(pk=self.instance.pk)
            if others.exists():
                raise serializers.ValidationError({'otp_code': OTP_REJECTED})
            self._phone_just_verified = True

        return attrs

    def _validate_legal_acceptance(self, attrs):
        """Retire les champs d'acceptation des textes légaux. À la création, chacun doit valoir la version en
        vigueur du document (ECA-04) ; renvoie alors `{document: version}`. En mise à jour, ils sont sans effet."""
        submitted = {field: attrs.pop(field, None) for field in LEGAL_ACCEPTANCE_FIELDS}
        if self.instance is not None:
            return {}
        return validate_accepted_versions(submitted)

    def _check_phone_change_allowed(self, current_password):
        """Changement de numéro d'un compte existant : interdit au personnel (le numéro reçoit son OTP de seconde
        authentification) et subordonné à l'ancien mot de passe."""
        user = self.instance
        if user.is_staff or user.is_superuser or user.groups.exists() or is_backoffice_staff(user):
            raise serializers.ValidationError(
                {'phone': "Le numéro d'un compte du back-office ne peut pas être modifié ici : contactez un administrateur."}
            )
        if not isinstance(current_password, str) or not current_password or not user.check_password(current_password):
            raise serializers.ValidationError(
                {'current_password': "Saisissez votre mot de passe actuel pour changer de numéro."}
            )

    def _validate_city_and_commune(self, attrs):
        """La commune doit appartenir à la ville (vérifié via catalog.services) et une
        commune exige une ville. En mise à jour partielle, les valeurs actuelles complètent."""
        if 'city_id' not in attrs and 'commune_id' not in attrs:
            return
        current_city = self.instance.city_id if self.instance else None
        current_commune = self.instance.commune_id if self.instance else None
        city_id = attrs['city_id'] if 'city_id' in attrs else current_city
        commune_id = attrs['commune_id'] if 'commune_id' in attrs else current_commune
        if commune_id and not city_id:
            raise serializers.ValidationError({'ville': "Indiquez la ville de la commune."})
        if commune_id and not catalog_services.commune_belongs_to_city(commune_id, city_id):
            raise serializers.ValidationError({'commune': "Cette commune n'appartient pas à la ville choisie."})

    def create(self, validated_data):
        """Crée le compte. Un compte est unique (ADR 0006, règle 1) : il n'y a plus de type de compte ni de profil
        entreprise à l'inscription. Les anciens champs de type de compte et de profil, s'ils sont encore envoyés
        par un ancien client, sont ignorés (champs inconnus de DRF) : aucun effet, aucune organisation créée. Une
        organisation se crée ensuite par `POST organizations/`."""
        # Utilise create_user du UserManager pour hacher le mot de passe
        try:
            with transaction.atomic():
                user = User.objects.create_user(**validated_data)
                # Même transaction que le compte : pas de compte sans trace d'acceptation (ECA-04).
                legal.record_acceptances(user, self._accepted_legal_versions)
        except IntegrityError:
            # Course sur un téléphone déjà pris : réponse neutre. (Un e-mail déjà pris est
            # signalé par l'UniqueValidator, dette tracée dans l'ADR 0002.)
            raise serializers.ValidationError({'otp_code': OTP_REJECTED})

        if self._phone_just_verified:
            user.phone_verified = True
            user.save(update_fields=['phone_verified'])

        return user


    def update(self, instance, validated_data):
        """N'écrit que les champs reçus : `instance` date du début de la requête, un `save()` complet remettrait le nom
        d'une photo remplacée (donc effacée) entre-temps, ou recréerait un compte supprimé."""
        fields = [*validated_data, 'updated_at']
        phone_changed = 'phone' in validated_data and self._phone_just_verified
        with transaction.atomic():
            current = lock_and_reload_account(instance.pk)
            if current is None:
                raise account_deleted()
            if 'photo' in validated_data:
                delete_image_after_commit(current.photo, f"le compte {instance.pk}")
            for attr, value in validated_data.items():
                setattr(instance, attr, value)
            if self._phone_just_verified:
                instance.phone_verified = True
                fields.append('phone_verified')
            instance.save(update_fields=fields)
            if phone_changed:
                StaffStepUp.objects.filter(user=instance).delete()
            instance.refresh_from_db()  # la réponse montre le compte actuel, jamais l'adresse d'une photo déjà effacée
        return instance


class IdentifierTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Connexion par e-mail OU par téléphone (CDC 3.1), au choix. Remplace la
    validation par défaut de SimpleJWT (qui n'accepte que USERNAME_FIELD) sans
    passer par authenticate()/ModelBackend, qui suppose un email toujours présent."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields[self.username_field].required = False
        self.fields['phone'] = serializers.CharField(required=False)

    @staticmethod
    def _refused():
        return AuthenticationFailed(
            "Aucun compte actif trouvé avec les identifiants fournis.", 'no_active_account')

    def validate(self, attrs):
        email = attrs.get(self.username_field)
        phone = attrs.get('phone')
        password = attrs.get('password')

        if not password or (not email and not phone):
            raise serializers.ValidationError("email (ou phone) et password sont requis.")

        if email:
            email = normalize_email(email)
            user = User.objects.filter(email=email).first() or (
                User.objects.filter(email__iexact=email).order_by('date_joined').first() if email else None
            )
        else:
            user = User.objects.filter(phone=phone).first()
        # Un hachage est calculé dans tous les cas, compte absent ou désactivé compris : le temps de réponse ne dit pas si
        # le compte existe (SEC-DJ52-S).
        if user is None:
            make_password(password)
            valid = False
        else:
            valid = user.check_password(password) and user.is_active
        if not valid:
            raise self._refused()

        with transaction.atomic():
            # Compte verrouillé puis relu : un changement de mot de passe ou une désactivation validés pendant le contrôle
            # ont déjà fermé les sessions, aucune ne s'ouvre après eux avec l'ancien mot de passe. Le mot de passe n'est
            # recontrôlé que si son hachage a changé (changement, ou simple rehachage par une connexion simultanée).
            account = lock_and_reload_account(user.pk)
            if account is None or not account.is_active or (
                    account.password != user.password and not account.check_password(password)):
                raise self._refused()
            if api_settings.UPDATE_LAST_LOGIN:
                update_last_login(None, account)  # signal d'activité des organisations (ADR 0011 §6.5)
            refresh = self.get_token(account)
        return {
            'refresh': str(refresh),
            'access': str(refresh.access_token),
        }


class KycDocumentSerializer(serializers.ModelSerializer):
    # Lecture seule (file de vérification, décision) : aucun chemin de stockage n'est jamais renvoyé.
    download_url = serializers.SerializerMethodField()
    organization = serializers.SerializerMethodField()

    class Meta:
        model = KycDocument
        fields = [
            'id', 'document_type', 'download_url', 'status', 'rejection_reason',
            'created_at', 'reviewed_at', 'organization',
        ]
        read_only_fields = ['id', 'status', 'rejection_reason', 'created_at', 'reviewed_at']

    def get_organization(self, obj):
        """Organisation concernée (file de vérification) : identifiant, nom, type. Aucune coordonnée de membre."""
        organization = obj.organization
        return {'id': str(organization.pk), 'name': organization.name, 'org_type': organization.org_type}

    def get_download_url(self, obj):
        """URL de l'endpoint authentifié, pour les seuls examinateurs habilités."""
        request = self.context.get('request')
        if request and request.user.is_authenticated and request.user.has_perm(REVIEW_KYC_PERMISSION):
            return reverse('kyc_download', args=[obj.pk])
        return None


class OrganizationKycDocumentSerializer(serializers.ModelSerializer):
    """Pièce d'une organisation vue par ses membres (ADR 0006, 9.4) : jamais d'URL ni de contenu de fichier."""

    document_type_label = serializers.CharField(source='get_document_type_display', read_only=True)
    uploaded_at = serializers.DateTimeField(source='created_at', read_only=True)

    class Meta:
        model = KycDocument
        fields = [
            'id', 'document_type', 'document_type_label', 'status', 'rejection_reason', 'uploaded_at', 'reviewed_at',
            'expires_at',
        ]
        read_only_fields = fields


class KycDecisionSerializer(serializers.ModelSerializer):
    """Décision de l'équipe de vérification sur une pièce (historique visible du demandeur). Jamais le nom du décideur."""

    document_type_label = serializers.SerializerMethodField()
    decided_at = serializers.DateTimeField(source='created_at', read_only=True)

    class Meta:
        model = KycDecision
        fields = ['id', 'document_type', 'document_type_label', 'decision', 'reason', 'decided_at', 'expires_at']
        read_only_fields = fields

    def get_document_type_label(self, obj):
        return dict(KycDocument.DOC_TYPE_CHOICES).get(obj.document_type, obj.document_type)
