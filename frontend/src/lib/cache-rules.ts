/**
 * Règle de mise en cache PWA « api-annonces-v2 » : lectures publiques uniquement.
 *
 * IMPORTANT : vite-plugin-pwa (Workbox generateSW) sérialise cette fonction dans le service worker
 * via toString(). Elle doit donc rester autonome : aucune référence à un import, une constante
 * ou une fonction extérieure.
 */
export function isCacheableApiContent({ url, request }: { url: URL; request: Request }): boolean {
  if (request.method !== "GET") return false;
  if (request.headers.has("Authorization")) return false;
  if (url.searchParams.has("my_posts")) return false;
  if (/\/posts\/(trash|mine)\//.test(url.pathname)) return false;
  // Données personnelles : pièces KYC, messages, contacts, avis, notifications (jamais en cache)
  if (/\/(accounts\/kyc|interactions)\//.test(url.pathname)) return false;
  // Espace d'une organisation (internal, kyc, verification, limits, archive, leave), prestataire et profils : privés
  // Échange d'invitation (`organization-invitations/preview|accept|decline`, jeton dans le corps) : jamais en cache
  if (/\/accounts\/(organizations\/[^/]+|organization-invitations|provider|contexts)(\/|$)/.test(url.pathname)) return false;
  // Lectures publiques : offres, profils publics de vendeurs, liste (seule) des organisations
  return (
    /\/api\/v1\/marketplace\/(posts|sellers)\//.test(url.pathname) || /\/api\/v1\/accounts\/organizations\/$/.test(url.pathname)
  );
}

/**
 * Routes qui portent ou listent des numéros de contact (ADR 0005 §5.4 et §5.5) : toujours réseau seul
 * (stratégie NetworkOnly). Workbox n'enregistre cette règle que pour les requêtes GET (méthode par défaut) :
 * le POST de révélation n'est jamais intercepté ni mis en cache par le service worker, il part directement au réseau.
 * Même contrainte d'autonomie que ci-dessus.
 */
export function isContactRevealRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?interactions\/contacts\/(reveal|reveals\/received)\/?$/.test(url.pathname);
}

/**
 * Liste des profils du compte (`accounts/contexts/`) : rôles et capacités, jamais mis en cache hors ligne
 * (le serveur répond déjà `Cache-Control: private, no-store`). Réseau seul. Même contrainte d'autonomie que ci-dessus.
 */
export function isContextsRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?accounts\/contexts\/?$/.test(url.pathname);
}

/**
 * Espace privé d'une organisation et profil prestataire : `organizations/<id>/…` (internal, kyc, verification, archive,
 * leave, limits, members, invitations), `organization-invitations/…` (aperçu, acceptation, refus : jeton dans le corps), `provider/…` et `kyc/…`. Rôles, NIF, état des pièces : jamais en cache hors ligne (réseau seul).
 * La liste PUBLIQUE `organizations/` n'en fait pas partie. Même contrainte d'autonomie que ci-dessus.
 */
export function isSensitiveIdentityRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?accounts\/(organizations\/[^/]+|organization-invitations|provider|kyc)(\/|$)/.test(url.pathname);
}

/**
 * Billetterie (DEMO-D) : commandes, billets (porteurs du jeton du QR), espace organisateur (bilan, contrôle d'entrée)
 * et « Mes contrôles » (ECA-06-S4).
 * Toujours réseau seul, jamais en cache hors ligne (règle 10). Même contrainte d'autonomie que ci-dessus.
 */
export function isTicketingPrivateRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?events\/(orders|tickets|manage|my-check-ins)(\/|$)/.test(url.pathname);
}

/**
 * Candidatures et appels d'offres (DEMO-E) : mes candidatures, CV (`jobs/applications/…`), espace d'une organisation
 * (`jobs/organizations/…`, `tenders/organizations/…`), soumissions et documents (`tenders/submissions/…`,
 * `tenders/<id>/my-submission/`). Jamais en cache hors ligne : CV, documents et noms de candidats sont des données
 * personnelles (règle 10). Les offres et appels PUBLICS n'en font pas partie. Même contrainte d'autonomie que ci-dessus.
 */
export function isRecruitmentPrivateRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?(jobs\/(applications|organizations|offers\/[^/]+\/(my-application|apply))|tenders\/(organizations|submissions|[^/]+\/(my-submission|submissions)))(\/|$)/.test(
    url.pathname,
  );
}

/**
 * Statistiques de visibilité et export CSV (DEMO-G) : `stats/context|offers|promotions/…`. Réseau seul, jamais en cache
 * hors ligne (le serveur répond `Cache-Control: private, no-store`). Même contrainte d'autonomie que ci-dessus.
 */
export function isStatsRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?stats\//.test(url.pathname);
}

/**
 * Campagnes ONG, dons et abonnements aux services (DEMO-H) : mes dons, espace de l'ONG (dons reçus), personnel, mes abonnements
 * (périodes, reçus) et espace du prestataire (abonnés). Réseau seul, jamais en cache hors ligne (règle 10).
 * Les campagnes et formules PUBLIQUES n'en font pas partie. Même contrainte d'autonomie que ci-dessus.
 */
export function isGivingPrivateRequest({ url }: { url: URL }): boolean {
  return /\/api\/(v\d+\/)?(campaigns\/(donations|manage|staff)|subscriptions\/(mine|manage))(\/|$)/.test(url.pathname);
}
