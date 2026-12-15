// Préchargement d'une page au survol, au focus clavier ou au toucher d'un lien : le fichier JavaScript de la page
// est déjà en route quand l'utilisateur clique (réseau 3G, CDC 4.1). Les imports dynamiques sont dédoublonnés par Vite.
type Loader = () => Promise<unknown>;

const ROUTES: [RegExp, Loader][] = [
  [/^\/marketplace\/?$/, () => import("@/pages/Marketplace")],
  [/^\/post\/[^/]+\/?$/, () => import("@/pages/PostDetail")],
  [/^\/businesses\/?$/, () => import("@/pages/Businesses")],
  [/^\/events\/?$/, () => import("@/pages/Events")],
  [/^\/jobs\/?$/, () => import("@/pages/Jobs")],
  [/^\/tenders\/?$/, () => import("@/pages/Tenders")],
  [/^\/campaigns\/?$/, () => import("@/pages/Campaigns")],
  [/^\/subscriptions\/?$/, () => import("@/pages/Subscriptions")],
  [/^\/plans\/?$/, () => import("@/pages/Plans")],
  [/^\/favorites\/?$/, () => import("@/pages/Favorites")],
  [/^\/dashboard\/?$/, () => import("@/pages/Dashboard")],
  [/^\/messages\/?$/, () => import("@/pages/Messages")],
  [/^\/notifications\/?$/, () => import("@/pages/Notifications")],
  [/^\/login\/?$/, () => import("@/pages/Login")],
  [/^\/register\/?$/, () => import("@/pages/Register")],
  [/^\/aide\/?$/, () => import("@/pages/Help")],
  [/^\/seller\/[^/]+\/[^/]+\/?$/, () => import("@/pages/SellerRoute")],
];

/** Chargeur de la page qui correspond à un chemin interne, ou `undefined` (page inconnue, ou déjà dans le paquet initial). */
export function routeLoaderFor(pathname: string): Loader | undefined {
  return ROUTES.find(([pattern]) => pattern.test(pathname))?.[1];
}

const requested = new Set<string>();

/** Précharge la page d'un lien interne ; sans effet pour un lien externe, un ancrage ou une page déjà demandée. */
export function prefetchRouteForHref(href: string | null | undefined, origin: string = window.location.origin): void {
  if (!href) return;
  let url: URL;
  try {
    url = new URL(href, origin);
  } catch {
    return;
  }
  if (url.origin !== origin || requested.has(url.pathname)) return;
  const load = routeLoaderFor(url.pathname);
  if (!load) return;
  requested.add(url.pathname);
  load().catch(() => requested.delete(url.pathname)); // échec réseau : un nouveau survol pourra réessayer
}

/** Écoute les liens de toute l'application. Retourne la fonction de désinscription. */
export function installLinkPrefetch(): () => void {
  const connection = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection;
  if (connection?.saveData) return () => undefined; // économie de données demandée
  const handler = (event: Event) => {
    const anchor = (event.target as Element | null)?.closest?.("a[href]");
    if (anchor) prefetchRouteForHref(anchor.getAttribute("href"));
  };
  const events = ["pointerover", "touchstart", "focusin"] as const;
  events.forEach((name) => document.addEventListener(name, handler, { passive: true }));
  return () => events.forEach((name) => document.removeEventListener(name, handler));
}
