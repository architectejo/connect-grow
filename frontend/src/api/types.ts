// Types alignés sur les serializers Django (apps/identity, marketplace, reviews, messaging,
// notifications, catalog). Tous les identifiants sont des UUID transportés en chaînes (ADR 0002).
// Les champs marqués optionnels ne sont pas toujours renvoyés par l'API : les composants
// doivent fonctionner sans eux.

/** Identifiant UUID (chaîne) de toute ressource de l'API. */
export type Uuid = string;

export type Currency = "USD" | "CDF";
export type PostType = "PRODUIT" | "SERVICE";
export type PostCondition = "NEUF" | "OCCASION" | "RECONDITIONNE";
export type VisibilityRank = "Elite" | "Standard" | "Faible";
export type PostStatus = "ACTIVE" | "PAUSED" | "SOLD" | "EXPIRED";
export type PostBadge = "sponsored" | "trending";

/**
 * Moyenne arithmétique arrondie à 1 décimale ; `average` vaut null sous le seuil d'affichage
 * (réglage du back-office), `count` reste exact (avis masqués exclus).
 */
export interface RatingSummary {
    average: number | null;
    count: number;
}

export interface User {
    id: Uuid;
    /** Null pour un compte inscrit par téléphone. */
    email: string | null;
    full_name: string;
    photo?: string | null;
    /** Null pour un compte inscrit par e-mail. */
    phone?: string | null;
    ville?: Uuid | null;
    ville_name?: string | null;
    commune?: Uuid | null;
    commune_name?: string | null;
    date_joined?: string;
    /** Le numéro de connexion a été vérifié par SMS (lecture seule ; ADR 0006 §17.1). */
    phone_verified?: boolean;
    /** Droits du personnel (DEMO-5) : sert uniquement à afficher ou masquer des liens ; le serveur autorise. */
    staff?: StaffRights;
}

export interface StaffRights {
    is_staff: boolean;
    backoffice: { features: boolean; finance: boolean; finance_export: boolean };
}

/** Mention de vérification précise (« RCCM vérifié ») ; le libellé du serveur ne sert que de repli (ADR 0006 §9.2). */
export interface VerifiedClaim {
    code: ClaimCode | string;
    label: string;
    /** Ce qui a été contrôlé, en une phrase (L1-02) ; repli si le code est inconnu du client. */
    scope?: string;
    verified_at: string | null;
    /** Fin de validité du badge ; nul sans expiration (L1-02). */
    expires_at?: string | null;
}

export type ClaimCode = "RCCM_VERIFIED" | "NIF_VERIFIED" | "NATIONAL_ID_VERIFIED" | "REPRESENTATIVE_VERIFIED" | "NGO_DECREE_VERIFIED";

/** `GET accounts/organizations/<id>/badges/` (public, L1-02). */
export interface OrganizationBadges {
    organization_id: Uuid;
    badges: VerifiedClaim[];
}

export type VerificationDecisionKind = "VALIDE" | "REFUSE" | "REVOQUE";

/** Décision de vérification d'une pièce (`verification/history/`, réservé à `org.verification_submit`). */
export interface VerificationDecision {
    id: Uuid;
    document_type: KycDocumentType;
    document_type_label: string;
    decision: VerificationDecisionKind;
    reason: string;
    decided_at: string;
    expires_at: string | null;
}

/** « Organisation vérifiée » n'existe que si toutes les pièces exigées sont validées, et se lit avec la liste des mentions. */
export interface VerificationSummary {
    complete: boolean;
    label: string | null;
}

export type SellerContextType = "USER" | "PROVIDER" | "ORGANIZATION";

/**
 * Vendeur d'une offre (ADR 0006 §9.6) : le profil sous lequel l'offre est publiée. Ni téléphone, ni e-mail, ni
 * identifiant de compte (règle 10). Ne jamais le renvoyer dans un POST/PATCH d'offre (400 `seller_not_settable`).
 */
export interface Seller {
    context_type: SellerContextType;
    context_id: Uuid;
    display_name: string;
    photo?: string | null;
    org_type?: OrganizationType | null;
    verified_claims: VerifiedClaim[];
    verification_summary: VerificationSummary;
    /** Source unique de l'ancienneté (« Sur Connecte+ depuis <mois année> »). */
    member_since?: string | null;
}

export interface PostImage {
    id: Uuid;
    image: string;
    order?: number;
}

export interface Post {
    id: Uuid;
    seller: Seller;
    seller_name?: string;
    category: Uuid;
    category_name?: string;
    commune: Uuid;
    commune_name?: string;
    post_type: PostType;
    title: string;
    description: string;
    /** `null` pour une offre « Sur devis » (DEMO-B §1). */
    price: string | null;
    is_quote_only?: boolean;
    seller_type?: SellerContextType;
    seller_type_label?: string;
    seller_org_type?: OrganizationType | null;
    seller_org_type_label?: string | null;
    canonical_path?: string;
    canonical_url?: string;
    currency?: Currency;
    condition?: PostCondition | null;
    stock?: number;
    is_price_negotiable?: boolean;
    /** Absent des réponses tant que le troc est éteint côté serveur (L0-14). */
    is_exchangeable?: boolean;
    main_image?: string | null;
    /** Photos supplémentaires de la galerie (main_image non comprise). */
    images?: PostImage[];
    is_favorited?: boolean;
    favorites_count?: number;
    views_count: number;
    likes_count: number;
    created_at: string;
    /** Présent seulement avec `near=lat,lng` : distance arrondie à 0,5 km, jamais de coordonnées (L1-10). */
    distance_km?: number;
    /** Cycle de vie de l'offre (remplace is_active, absent de l'API). */
    status?: PostStatus;
    expires_at?: string | null;
    visibility_score?: number;
    visibility_rank?: VisibilityRank;
    /** Badges fournis par le module ranking (prioritaires sur is_trending / is_sponsored). */
    badges?: PostBadge[];
    is_trending?: boolean;
    is_sponsored?: boolean;
    /** Note de l'offre (ADR 0004 §7.1). Absente des anciennes réponses : les composants s'en passent. */
    offer_rating?: RatingSummary;
    /** Note du contexte vendeur de l'offre ; jamais fusionnée avec la note de l'offre. */
    seller_rating?: RatingSummary;
    shares_count?: number;
    /** Réservé au vendeur : l'offre est masquée par la modération. */
    is_hidden_by_moderation?: boolean;
    /** Moyens de contact acceptés par le vendeur (ADR 0005 §5.2). Jamais de numéro. */
    allowed_channels: ContactChannel[];
    /** Le demandeur peut modifier cette offre (membre avec `offer.edit`, ou titulaire) ; ADR 0006 §9.6. */
    is_owner?: boolean;
}

export interface Category {
    id: Uuid;
    name: string;
    icon?: string;
    slug: string;
}

export interface Commune {
    id: Uuid;
    name: string;
    city: Uuid;
}

export interface City {
    id: Uuid;
    name: string;
    communes: Commune[];
}

export interface Paginated<T> {
    count: number;
    next: string | null;
    previous: string | null;
    results: T[];
}

export interface PostFilters {
    /** Taille de page demandée au serveur (accueil connecté : 8 offres au lieu de la liste entière). */
    page_size?: number;
    search?: string;
    category?: string;
    city?: string;
    commune?: string;
    currency?: Currency | "";
    condition?: PostCondition | "";
    is_exchangeable?: "true" | "";
    price_min?: string;
    price_max?: string;
    ordering?: PostOrdering | "";
    /** Identifiant du contexte vendeur (et non d'un compte), avec `seller_type` pour lever l'ambiguïté. */
    seller?: string;
    seller_type?: SellerContextType;
    /** Commune de référence pour la proximité (D) du classement ; un identifiant invalide est ignoré par l'API. */
    near?: string;
    /** Rayon « près de moi » en km (avec `near=lat,lng`) ; le serveur applique son plafond. */
    radius_km?: number;
    org_type?: OrganizationType | "";
    quote_only?: "true" | "false" | "";
    /** Filtre explicite sur la note de l'offre (règle 4) : jamais appliqué sans choix de l'utilisateur. */
    min_rating?: string;
    sort?: PostSort | "";
}

export type PostSort = "relevance" | "recent" | "price_asc" | "price_desc" | "rating" | "distance";

/** `GET …/share-meta/` (DEMO-B §3). `price`, `is_quote_only` : offres ; `org_type` : vendeurs. */
export interface ShareMeta {
    type: "offer" | "seller";
    title: string;
    description: string;
    image: string | null;
    url: string;
    site_name: string;
    locale: string;
    price?: { amount: string; currency: Currency } | null;
    is_quote_only?: boolean;
    org_type?: OrganizationType | null;
}

export type PostOrdering = "-visibility_score" | "-created_at" | "price" | "-price";

/** Avis (ADR 0004 §7.2). La seule source est le contact : libellé « Avis après contact ». */
export interface Review {
    id: Uuid;
    /** Offre concernée ; null si elle a été purgée. */
    post: Uuid | null;
    /** Vrai si l'avis est celui du visiteur connecté (l'identifiant de l'auteur n'est jamais public). */
    is_mine: boolean;
    /** Nom public de l'auteur (prénom + initiale), tel que renvoyé par l'API. */
    user_name: string;
    offer_rating: number;
    seller_rating: number;
    content: string;
    source: "CONTACT";
    reply_content?: string | null;
    reply_at?: string | null;
    created_at: string;
    /** Renseigné quand l'auteur a modifié son avis. */
    edited_at?: string | null;
    is_post_owner?: boolean;
    /** Vrai tant que l'auteur peut modifier ou supprimer son avis (fenêtre ouverte, ni masqué, ni signalé, sans réponse du vendeur). */
    can_edit?: boolean;
    /** Vrai tant que l'auteur peut supprimer son avis (mêmes conditions que can_edit). */
    can_delete?: boolean;
    /** Identifiant du signalement « contact fictif » ouvert qui conteste cet avis. Réservé à l'auteur ; null sinon. */
    contest_report_id?: Uuid | null;
    /** Vrai si l'auteur a déjà répondu au signalement (une seule réponse). Réservé à l'auteur. */
    contest_responded?: boolean;
}

export type ReviewEligibilityReason =
    | "own_offer"
    | "no_contact"
    | "too_early"
    | "account_too_new"
    | "contact_rejected"
    | "already_reviewed"
    | "recently_deleted"
    | "offer_unavailable";

/** Réponse de GET /interactions/reviews/eligibility/?post= : seul le serveur décide du droit d'avis. */
export interface ReviewEligibility {
    can_review: boolean;
    reason: ReviewEligibilityReason | null;
    /** Date à partir de laquelle l'avis sera possible (reason = too_early ou account_too_new). */
    available_at: string | null;
    /** Avis déjà donné (reason = already_reviewed). */
    review_id: Uuid | null;
}

/** Réponse de POST /moderation/reports/{id}/author-response/. */
export interface AuthorResponseResult {
    id: Uuid;
    status: string;
    author_responded_at: string;
}

export interface ReviewInput {
    offer_rating: number;
    seller_rating: number;
    content: string;
}

export interface ViewStatPoint {
    day: string;
    views: number;
}

export interface DashboardSummary {
    total_views: number;
    today_views: number;
    active_posts: number;
    /** Moyenne des notes vendeur visibles (1 décimale) ; null sans avis, sans seuil d'affichage (privé au vendeur). */
    avg_rating: number | null;
    review_count: number;
    contacts_count?: number;
    contact_rate?: number;
}

export interface DashboardStats {
    history: ViewStatPoint[];
    summary: DashboardSummary;
}

export interface Favorite {
    id: Uuid;
    post: Post;
    created_at: string;
}

export type NotificationType = "COMMENT" | "CONTACT" | "EXCHANGE" | "MESSAGE" | "SYSTEM";

export interface AppNotification {
    id: Uuid;
    /** Destinataire (identifiant de l'utilisateur connecté). */
    user?: Uuid;
    notification_type: NotificationType;
    title: string;
    content: string;
    link?: string | null;
    is_read: boolean;
    created_at: string;
    /** Profil auquel la notification est rattachée (organisation, prestataire) ; null pour le profil personnel (ADR 0006 §9.8). */
    context?: { type: ContextType; id: Uuid; name: string } | null;
}

export type KycDocumentType = "RCCM" | "NIF" | "ID_NATIONALE" | "PIECE_GERANT" | "ARRETE_ONG" | "NAME_CHANGE_PROOF";
export type KycStatus = "EN_ATTENTE" | "VALIDE" | "REFUSE";

/**
 * Pièce de vérification d'une organisation (ADR 0006 §9.4). Le serveur ne renvoie jamais l'URL ni le contenu du
 * fichier : seuls les examinateurs habilités le téléchargent.
 */
export interface OrganizationKycDocument {
    id: Uuid;
    document_type: KycDocumentType;
    document_type_label: string;
    status: KycStatus;
    rejection_reason?: string;
    uploaded_at: string;
    reviewed_at?: string | null;
    /** Fin de validité du badge ; nul si non validée ou sans expiration (L1-02). */
    expires_at?: string | null;
}

// --- Contact du vendeur et consentement par canal (ADR 0005 §5.1) ---

export type ContactChannel = "MESSAGE" | "CALL" | "WHATSAPP";

export interface ContactPhoneState {
    /** Toujours masqué par le serveur (jamais le numéro complet). */
    masked: string;
    is_verified: boolean;
    login_phone_masked: string;
    can_use_login_phone: boolean;
}

export interface ContactChannelState {
    enabled: boolean;
    granted_at?: string | null;
    text_version?: string;
}

export interface ContactSettings {
    /** Profil auquel s'appliquent ces réglages (ADR 0006 §9.8, §17.1). */
    context: { type: ContextType; id: Uuid };
    /**
     * Canaux que ce profil a le droit de configurer (ADR 0006 §17.1, Q-F3) : une organisation n'a que `MESSAGE`
     * tant que l'appel et WhatsApp lui sont fermés. Différent de `allowed_channels` d'une offre (canal effectif).
     */
    available_channels: ContactChannel[];
    /** null tant qu'aucun numéro de contact n'existe. */
    phone: ContactPhoneState | null;
    /** Masque du numéro de connexion ; null sans numéro, et toujours null pour une organisation (`login_phone_not_allowed`). */
    login_phone_masked: string | null;
    /** Numéro de connexion présent et vérifié, donc utilisable comme numéro de contact (jamais vrai pour une organisation). */
    can_use_login_phone: boolean;
    channels: Record<ContactChannel, ContactChannelState>;
    current_text_version: string;
}

export type ContactPhoneInput = { use_login_phone: true } | { phone: string };

/** Canaux qui révèlent un numéro (le message passe par POST interactions/contacts/). */
export type RevealChannel = "CALL" | "WHATSAPP";

/**
 * Réponse de POST interactions/contacts/reveal/ (ADR 0005 §5.4). Contient le numéro du vendeur :
 * à garder en état local uniquement, jamais en cache persistant, stockage ni journal.
 */
export interface RevealedContact {
    contact_event_id: Uuid;
    channel: RevealChannel;
    created: boolean;
    phone: string;
    tel_url: string | null;
    whatsapp_url: string | null;
}

/** Ligne de « Qui a demandé » (ADR 0005 §5.5) : nom abrégé et offre, jamais d'identifiant du visiteur ni de numéro. */
export interface ReceivedReveal {
    id: Uuid;
    channel: RevealChannel;
    created_at: string;
    requester_display_name: string;
    offer: { id: Uuid; title: string };
}

/** GET /api/v1/config/features/ (sous /api/v1/) : fonctionnalités activables par le back-office. */
export interface FeaturesResponse {
  features: { exchange_enabled: boolean };
}

// --- Contextes (profils) du compte : GET accounts/contexts/ (ADR 0006 §9.1) ---

export type ContextType = "USER" | "PROVIDER" | "ORGANIZATION";
/** Rôles d'une organisation (contrat L1-01 §7.1). `OWNER` = « Administrateur principal » à l'écran ; `MEMBER` = « Membre ». */
export type OrganizationRole = "OWNER" | "ADMIN" | "EDITOR" | "ANALYST" | "MEMBER";

/** Périmètre d'une adhésion (contrat L1-01 §7.1). V1 : seule valeur produite `{"type": "ORGANIZATION", "id": null}`. */
export interface MembershipScope {
  type: "ORGANIZATION" | "CITY" | "UNIT";
  id: Uuid | null;
}
export type OrganizationType = "ENTREPRISE" | "BOUTIQUE" | "ONG" | "ORGANISATEUR_EVENEMENTS";

/** Élément de `contexts/` : un profil sous lequel le compte peut agir. `capabilities` ne sert qu'à masquer des boutons. */
export interface AvailableContext {
  type: ContextType;
  id: Uuid;
  name: string;
  /** Rôle dans l'organisation ; null pour le profil personnel et le prestataire. */
  role: OrganizationRole | null;
  org_type: OrganizationType | null;
  /** Prestataire : photo du compte (pas de champ propre). */
  photo: string | null;
  capabilities: string[];
  /** Organisation issue d'un ancien compte entreprise. */
  migrated_from_business: boolean;
  /** @deprecated Dérivé par le serveur (contrat L1-17 §1.1), retiré ensuite : ne plus le lire, utiliser `lifecycle_status` et `restrictions`. */
  status?: OrganizationStatus;
  /** Organisations de `results` seulement (contrat §7.6) ; absent : serveur antérieur à B8, aucune bannière ni badge. */
  governance?: OrganizationGovernance;
  /** Organisations seulement (contrat L1-17 §1.2) ; absent : `ACTIVE`. */
  lifecycle_status?: LifecycleStatus;
  /** Organisations seulement ; absent : `{ suspended: false, measures: [] }`. */
  restrictions?: RestrictionSummary;
  /** Capacités du rôle que les restrictions ciblées retirent (QD-1) ; jamais une capacité que le rôle n'a pas. */
  restricted_capabilities?: string[];
}

/**
 * Organisation suspendue, en fermeture (`CLOSING`) ou `ARCHIVED` dont le compte est membre actif (L0-09 UX-SUSP, section 3).
 * Jamais de motif, de date, d'auteur de décision, de NIF ni de liste de membres (règle 10).
 */
export interface UnavailableOrganization extends Omit<AvailableContext, "type" | "role" | "org_type" | "governance" | "restricted_capabilities"> {
  type: "ORGANIZATION";
  role: OrganizationRole;
  org_type: OrganizationType;
  /** `CLOSING`, `ARCHIVED`, ou `ACTIVE`/`DORMANT` quand l'organisation est suspendue (contrat L1-17 §1.2). */
  lifecycle_status: LifecycleStatus;
  restrictions: RestrictionSummary;
  /** Qui a provoqué la dernière transition ; `null` sans `org.view_restrictions`. */
  lifecycle_origin: LifecycleOrigin | null;
}

export interface ContextsResponse {
  count: number;
  next: string | null;
  previous: string | null;
  results: AvailableContext[];
  /** Absent = `[]` (serveur plus ancien). */
  unavailable?: UnavailableOrganization[];
}

/** Réponse de `contexts/` normalisée par le front : `unavailable` toujours présent, `lifecycle_status` et `restrictions` toujours renseignés. */
export interface ContextsData {
  results: AvailableContext[];
  unavailable: UnavailableOrganization[];
}

// --- Organisations (ADR 0006 §9.2, §17.2, §19.1) ---

/** @deprecated Statut dérivé (contrat L1-17 §1.1) : lire `LifecycleStatus` et `RestrictionSummary`. */
export type OrganizationStatus = "ACTIVE" | "SUSPENDED" | "ARCHIVED";

/** Cycle de vie d'une organisation (contrat L1-17 §0.1). `ERASED` n'est jamais servi aux membres. */
export type LifecycleStatus = "ACTIVE" | "DORMANT" | "CLOSING" | "ARCHIVED";
/** Qui a provoqué la dernière transition du cycle de vie (jamais l'auteur). */
export type LifecycleOrigin = "MEMBERS" | "CONNECTE_PLUS" | "AUTOMATIC";

/** Mesures de restriction (contrat L1-17 §0.1). `FULL_SUSPENSION` = suspension totale. */
export type RestrictionMeasure =
  | "FULL_SUSPENSION"
  | "PUBLICATION_BLOCK"
  | "PUBLIC_VISIBILITY_HIDDEN"
  | "CONTACT_BLOCK"
  | "MESSAGING_BLOCK"
  | "REVIEW_REPLY_BLOCK"
  | "TEAM_CHANGES_BLOCK"
  | "PROFILE_EDIT_BLOCK";
/** Mesures ciblées : toutes sauf la suspension totale. */
export type TargetedMeasure = Exclude<RestrictionMeasure, "FULL_SUSPENSION">;

/** Résumé lu sans requête de plus (contrat §0.2) : `measures` contient `FULL_SUSPENSION` si et seulement si `suspended`. */
export interface RestrictionSummary {
  suspended: boolean;
  measures: RestrictionMeasure[];
}

/** `OrganizationInternal.lifecycle` (contrat §0.2). `closure_effective_at` n'est non nul qu'en `CLOSING`. */
export interface Lifecycle {
  status: LifecycleStatus;
  since: string;
  closure_effective_at: string | null;
  origin: LifecycleOrigin | null;
}

export type RestrictionStatus = "ACTIVE" | "LIFTED" | "EXPIRED";
export type RestrictionDisclosure = "STANDARD" | "LIMITED";
export type RequiredActionCode = "NONE" | "CONTACT_SUPPORT" | "SUBMIT_DOCUMENTS" | "REGULARIZE_GOVERNANCE" | "REMOVE_CONTENT" | "UPDATE_PROFILE" | "AWAIT_REVIEW";

/**
 * Restriction lue par `organizations/<id>/restrictions/` (`org.view_restrictions`, contrat §2.1). Liste blanche stricte :
 * jamais de note interne, d'auteur, d'origine ni de motif de levée (règle 10).
 */
export interface OrganizationRestriction {
  id: Uuid;
  status: RestrictionStatus;
  measure: RestrictionMeasure;
  scope: MembershipScope;
  category: { code: string; label: string };
  /** Texte de la catégorie, configuré en back-office. */
  explanation: string;
  /** `null` quand `disclosure` vaut `LIMITED`. */
  communicated_reason: string | null;
  disclosure: RestrictionDisclosure;
  since: string;
  ends_at: string | null;
  required_action: { code: RequiredActionCode; detail: string | null };
  appeal: { mode: "NONE" | "SUPPORT_REQUEST"; deadline: string | null };
  lifted_at: string | null;
}

export type ClosureReasonCode = "activity_ended" | "duplicate" | "merged_into_other" | "no_longer_needed" | "other";
export type PendingObligationCode = "payments_open" | "refunds_open" | "tickets_sold" | "subscriptions_active" | "provider_unavailable";

/** Réponse de `POST` et `DELETE organizations/<id>/closure/` (contrat §3.1, §3.2). Codes d'obligations seulement : aucune donnée personnelle. */
export interface ClosureResponse {
  organization_id: Uuid;
  lifecycle_status: LifecycleStatus;
  closure_effective_at: string | null;
  pending_obligations: string[];
}

/**
 * État de gouvernance d'une organisation (contrat §7.6), indépendant du statut (règle 8).
 * `MISSING` : aucun administrateur principal actif. `under_review` : création retenue en revue par l'équipe Connecte+.
 * Jamais de seuil ni de niveau de vérification.
 */
export interface OrganizationGovernance {
  primary_admin_state: "OK" | "MISSING";
  under_review: boolean;
}

/** État d'une pièce exigée dans `OrganizationInternal.verification.required`. */
export type RequiredDocumentState = "NONE" | "EN_ATTENTE" | "VALIDE" | "REFUSE";

export interface RequiredDocument {
    document_type: KycDocumentType;
    label: string;
    state: RequiredDocumentState;
}

export interface OrganizationVerificationBlock {
    required: RequiredDocument[];
    verified_claims: VerifiedClaim[];
    summary: VerificationSummary;
}

/** Détail réservé aux membres actifs. `nif` n'est renseigné que pour les administrateurs principaux et les administrateurs (règle 10). */
export interface OrganizationInternal {
    id: Uuid;
    name: string;
    org_type: OrganizationType;
    description: string;
    logo: string | null;
    nif: string | null;
    city_id: Uuid | null;
    commune_id: Uuid | null;
    category_ids: Uuid[];
    /** @deprecated Dérivé (contrat L1-17 §1.1) : ne plus le lire, utiliser `lifecycle` et `restrictions`. */
    status?: OrganizationStatus;
    created_at: string;
    my_role: OrganizationRole;
    capabilities: string[];
    /** Organisation issue d'un ancien compte entreprise. Absent : faux (la clé disparaîtra avec la migration). */
    migrated_from_business?: boolean;
    verification: OrganizationVerificationBlock;
    /** Contrat §7.6 ; absent : serveur antérieur à B8 (aucune bannière). */
    governance?: OrganizationGovernance;
    /** Contrat L1-17 §1.1 ; `lifecycle.origin` n'est servi qu'aux détenteurs de `org.view_restrictions`. */
    lifecycle?: Lifecycle;
    restrictions?: RestrictionSummary;
    /** Capacités que les restrictions ciblées retirent au demandeur (QD-1). */
    restricted_capabilities?: string[];
    /** Vrai si modifier `name` ou `legal_name` renverrait `409 name_locked_by_verification`. */
    name_locked?: boolean;
    /** [B5] Dénomination légale : chaîne pour `org.edit_profile`, `null` pour les autres rôles ; absent : serveur antérieur. Jamais publique. */
    legal_name?: string | null;
    /** [B5] Demande de modification du nom en cours ; `null` (ou `open_request_id` nul) sans `org.request_name_change`. */
    name_change?: { open_request_id: Uuid | null } | null;
}

export type NameChangeStatus = "DOCUMENTS_REQUIRED" | "PENDING_REVIEW" | "COMPLETED" | "REJECTED" | "CANCELLED" | "VOID";
export type NameChangeType = "TYPO_CORRECTION" | "DISPLAY_NAME_CHANGE" | "LEGAL_NAME_CHANGE";
export type NameChangeReason = "typo" | "rebranding" | "legal_rename" | "legal_form_change" | "other";
export type NameChangeDecisionReason = "approved" | "documents_insufficient" | "authority_not_established" | "new_entity_required" | "protected_name_conflict" | "other";

/** Pièce rattachée à une demande : métadonnées seulement, jamais de fichier ni d'URL (contrat L1-17 §4.2). */
export interface NameChangeDocument {
    id: Uuid;
    document_type: KycDocumentType;
    status: KycStatus;
}

/** Demande de modification du nom (contrat L1-17 §4.2). Jamais l'identité du demandeur (seulement `is_mine`) ni celle du réviseur. */
export interface NameChangeRequest {
    id: Uuid;
    status: NameChangeStatus;
    change_type: NameChangeType;
    current_display_name: string;
    current_legal_name: string;
    proposed_display_name: string;
    proposed_legal_name: string;
    reason_code: NameChangeReason;
    note: string;
    documents: NameChangeDocument[];
    requested_at: string;
    decided_at: string | null;
    decision_reason: NameChangeDecisionReason | null;
    is_mine: boolean;
}

/** Corps de `POST name-change-requests/` (contrat L1-17 §4.3) : un nom non modifié est une chaîne vide. */
export interface NameChangeBody {
    change_type: NameChangeType;
    proposed_display_name: string;
    proposed_legal_name: string;
    reason_code: NameChangeReason;
    note: string;
    confirm: true;
    password: string;
}

/** Élément de la liste publique `organizations/` : liste blanche stricte, ni NIF, ni statut, ni coordonnées, ni membres. */
export interface PublicOrganization {
    id: Uuid;
    name: string;
    org_type: OrganizationType;
    description: string;
    logo: string | null;
    city_id: Uuid | null;
    commune_id: Uuid | null;
    category_ids: Uuid[];
    verified_claims: VerifiedClaim[];
    verification_summary: VerificationSummary;
    member_since: string;
    /** Présent seulement avec `near=lat,lng` (L1-10). */
    distance_km?: number;
}

export interface OrganizationFilters {
    /** `lat,lng` du visiteur (jamais stocké ni mis dans l'URL) et rayon en km. */
    near?: string;
    radius_km?: number;
    search?: string;
    org_type?: OrganizationType | "";
    claim?: ClaimCode | "";
    fully_verified?: boolean;
}

/** `organizations/limits/` (contrat §7.5) : limites lues dans les réglages du serveur. Aucun plafond d'organisations n'est exposé. */
export interface OrganizationLimits {
    max_categories_per_context: number;
    name_min_length: number;
    name_max_length: number;
    description_max_length: number;
    /** Durée de validité d'une invitation (jours) : absente si le serveur ne la renvoie pas (le texte est alors omis). */
    invitation_ttl_days?: number;
    /** Nombre maximal d'invitations ouvertes (contrat §7.5) : facultatif, jamais affiché. */
    max_pending_invitations?: number;
    /** Délai de fermeture en jours (contrat L1-17 §3.1, C3) : 0 = immédiate sans obligation ; absent, aucune durée n'est annoncée. */
    closure_delay_days?: number;
}

/**
 * Statut effectif d'une invitation (contrat §0 et §7.4) : une `PENDING` ou une `AWAITING_CONFIRMATION` échue est présentée `EXPIRED`.
 * `AWAITING_CONFIRMATION` : invitation Administrateur acceptée, en attente de confirmation par l'émetteur ou un administrateur principal.
 */
export type InvitationStatus = "PENDING" | "AWAITING_CONFIRMATION" | "ACCEPTED" | "DECLINED" | "REVOKED" | "REJECTED" | "EXPIRED";

/** Rôles qu'une invitation peut donner (contrat §7.4.1), dans la limite de ce que l'émetteur peut déléguer. Jamais OWNER. */
export type InvitableRole = "ADMIN" | "EDITOR" | "ANALYST" | "MEMBER";

/**
 * Invitation en liste (`organizations/<id>/invitations/`, `org.manage_members`). Jamais le jeton ni son empreinte, jamais le code
 * de rattachement. `accepted_by_display_name` et `accepted_by_phone_hint` ne sont renseignés que si `can_confirm` et
 * `AWAITING_CONFIRMATION` (règle 10 : indice affiché seulement au confirmateur, jamais copié ailleurs).
 */
export interface OrganizationInvitation {
    invitation_id: Uuid;
    role: InvitableRole;
    status: InvitationStatus;
    label: string;
    created_at: string;
    expires_at: string;
    created_by_display_name: string;
    is_mine: boolean;
    /** Champs de l'invitation v2 (B7). Absents d'un serveur antérieur : traités comme une invitation sans confirmation. */
    scope?: MembershipScope;
    requires_confirmation?: boolean;
    accepted_at?: string | null;
    confirmation_expires_at?: string | null;
    accepted_by_display_name?: string | null;
    accepted_by_phone_hint?: string | null;
    can_confirm?: boolean;
    inviter_has_authority?: boolean;
}

/** Demande d'accès à confirmer (liste `?status=AWAITING_CONFIRMATION`) : les champs d'attente sont toujours présents. */
export interface AwaitingConfirmationInvitation extends OrganizationInvitation {
    accepted_at: string | null;
    confirmation_expires_at: string | null;
    accepted_by_display_name: string | null;
    accepted_by_phone_hint: string | null;
    can_confirm: boolean;
    inviter_has_authority: boolean;
}

/** Corps de création : `scope` n'est jamais envoyé en V1 (défaut serveur). */
export interface CreateInvitationBody {
    role: InvitableRole;
    label?: string;
}

/** Réponse 201 : `link_token` n'existe que dans cette réponse et n'est jamais relisible. */
export interface CreatedInvitation extends Omit<OrganizationInvitation, "created_by_display_name" | "is_mine"> {
    link_token: string;
}

/** `organization-invitations/preview/` : aucune donnée de l'équipe. */
export interface InvitationPreview {
    organization_name: string;
    org_type: OrganizationType;
    role: InvitableRole;
    expires_at: string;
    invited_by_display_name: string;
    /** Champs v2 (B7). Absents d'un serveur antérieur : rien n'est affiché pour eux. */
    scope?: MembershipScope;
    capabilities?: string[];
    requires_confirmation?: boolean;
}

/** `accept/` en 200 : appartenance active. `membership_id` n'est pas affiché. */
export interface InvitationJoined {
    /** Absent d'un serveur antérieur : traité comme `ACTIVE`. */
    status?: "ACTIVE";
    organization_id: Uuid;
    organization_name: string;
    role: InvitableRole;
    membership_id: Uuid;
}

/**
 * `accept/` en 202 (rôle Administrateur) : aucune appartenance, aucun contexte. `confirmation_code` est un secret à usage unique :
 * copié dans l'état local de l'écran qui l'affiche, puis la mutation est remise à zéro (jamais dans un cache ni un stockage).
 */
export interface InvitationAwaitingConfirmation {
    status: "AWAITING_CONFIRMATION";
    invitation_id: Uuid;
    organization_name: string;
    role: InvitableRole;
    confirmation_expires_at: string;
    confirmation_code: string;
}

export type InvitationAccepted = InvitationJoined | InvitationAwaitingConfirmation;

/** Corps de `confirm/` : `code` = exactement 6 chiffres en chaîne (espaces retirés par le front). */
export interface ConfirmInvitationBody {
    confirm: true;
    password: string;
    code: string;
}

/** Élément de `organization-invitations/awaiting/` (personne qui a accepté). Jamais de code. */
export interface MyAwaitingInvitation {
    invitation_id: Uuid;
    organization_name: string;
    org_type: OrganizationType;
    role: InvitableRole;
    scope?: MembershipScope;
    accepted_at: string;
    confirmation_expires_at: string;
    status: "AWAITING_CONFIRMATION" | "EXPIRED";
}

/** `organization-invitations/<id>/confirmation-code/` : nouveau code (l'ancien cesse de valoir). Affiché une fois, jamais conservé. */
export interface NewConfirmationCode {
    invitation_id: Uuid;
    confirmation_code: string;
    confirmation_expires_at: string;
}

/**
 * Membre actif d'une organisation (`organizations/<id>/members/`, L1-01). Liste blanche stricte : nom abrégé seulement,
 * jamais de téléphone, d'e-mail, de nom complet, de photo ni d'identifiant de compte (règle 10).
 * `is_last_effective_owner` : `null` si l'appelant n'a pas `org.manage_members`.
 */
export interface OrganizationMember {
    membership_id: Uuid;
    display_name: string;
    role: OrganizationRole;
    joined_at: string;
    is_self: boolean;
    is_last_effective_owner: boolean | null;
    /** Périmètre (B6). Absent d'un serveur antérieur : rien n'est affiché. Jamais modifiable en V1. */
    scope?: MembershipScope;
}

/**
 * Corps du PATCH d'un rôle (contrat §7.2) : jamais `OWNER` (refusé `400 use_primary_admin_nomination` : on passe par une
 * nomination). `confirm` et `password` seulement pour la rétrogradation d'un Administrateur principal.
 */
export interface ChangeMemberRoleBody {
    role: AssignableRole;
    confirm?: true;
    password?: string;
}

/** Rôles attribuables par « Changer le rôle » (contrat §7.2) : tous sauf Administrateur principal. */
export type AssignableRole = Exclude<OrganizationRole, "OWNER">;

// --- Nominations d'un Administrateur principal (contrat L1-01 §7.3, ADR 0010 D5) ---

/** `PROMOTE` : un Administrateur principal de plus ; `TRANSFER` : l'initiateur prend `initiator_new_role` à l'aboutissement. */
export type NominationKind = "PROMOTE" | "TRANSFER";
/** Statut effectif : une nomination ouverte échue est présentée `EXPIRED` par le serveur. */
export type NominationStatus = "PENDING_ACCEPTANCE" | "PENDING_REVIEW" | "COMPLETED" | "DECLINED" | "CANCELLED" | "REJECTED" | "EXPIRED" | "VOID";
/** Rôle de repli de l'initiateur d'un `TRANSFER` (jamais `OWNER`). */
export type NominationFallbackRole = AssignableRole;

/**
 * Objet `PrimaryAdminNomination` (clés exactes du contrat §7.3). `target.membership_id` ne sert qu'au badge de la ligne et
 * n'est jamais affiché ; `nomination_id` non plus. `assurance_level` n'est jamais exposé (seulement `requires_review`).
 */
export interface PrimaryAdminNomination {
    nomination_id: Uuid;
    kind: NominationKind;
    status: NominationStatus;
    target: { membership_id: Uuid; display_name: string };
    /** `null` si le compte de l'initiateur n'existe plus : texte de repli à l'écran. */
    initiated_by_display_name: string | null;
    initiator_new_role: NominationFallbackRole | null;
    requires_review: boolean;
    created_at: string;
    expires_at: string;
    decided_at: string | null;
    /** La nomination vise l'appelant (lui seul peut accepter ou refuser). */
    is_target_me: boolean;
    /** L'appelant est l'initiateur (« Proposé(e) par vous », ajout B9). */
    is_mine: boolean;
    /** L'appelant peut annuler (initiateur ou Administrateur principal effectif, nomination ouverte). */
    can_cancel: boolean;
}

/** Corps de création (contrat §7.3.1) : `my_new_role` obligatoire pour `TRANSFER`, `null` pour `PROMOTE`. */
export interface CreateNominationBody {
    membership_id: Uuid;
    kind: NominationKind;
    my_new_role: NominationFallbackRole | null;
    confirm: true;
    password: string;
}

/** Corps de création/modification : jamais `status`, `id`, `my_role`, ni `org_type` en modification. */
export interface OrganizationInput {
    name: string;
    org_type?: OrganizationType;
    description: string;
    nif: string;
    /** [B5] Dénomination légale (`org.edit_profile`) ; chaîne vide permise. */
    legal_name?: string;
    category_ids: Uuid[];
    city_id: Uuid | null;
    commune_id: Uuid | null;
}

/** État de vérification renvoyé par `organizations/<id>/verification/` (ADR 0006 §9.4 ; état `MANQUANTE` si rien n'est déposé). */
export type RequirementStatus = KycStatus | "MANQUANTE";

export interface VerificationRequirement {
    document_type: KycDocumentType;
    document_type_label: string;
    claim_code: ClaimCode | string;
    claim_label: string;
    status: RequirementStatus;
    rejection_reason: string;
}

export interface OrganizationVerification {
    verified_claims: VerifiedClaim[];
    summary: VerificationSummary;
    requirements: VerificationRequirement[];
}

// --- Prestataire individuel (ADR 0006 §9.3) ---

export type ProviderStatus = "ACTIVE" | "ARCHIVED";

export interface ProviderProfile {
    id: Uuid;
    display_name: string;
    bio: string;
    category_ids: Uuid[];
    status: ProviderStatus;
    created_at: string;
}

export interface ProviderInput {
    display_name?: string;
    bio?: string;
    category_ids?: Uuid[];
}

// --- Profil public d'un vendeur (ADR 0006 §9.7) ---

/** `marketplace/sellers/<user|provider|organization>/<uuid>/` : aucun téléphone, e-mail, adresse exacte ni membre. */
export interface SellerProfileData {
    context_type: SellerContextType;
    context_id: Uuid;
    display_name: string;
    photo: string | null;
    /** Description de l'organisation, bio du prestataire, null pour un compte personnel. */
    description: string | null;
    org_type: OrganizationType | null;
    verified_claims: VerifiedClaim[];
    verification_summary: VerificationSummary;
    member_since: string | null;
    seller_rating: RatingSummary;
    active_offers_count: number;
    /** L1-04-B : `null` quand non applicable (prestataire, compte personnel). */
    city_id?: Uuid | null;
    commune_id?: Uuid | null;
    category?: { id: Uuid; name: string; slug: string } | null;
    followers_count?: number | null;
    member_since_year?: number | null;
}

// --- Page publique d'organisation et suivi (DEMO-A, `docs/specs/DEMO-A-contrat-api.md`) ---

/** Page publique d'une organisation (§1.1). `cover` est toujours `null` pour l'instant. */
export interface OrganizationPageData {
    context_type: "ORGANIZATION";
    context_id: Uuid;
    display_name: string;
    photo: string | null;
    cover: string | null;
    description: string | null;
    org_type: OrganizationType | null;
    city_id: Uuid | null;
    commune_id: Uuid | null;
    category_ids: Uuid[];
    verified_claims: VerifiedClaim[];
    verification_summary: VerificationSummary;
    member_since: string | null;
    followers_count: number;
    active_offers_count: number;
    posts_count: number;
    seller_rating: RatingSummary;
}

/** Publication du fil (§1.2). Aucun auteur n'est exposé. */
export interface OrganizationPost {
    id: Uuid;
    body: string;
    image: string | null;
    created_at: string;
}

export type FollowTargetType = "organization" | "provider";

/** §2.3 */
export interface FollowState {
    following: boolean;
    notify_posts: boolean;
    is_own_context: boolean;
}

/** §2.1 */
export interface FollowResult {
    following: true;
    notify_posts: boolean;
    followers_count: number;
}

/** §2.2 : `followers_count` vaut `null` si la cible n'est plus publique. */
export interface UnfollowResult {
    following: false;
    followers_count: number | null;
}

/** §2.5 : une cible indisponible garde sa ligne, avec `display_name`, `photo` et `org_type` à `null`. */
export interface FollowedItem {
    context_type: "ORGANIZATION" | "PROVIDER";
    context_id: Uuid;
    display_name: string | null;
    photo: string | null;
    org_type: OrganizationType | null;
    notify_posts: boolean;
    followed_at: string;
    is_available: boolean;
}

// --- Plans, paiements et promotions (L1-11, L1-12, DEMO-C) ---

export type PaymentStatus = "INITIATED" | "PENDING" | "SUCCESSFUL" | "FAILED" | "EXPIRED" | "CANCELLED" | "RECONCILIATION_REQUIRED";
export type PaymentMethod = "MPESA" | "ORANGE_MONEY" | "AIRTEL_MONEY";

export interface PaymentReceipt {
    title: "RECEIPT";
    number: string;
    paid_at: string | null;
    item_amount: string;
    provider_fee: string;
    total_amount: string;
    currency: Currency;
    method: string;
    msisdn_masked: string | null;
}

export interface Payment {
    id: Uuid;
    reference: string;
    status: PaymentStatus;
    status_reason: string;
    is_final: boolean;
    is_paid: boolean;
    purpose: { type: "plan" | "promotion" | "ticket" | "donation" | "subscription"; id: Uuid };
    payer_context: { type: SellerContextType; id: Uuid };
    item_amount: string;
    provider_fee: string;
    total_amount: string;
    currency: Currency;
    method: string;
    msisdn_masked: string | null;
    expires_at: string | null;
    confirmed_at: string | null;
    created_at: string;
    receipt: PaymentReceipt | null;
}

export interface CatalogPrice {
    currency: Currency;
    amount: string;
}

export interface PlanCapability {
    code: string;
    label: string;
    limit_type: string;
    limit: number | null;
    unlimited: boolean;
    level: string | null;
    provisional?: boolean;
}

export interface Plan {
    code: string;
    family: string;
    name: string;
    description: string;
    version: number;
    period_days: number;
    eligible_holder_types: SellerContextType[];
    is_demo: boolean;
    prices: CatalogPrice[];
    purchasable_currencies: Currency[];
    capabilities: PlanCapability[];
}

export type EntitlementStatus = "PENDING" | "ACTIVE" | "SUSPENDED" | "EXPIRED" | "REVOKED";

/** Ligne du récapitulatif (ECA-03, contrat §10) : usage et état en plus de la capacité du catalogue. */
export interface EntitlementCapability extends PlanCapability {
    used?: number | null;
    remaining?: number | null;
    over_limit?: boolean;
    ui_state?: "FREE" | "INCLUDED" | "LIMIT_REACHED";
    upgrade_available?: boolean | null;
    /** Échéance du droit (crédits) ; `null` en vue limitée. */
    resets_at?: string | null;
    /** Faux : aucun blocage ni jauge. */
    enforced?: boolean;
    source?: { product_code: string; product_name: string; expires_at: string | null } | null;
}

export interface EntitlementSummary {
    holder: { type: SellerContextType; id: Uuid };
    scope: "full" | "limited";
    capabilities: EntitlementCapability[];
    current_entitlements?: { id: Uuid; product_code: string; status: EntitlementStatus; starts_at: string | null; expires_at: string | null }[];
}

export interface Purchase {
    id: Uuid;
    status: "OPEN" | "COMPLETED" | "CLOSED";
    close_reason: string;
    product: { code: string; name: string; version: number; period_days: number };
    holder: { type: SellerContextType; id: Uuid };
    currency: Currency;
    price_paid: string;
    created_at: string;
    paid_at: string | null;
    entitlement: { id: Uuid; status: EntitlementStatus; starts_at: string | null; expires_at: string | null } | null;
    payment: Payment | null;
}

export interface PromotionPackage {
    code: string;
    name: string;
    description: string;
    duration_days: number;
    is_demo: boolean;
    prices: CatalogPrice[];
    purchasable_currencies: Currency[];
    /** Crédits demandés ; absent ou `null` : formule non finançable par crédit (ECA-03). */
    credit_cost?: number | null;
}

export type PromotionFunding = "PAYMENT" | "CREDIT";
export type PromotionStatus = "PENDING_PAYMENT" | "ACTIVE" | "SUSPENDED" | "EXPIRED" | "CANCELLED";
export type PromotionTargetType = "OFFER" | "ORGANIZATION" | "EVENT" | "JOB" | "CAMPAIGN";

/** Cible vue par l'écran d'achat (`promotions/targets/<type>/<id>/`, ECA-08). */
export interface PromotionTarget {
    type: PromotionTargetType;
    id: Uuid;
    title: string;
    city_id: Uuid | null;
    commune_id: Uuid | null;
    /** Début de l'événement, échéance de l'offre d'emploi, ou fin de la campagne. */
    date: string | null;
    promotable: boolean;
    allows_category: boolean;
}

export interface Promotion {
    id: Uuid;
    status: PromotionStatus;
    status_reason: string;
    /** `title` : liste seulement, pour un événement, un emploi ou une campagne ; `null` si la cible a disparu. */
    target: { type: PromotionTargetType; id: Uuid; title?: string | null };
    package: { code: string; name: string; duration_days: number };
    currency: Currency;
    price_paid: string;
    city_id: Uuid | null;
    commune_id: Uuid | null;
    category_id: Uuid | null;
    starts_at: string | null;
    ends_at: string | null;
    created_at: string;
    payment: Payment | null;
    funding?: PromotionFunding;
}

/** Corps d'achat : le montant n'est jamais envoyé (fixé par le serveur). */
export interface PaymentInput {
    method: PaymentMethod;
    msisdn: string;
}

export interface PurchaseBody {
    product_code: string;
    currency: Currency;
    payment: PaymentInput;
}

export type PromotionBody = {
    target_type: PromotionTargetType;
    target_id: Uuid;
    package_code: string;
    currency: Currency;
    city_id: Uuid | null;
    /** Commune ciblée : sa ville est imposée par le serveur. */
    commune_id: Uuid | null;
    category_id: Uuid | null;
} & (
    | { funding?: "PAYMENT"; payment: PaymentInput }
    /** Crédit de promotion : ni opérateur ni numéro (ECA-03). */
    | { funding: "CREDIT"; payment?: never }
);

export interface SponsoredSlot {
    sponsored: true;
    label: string;
    promotion_id: Uuid;
    /** Jeton signé qui désigne la promotion, jamais le visiteur (DEMO-G §6.1). */
    tracking_token?: string;
    target_type: PromotionTargetType;
    target_id: Uuid;
    /** Offre. */
    title?: string;
    seller?: { type: SellerContextType; id: Uuid };
    /** Organisation. */
    name?: string;
    image_url: string | null;
    /** Événement : début. Emploi : date limite de candidature. Campagne : fin. */
    date?: string;
}

export interface SponsoredResponse {
    label: string;
    every_n: number;
    results: SponsoredSlot[];
}

// --- Événements, calendrier, billetterie QR (DEMO-D) ---

export type EventStatus = "DRAFT" | "PUBLISHED" | "POSTPONED" | "CANCELLED";
export type EventOrderStatus = "PENDING_PAYMENT" | "CONFIRMED" | "CANCELLED" | "EXPIRED";
export type EventOrderReason = "" | "payment_closed" | "reservation_elapsed" | "event_cancelled" | "event_ended" | "sold_out" | "refunded";
export type TicketStatus = "VALID" | "USED" | "CANCELLED";

export interface EventPrice {
    currency: Currency;
    amount: string;
}

export interface EventCard {
    id: Uuid;
    title: string;
    status: EventStatus;
    starts_at: string;
    ends_at: string;
    city: { id: Uuid; name: string };
    commune: { id: Uuid; name: string } | null;
    venue_name: string;
    image: string | null;
    organizer: { type: "ORGANIZATION" | "PROVIDER"; id: Uuid; display_name: string; photo: string | null };
    is_free: boolean;
    price_from: EventPrice[];
    sold_out: boolean;
    /** Absent d'un serveur antérieur, `null` sans catégorie (ECA-06-S1). */
    category?: EventCategoryRef | null;
}

export interface EventTicketType {
    id: Uuid;
    name: string;
    description: string;
    price: string;
    currency: Currency;
    is_free: boolean;
    remaining: number;
    sold_out: boolean;
    max_per_order: number;
    sales_start: string | null;
    sales_end: string | null;
    on_sale: boolean;
}

export interface EventDetail extends EventCard {
    description: string;
    address: string;
    previous_starts_at: string | null;
    cancellation_message: string;
    ticketing_available: boolean;
    ticket_types: EventTicketType[];
}

export interface ManagedTicketType extends EventTicketType {
    quota: number;
    sold: number;
    held: number;
    is_active: boolean;
}

export interface ManagedEvent extends Omit<EventDetail, "ticket_types"> {
    published_at: string | null;
    cancelled_at: string | null;
    /** Mise à la corbeille ; nul hors corbeille. */
    deleted_at: string | null;
    /** Date à partir de laquelle un événement en corbeille est supprimé définitivement ; nul hors corbeille. */
    purge_at: string | null;
    /** Plafond par commande que recevra un type de billet créé sans `max_per_order`. Absent d'un serveur antérieur à ECA-17c. */
    default_max_per_order?: number;
    ticket_types: ManagedTicketType[];
}

export interface EventCalendar {
    city: { id: Uuid; name: string };
    month: string;
    timezone: string;
    count: number;
    days: { date: string; events: EventCard[] }[];
}

export interface EventRef {
    id: Uuid;
    title: string;
    status: EventStatus;
    starts_at: string;
    ends_at: string;
    venue_name: string;
}

export interface Ticket {
    id: Uuid;
    code: string;
    status: TicketStatus;
    event: EventRef;
    ticket_type: { id: Uuid; name: string };
    /** Contenu du QR : jamais journalisé, jamais mis en cache hors de la mémoire de l'écran. `null` si le billet est annulé. */
    qr_token: string | null;
    issued_at: string;
    checked_in_at: string | null;
}

export interface EventOrder {
    id: Uuid;
    status: EventOrderStatus;
    status_reason: EventOrderReason;
    refund_requested: boolean;
    event: EventRef;
    ticket_type: { id: Uuid; name: string };
    quantity: number;
    unit_price: string;
    total_amount: string;
    currency: Currency;
    reserved_until: string | null;
    created_at: string;
    payment: Payment | null;
    tickets: Ticket[];
}

export interface EventOrderBody {
    ticket_type_id: Uuid;
    quantity: number;
    payment?: PaymentInput;
}

export interface EventFilters {
    city?: string;
    commune?: string;
    month?: string;
    when?: "upcoming" | "past";
    free?: "true" | "false" | "";
    /** Organisation organisatrice (DEMO-3) : 400 si ce n'est pas un UUID. */
    organization?: Uuid | "";
    /** Slug ou identifiant de catégorie (ECA-06-S1) : 400 sur `category` si elle est inconnue. */
    category?: string;
}

export interface EventFormValues {
    title: string;
    description: string;
    city_id: Uuid;
    commune_id?: Uuid | null;
    venue_name: string;
    address?: string;
    starts_at: string;
    ends_at: string;
    image?: File | null;
    /** Facultative pour un brouillon (ECA-06-S1) ; 400 sur `category_id` si elle change pour une catégorie inconnue ou inactive. */
    category_id?: Uuid | null;
}

export interface TicketTypeBody {
    name: string;
    description?: string;
    price: string;
    currency: Currency;
    quota: number;
    max_per_order?: number;
    sales_start?: string | null;
    sales_end?: string | null;
    is_active?: boolean;
}

export interface EventSummary {
    event_id: Uuid;
    ticket_types: { id: Uuid; name: string; quota: number; sold: number; held: number; remaining: number; checked_in: number }[];
    totals: { issued: number; checked_in: number; attendance_rate: number };
    revenue: EventPrice[] | null;
}

/** Contrôleur désigné d'un événement (`manage/<id>/staff/`, ECA-06-S4). Ni téléphone, ni e-mail, ni nom complet. */
export interface StaffAssignment {
    id: Uuid;
    membership_id: Uuid;
    display_name: string;
    role: OrganizationRole;
    joined_at: string;
    assigned_at: string;
}

/** Ligne de « Mes contrôles » (`events/my-check-ins/`). */
export interface MyCheckIn {
    event: EventRef;
    organizer: { id: Uuid; display_name: string | null };
    check_in_opens_at: string;
}

/** Lecture de l'écran de contrôle (`manage/<id>/check-in/`) : ni billets émis, ni recettes, ni détenteur. */
export interface CheckInInfo {
    event: EventRef;
    check_in_opens_at: string;
    checked_in: number;
}

export interface CheckInAccepted {
    result: "accepted";
    ticket: { code: string; ticket_type: string; status: TicketStatus; checked_in_at: string };
}

/** Vérification d'authenticité d'un billet (lecture seule, ne valide pas l'entrée). */
export interface TicketVerification {
    status: "authentic" | "used" | "cancelled" | "not_recognized";
    ticket_type?: string;
    event?: string;
    event_status?: EventStatus;
    checked_in_at?: string;
}

// --- Emplois, candidatures et appels d'offres (DEMO-E) ---

export interface RecruitmentOrganization {
  id: Uuid;
  name: string;
  logo: string | null;
}
export interface NamedRef {
  id: Uuid;
  name: string;
}

export type ContractType = "CDI" | "CDD" | "STAGE" | "FREELANCE" | "TEMPORAIRE" | "BENEVOLAT";
export type JobStatus = "DRAFT" | "PUBLISHED" | "CLOSED";
export type ApplicationStatus = "RECEIVED" | "SHORTLISTED" | "INTERVIEW" | "SELECTED" | "REJECTED" | "WITHDRAWN";

export interface JobOfferCard {
  id: Uuid;
  title: string;
  contract_type: ContractType;
  contract_type_label: string;
  organization: RecruitmentOrganization;
  city: NamedRef | null;
  deadline: string;
  status: JobStatus;
  is_open: boolean;
  published_at: string | null;
}
export interface JobApplicationForm {
  cv_max_mb: number;
  message_max_length: number;
  consent_version: string;
  consent_text: string;
  screening_version?: number;
  screening_answer_max_length?: number;
}
/** Questions de présélection (ECA-09-S2). Aucune « bonne réponse », note ni question éliminatoire. */
export type ScreeningKind = "YES_NO" | "SINGLE_CHOICE" | "SHORT_TEXT";
export interface ScreeningQuestion {
  id: Uuid;
  kind: ScreeningKind;
  text: string;
  required: boolean;
  /** Vide hors choix unique. */
  options: string[];
}
export interface ScreeningQuestionBody {
  /** Absent pour une nouvelle question : le serveur l'attribue. */
  id?: Uuid;
  kind: ScreeningKind;
  text: string;
  required: boolean;
  options?: string[];
}
/** Réglages du formulaire d'offre (`GET jobs/organizations/<org_id>/offer-form/`). */
export interface JobOfferFormSettings {
  screening: {
    enabled: boolean;
    max_questions: number;
    question_max_length: number;
    max_options: number;
    option_max_length: number;
    guidance_text: string;
  };
}
export interface JobOfferDetail extends JobOfferCard {
  description: string;
  requirements_essential: string;
  requirements_preferred: string;
  salary_text: string;
  application_form: JobApplicationForm;
  /** Facultatif : une réponse déjà en cache peut ne pas le porter. Vide si l'interrupteur est fermé. */
  screening_questions?: ScreeningQuestion[];
}
export interface ManagedJobOffer extends JobOfferDetail {
  applications_count: number;
  /** Une candidature existe, même retirée : les questions sont figées. */
  questions_locked?: boolean;
  created_at: string;
  updated_at: string;
}
export interface JobOfferBody {
  title?: string;
  contract_type?: ContractType;
  description?: string;
  deadline?: string;
  city_id?: Uuid | null;
  requirements_essential?: string;
  requirements_preferred?: string;
  salary_text?: string;
  status?: JobStatus;
  /** Absent : inchangé. `[]` : retire toutes les questions. */
  screening_questions?: ScreeningQuestionBody[];
}
export interface JobFilters {
  search?: string;
  contract_type?: ContractType | "";
  city_id?: Uuid | "";
  organization_id?: Uuid | "";
  /** Filtre par organisation émettrice (DEMO-3) ; `organization_id` reste accepté. */
  organization?: Uuid | "";
}
/** Ma candidature (jamais de téléphone ni d'e-mail). */
export interface MyJobApplication {
  id: Uuid;
  offer: { id: Uuid; title: string; organization: RecruitmentOrganization; deadline: string; is_open: boolean };
  status: ApplicationStatus;
  status_label: string;
  message: string;
  created_at: string;
  status_changed_at: string | null;
  cv_url: string | null;
}
/** Candidature vue par l'organisation : le nom du candidat seulement. */
export interface OrgJobApplication {
  id: Uuid;
  candidate_name: string;
  message: string;
  status: ApplicationStatus;
  status_label: string;
  created_at: string;
  status_changed_at: string | null;
  cv_url: string | null;
}

export type TenderStatus = "PUBLISHED" | "CLOSED" | "AWARDED" | "CANCELLED";
export type SubmissionMode = "ONLINE" | "OFFLINE";
export interface TenderCard {
  id: Uuid;
  reference: string;
  title: string;
  organization: RecruitmentOrganization;
  category: NamedRef | null;
  city: NamedRef | null;
  closes_at: string;
  status: TenderStatus;
  is_open: boolean;
  submission_mode: SubmissionMode;
  published_at: string | null;
}
export interface TenderDetail extends TenderCard {
  description: string;
  conditions: string;
  offline_instructions: string;
  awarded_to: string | null;
  submission_form: { document_max_mb: number; note_max_length: number; currencies: Currency[] };
}
export interface ManagedTender extends TenderDetail {
  submissions_count: number;
  sealed: boolean;
  opened_at: string | null;
  created_at: string;
}
export interface TenderBody {
  reference?: string;
  title?: string;
  description?: string;
  closes_at?: string;
  category_id?: Uuid | null;
  city_id?: Uuid | null;
  conditions?: string;
  submission_mode?: SubmissionMode;
  offline_instructions?: string;
}
export interface TenderFilters {
  search?: string;
  category_id?: Uuid | "";
  city_id?: Uuid | "";
  include_closed?: "true" | "";
  /** Filtre par organisation émettrice (DEMO-3). */
  organization?: Uuid | "";
}
/** Accusé de réception d'une soumission (au nom du soumissionnaire). */
export interface TenderSubmission {
  id: Uuid;
  receipt_reference: string;
  tender: { id: Uuid; reference: string; title: string; organization: RecruitmentOrganization; closes_at: string; status: TenderStatus };
  /** `null` si la soumission est illisible (`unreadable`). */
  amount: string | null;
  currency: Currency | null;
  note: string | null;
  submitted_at: string;
  document_sha256: string;
  document_url: string;
  is_awarded: boolean;
  /** ECA-02 : contenu chiffré illisible ; `amount`, `currency` et `note` valent alors `null`. La cause n'est jamais donnée. */
  unreadable: boolean;
}
export interface TenderSubmissionBody {
  amount: string;
  currency: Currency;
  document: File;
  note?: string;
}
/** Soumission lue par l'émetteur, après la clôture seulement. */
export interface OpenedSubmission {
  id: Uuid;
  receipt_reference: string;
  bidder: { context_type: ContextType; context_id: Uuid; name: string };
  /** `null` si la soumission est illisible (`unreadable`). */
  amount: string | null;
  currency: Currency | null;
  note: string | null;
  submitted_at: string;
  document_sha256: string;
  document_url: string;
  is_awarded: boolean;
  /** ECA-02 : contenu chiffré illisible ; `amount`, `currency` et `note` valent alors `null`. La cause n'est jamais donnée. */
  unreadable: boolean;
}

// --- Statistiques de visibilité (DEMO-G, docs/specs/DEMO-G-contrat-api.md) ---

export type StatsDays = 7 | 30 | 90;

export interface StatsPeriod {
    days: number;
    from: string;
    to: string;
}

export interface StatsComparison {
    current: number;
    previous: number;
    /** `null` si la période précédente vaut 0. */
    change_percent: number | null;
}

export interface SponsoredStatsPromotion {
    id: Uuid;
    status: PromotionStatus;
    target_type: PromotionTargetType;
    target_id: Uuid;
    starts_at: string;
    ends_at: string;
    impressions: number;
    clicks: number;
}

/** Bloc « Sponsorisé » : affiché à part, jamais additionné aux statistiques organiques. */
export interface SponsoredStatsBlock {
    label: string;
    series: { date: string; impressions: number; clicks: number }[];
    totals: { impressions: StatsComparison; clicks: StatsComparison };
    promotions: SponsoredStatsPromotion[];
}

export interface StatsOrganicPoint {
    date: string;
    views: number;
    contacts: number;
    shares: number;
    favorites: number;
    /** Absent pour un contexte personnel. */
    new_followers?: number;
}

export interface StatsOrganicTotals {
    views: StatsComparison;
    contacts: StatsComparison;
    shares: StatsComparison;
    favorites: StatsComparison;
    new_followers?: StatsComparison;
}

export interface CsvExportInfo {
    allowed: boolean;
}

export interface OfferStats {
    scope: "offer";
    id: Uuid;
    name: string;
    period: StatsPeriod;
    previous_period: StatsPeriod;
    series: StatsOrganicPoint[];
    totals: StatsOrganicTotals;
    sponsored: SponsoredStatsBlock;
    csv_export: CsvExportInfo;
}

export interface ContextStats {
    scope: "context";
    context: { type: ContextType; id: Uuid };
    name: string;
    period: StatsPeriod;
    previous_period: StatsPeriod;
    series: StatsOrganicPoint[];
    totals: StatsOrganicTotals;
    followers_total: number | null;
    top_offers: { id: Uuid; title: string; views: number; contacts: number }[];
    sponsored: SponsoredStatsBlock;
    csv_export: CsvExportInfo;
}

export interface PromotionStats {
    scope: "promotion";
    id: Uuid;
    label: string;
    status: PromotionStatus;
    target: { type: PromotionTargetType; id: Uuid; name: string };
    starts_at: string | null;
    ends_at: string | null;
    /** `null` pour une promotion jamais démarrée. */
    period: StatsPeriod | null;
    previous_period: StatsPeriod | null;
    series: { date: string; impressions: number; clicks: number }[];
    totals: { impressions: number; clicks: number; click_rate_percent: number | null };
    target_activity: StatsOrganicTotals | null;
    csv_export: CsvExportInfo;
}

// --- Campagnes ONG, dons et abonnements aux services (DEMO-H) ---

export type CampaignStatus = "DRAFT" | "ACTIVE" | "CLOSED" | "SUSPENDED";
export type DonationStatus = "PENDING_PAYMENT" | "CONFIRMED" | "CANCELLED" | "REFUNDED";

export interface CampaignOrganization {
    id: Uuid;
    display_name: string;
    photo: string | null;
}

export interface CampaignCard {
    id: Uuid;
    title: string;
    status: CampaignStatus;
    image: string | null;
    organization: CampaignOrganization;
    goal_amount: string;
    currency: Currency;
    collected_amount: string;
    donations_count: number;
    /** Entier non plafonné : le front plafonne la jauge. */
    progress_percent: number;
    starts_at: string | null;
    ends_at: string;
    donations_open: boolean;
}

export type DonationClosedReason = "campaign_not_active" | "not_started" | "ended" | "campaign_paused" | "donations_disabled";

export interface CampaignDetail extends CampaignCard {
    description: string;
    funds_use: string;
    closed_at: string | null;
    donation: {
        open: boolean;
        closed_reason: DonationClosedReason | null;
        min_amount: string;
        max_amount: string;
        suggested_amounts: string[];
    };
}

export interface ManagedCampaign extends CampaignDetail {
    donations_enabled: boolean;
    status_reason: string;
    published_at: string | null;
    suspended_at: string | null;
    pending_donations: number;
    anonymous_donations_count: number;
}

export interface Donation {
    id: Uuid;
    status: DonationStatus;
    status_reason: string;
    campaign: { id: Uuid; title: string; status: CampaignStatus; organization: { id: Uuid; display_name: string } };
    amount: string;
    currency: Currency;
    anonymous: boolean;
    message: string;
    created_at: string;
    confirmed_at: string | null;
    payment: Payment | null;
}

/** Corps d'un don : le montant libre est le seul montant jamais accepté du client. */
export interface DonationBody {
    amount: string;
    currency: Currency;
    anonymous: boolean;
    message?: string;
    payment: PaymentInput;
}

/** Don vu par l'ONG : `donor` vaut `null` pour un don anonyme (règle 10). */
export interface ManagedDonation {
    id: Uuid;
    status: DonationStatus;
    amount: string;
    currency: Currency;
    anonymous: boolean;
    donor: { display_name: string } | null;
    message: string;
    confirmed_at: string | null;
}

export interface CampaignFormValues {
    title: string;
    description: string;
    funds_use: string;
    goal_amount: string;
    currency: Currency;
    starts_at: string | null;
    ends_at: string;
    donations_enabled: boolean;
    image: File | null;
}

export type SubscriptionPeriod = "MONTHLY" | "QUARTERLY" | "ANNUAL";
export type SubscriptionStatus = "PENDING_PAYMENT" | "ACTIVE" | "PAST_DUE" | "EXPIRED" | "CANCELLED";
export type SubscriptionChargeStatus = "PENDING_PAYMENT" | "PAID" | "CANCELLED" | "REFUNDED";

export interface ServiceOwner {
    type: "ORGANIZATION" | "PROVIDER";
    id: Uuid;
    display_name: string;
    photo: string | null;
}

/** Formule d'abonnement d'un prestataire ou d'une organisation (distincte des plans de capacités de la plateforme). */
export interface ServicePlan {
    id: Uuid;
    name: string;
    description: string;
    price: string;
    currency: Currency;
    period: SubscriptionPeriod;
    is_active: boolean;
    owner: ServiceOwner;
}

export interface ManagedServicePlan extends ServicePlan {
    created_at: string;
    locked: boolean;
    active_subscribers: number;
    subscribers_count: number;
}

export interface ServicePlanBody {
    name: string;
    description: string;
    price: string;
    currency: Currency;
    period: SubscriptionPeriod;
}

export interface SubscriptionCharge {
    id: Uuid;
    sequence: number;
    status: SubscriptionChargeStatus;
    amount: string;
    currency: Currency;
    period_start: string | null;
    period_end: string | null;
    paid_at: string | null;
    payment: Payment | null;
}

export interface ServiceSubscription {
    id: Uuid;
    status: SubscriptionStatus;
    status_reason: string;
    plan: { id: Uuid; name: string; owner: ServiceOwner };
    price: string;
    currency: Currency;
    period: SubscriptionPeriod;
    current_period_start: string | null;
    current_period_end: string | null;
    has_access: boolean;
    renewal_open_from: string | null;
    can_renew: boolean;
    can_cancel: boolean;
    cancelled_at: string | null;
    created_at: string;
    charges: SubscriptionCharge[];
}

/** Abonné vu par le prestataire : nom d'affichage seulement, jamais e-mail ni téléphone (règle 10). */
export interface ManagedSubscriber {
    id: Uuid;
    status: SubscriptionStatus;
    subscriber: { display_name: string };
    current_period_end: string | null;
    since: string;
}

export interface SubscriptionPaymentBody {
    payment: PaymentInput;
}

// --- Localisation (L1-10) ---

export interface GeoConsent {
    granted: boolean;
    granted_at: string | null;
}

export type GeoTargetKind = "offer" | "organization";

/** `GET geo/provenance/<kind>/<id>/` : zones sous le seuil omises, `hidden_zones` n'est qu'un nombre de zones. */
export interface GeoProvenance {
    min_count: number;
    communes: { commune_id: Uuid; count: number }[];
    cities: { city_id: Uuid; count: number }[];
    hidden_zones: number;
}

// --- Web Push et préférences de notification (L1-08) ---
export type PushNotificationType = "COMMENT" | "CONTACT" | "EXCHANGE" | "MESSAGE" | "EXPIRATION" | "SYSTEM";
export interface VapidKey {
  public_key: string;
  enabled: boolean;
}
export interface PushDevice {
  id: string;
  endpoint: string;
  user_agent: string;
  last_used_at: string | null;
  created_at: string;
}
export interface NotificationPreference {
  notification_type: PushNotificationType;
  push_enabled: boolean;
  mail_enabled: boolean;
}
export interface NotificationPreferences {
  preferences: NotificationPreference[];
  digest_enabled: boolean;
}
export interface NotificationPreferencesPatch {
  preferences?: Array<{ notification_type: PushNotificationType; push_enabled?: boolean; mail_enabled?: boolean }>;
  digest_enabled?: boolean;
}

// --- Diffusion sur Facebook (L2-10) ---
export type SocialContentType = "EVENT" | "CAMPAIGN" | "JOB";
export type SocialPostStatus = "PENDING" | "SENT" | "FAILED";
export interface SocialOptions {
    publish_events: boolean;
    publish_campaigns: boolean;
    publish_jobs: boolean;
}
export interface SocialConnection {
    connected: boolean;
    status: "ACTIVE" | "DISCONNECTED" | "NONE";
    page: { id: string; name: string } | null;
    options: SocialOptions;
    connected_at?: string | null;
    disconnected_at?: string | null;
}
export interface SocialConnectBody extends Partial<SocialOptions> {
    page_id: string;
    page_name: string;
    /** Écrit seulement : jamais renvoyé par le serveur. */
    access_token: string;
}
export interface SocialPost {
    id: Uuid;
    content_type: SocialContentType;
    content_id: Uuid;
    sponsored: boolean;
    status: SocialPostStatus;
    attempts: number;
    error: string;
    external_id: string;
    message: string;
    sent_at: string | null;
    next_attempt_at: string | null;
    created_at: string;
}

// --- Back-office (L1-15, contrat docs/specs/L1-15-contrat-api.md) ---

export interface StepUpStatus {
  active: boolean;
  valid_until: string | null;
  validity_minutes: number;
}

export interface FeatureSwitch {
  key: string;
  label: string;
  enabled: boolean;
}

export type FinanceGroupBy = "day" | "month";
export type FinanceExportKind = "payments" | "refunds" | "cases";

export interface FinanceReceiptByPurpose {
  purpose_type: string;
  currency: Currency;
  count: number;
  item_amount: string;
  provider_fee: string;
  total_amount: string;
}

export interface FinanceSeriesPoint {
  period: string;
  currency: Currency;
  count: number;
  total_amount: string;
}

export interface FinanceDashboard {
  period: { from: string; to: string; group_by?: FinanceGroupBy };
  receipts_by_purpose: FinanceReceiptByPurpose[];
  receipts_series: FinanceSeriesPoint[];
  payment_statuses: Record<string, number>;
  refund_statuses: Record<string, { count: number; by_currency?: Record<string, string | number> }>;
  reconciliation: {
    payments_to_reconcile: number;
    open_cases_by_type: Record<string, number>;
    open_cases_total: number;
    webhook_outcomes?: Record<string, number>;
    last_runs?: unknown;
  };
}

// Aide et support (L1-21, contrat docs/specs/L1-21-contrat-api.md)
export type SupportTicketCategory = "ACCOUNT" | "ORGANIZATION" | "VERIFICATION" | "PAYMENT" | "TECHNICAL" | "OTHER";
export type SupportTicketStatus = "OPEN" | "IN_PROGRESS" | "RESOLVED" | "CLOSED";

export interface SupportConfig {
    ticket_categories: { code: SupportTicketCategory; label: string }[];
    safety_notice: string;
    message_max_length: number;
}

export interface HelpCategory {
    slug: string;
    name: string;
    article_count: number;
}

export interface HelpArticleSummary {
    slug: string;
    title: string;
    summary: string;
    is_faq: boolean;
    category: { slug: string; name: string };
}

export interface HelpArticleDetail extends HelpArticleSummary {
    body: string;
    updated_at: string;
}

export interface SupportMessage {
    id: Uuid;
    from_staff: boolean;
    body: string;
    created_at: string;
}

export interface SupportTicketSummary {
    id: Uuid;
    reference: string;
    subject: string;
    category: SupportTicketCategory;
    status: SupportTicketStatus;
    last_activity_at: string;
    created_at: string;
}

export interface SupportTicket extends SupportTicketSummary {
    context?: string;
    error_reference?: string;
    messages: SupportMessage[];
    /** Visiteur seulement, à la création : affiché une seule fois. */
    access_token?: string;
}

export interface SupportTicketInput {
    subject: string;
    category: SupportTicketCategory;
    body: string;
    context?: string;
    error_reference?: string;
    email?: string;
}

/** `GET accounts/me/account-deletion-blockers/` (L1-01k, ADR 0008). */
export interface AccountDeletionBlockers {
  organizations: {
    organization_id: Uuid;
    name: string;
    status: "ACTIVE" | "SUSPENDED";
    other_members_count: number;
    suggested_action: "transfer_ownership" | "archive" | "wait_for_unsuspension";
  }[];
  has_other_blocker: boolean;
}

// --- Textes légaux et acceptation versionnée (ECA-04) ---

/** Documents légaux publiés : `GET accounts/legal/<kind>/`. */
export type LegalKind = "cgu" | "confidentialite";

/** Versions en vigueur : `GET accounts/legal/` (public). */
export type LegalVersions = Record<LegalKind, string>;

/** Texte d'un document : `body` est du Markdown brut, rendu sans HTML (SafeMarkdown). */
export interface LegalDocument {
  kind: LegalKind;
  version: string;
  body: string;
}

export interface LegalAcceptance {
  document: LegalKind;
  version: string;
  accepted_at: string;
}

/** `GET accounts/me/legal/` (connecté). */
export interface MyLegalStatus {
  acceptances: LegalAcceptance[];
  current: LegalVersions;
  up_to_date: boolean;
}

// --- Réacceptation et anciennes versions des textes légaux (ECA-04b) ---

/** `GET accounts/legal/<kind>/?version=<v>` : `is_current` vaut false pour une version archivée (404 si la version est inconnue). */
export interface LegalDocumentVersion extends LegalDocument {
  /** Absent d'une lecture sans `?version=` sur un serveur antérieur : le document est alors celui en vigueur. */
  is_current?: boolean;
}

/** `GET accounts/legal/<kind>/versions/` (public) : de la plus récente à la plus ancienne. */
export interface LegalVersionHistory {
  kind: LegalKind;
  current: string;
  versions: string[];
}

/** Corps de `POST accounts/me/legal/` : versions prises dans `MyLegalStatus.current`. Réponse : `MyLegalStatus`. */
export interface LegalAcceptanceBody {
  accepted_terms_version: string;
  accepted_privacy_version: string;
}

// --- Accueil agrégé : GET /api/v1/home/ (PERF-1b) ---

export type HomeBlockName = "categories" | "cities" | "posts" | "events" | "campaigns" | "jobs";

export interface HomeBlock<T> {
    status: "ok" | "error";
    count: number;
    results: T[];
    /** `block_unavailable` quand le bloc a échoué ; les autres blocs restent valides. */
    code?: string;
}

export interface HomeResponse {
    generated_at: string;
    blocks: {
        categories?: HomeBlock<Category>;
        cities?: HomeBlock<City>;
        posts?: HomeBlock<Post>;
        events?: HomeBlock<EventCard>;
        campaigns?: HomeBlock<CampaignCard>;
        jobs?: HomeBlock<JobOfferCard>;
    };
}

// --- Catégories d'événements (ECA-06-S1) ---

/** Catégorie portée par un événement ; peut avoir été désactivée depuis. */
export interface EventCategoryRef {
  id: Uuid;
  name: string;
  slug: string;
}

/** `GET events/categories/` (public) : catégories actives, dans l'ordre réglé au back-office. */
export interface EventCategory extends EventCategoryRef {
  description: string;
}
