import { API_URL } from "@/config/env";

/** Lien à partager : l'URL canonique du serveur, sinon le chemin canonique sur l'origine courante. */
export function shareUrl(canonicalUrl: string | null | undefined, canonicalPath: string): string {
  if (canonicalUrl && /^https?:\/\//i.test(canonicalUrl)) return canonicalUrl;
  return new URL(canonicalPath, window.location.origin).toString();
}

export type ShareKind = "offer" | "event" | "job" | "campaign";

/**
 * Lien d'aperçu serveur (Open Graph, L1-12-OG) : `<API>/share/<kind>/<id>/`, ou `share/seller/<type>/<id>/` pour un
 * vendeur (`kind` = "seller", `id` = `<type>/<id>`). Les robots (WhatsApp, Facebook) lisent cette page, les humains
 * sont redirigés vers le front. Repli sur `fallbackUrl` si l'origine de l'API n'est pas absolue (proxy de dev).
 */
export function serverShareUrl(
  kind: ShareKind | "seller",
  id: string,
  fallbackUrl: string,
  apiUrl: string = API_URL,
): string {
  if (!/^https?:\/\//i.test(apiUrl)) return fallbackUrl;
  const base = apiUrl.endsWith("/") ? apiUrl : `${apiUrl}/`;
  return `${base}share/${kind}/${id}/`;
}

/** Lien d'aperçu serveur d'un vendeur public. */
export function serverSellerShareUrl(type: string, id: string, fallbackUrl: string, apiUrl: string = API_URL): string {
  return serverShareUrl("seller", `${type.toLowerCase()}/${id}`, fallbackUrl, apiUrl);
}

export type ShareNetwork = "whatsapp" | "facebook" | "x" | "linkedin";

/** Liens de partage des réseaux : de simples URL, aucun script tiers chargé, aucun numéro de téléphone (règle 10). */
export function shareTargets(url: string, text: string): { network: ShareNetwork; href: string }[] {
  const link = encodeURIComponent(url);
  return [
    { network: "whatsapp", href: `https://api.whatsapp.com/send?text=${encodeURIComponent(`${text} ${url}`)}` },
    { network: "facebook", href: `https://www.facebook.com/sharer/sharer.php?u=${link}` },
    { network: "x", href: `https://twitter.com/intent/tweet?url=${link}&text=${encodeURIComponent(text)}` },
    // LinkedIn n'accepte que l'adresse : le titre et l'image viennent de l'Open Graph de la page
    { network: "linkedin", href: `https://www.linkedin.com/sharing/share-offsite/?url=${link}` },
  ];
}
