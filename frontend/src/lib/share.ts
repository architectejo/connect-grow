/** Lien à partager : l'URL canonique du serveur, sinon le chemin canonique sur l'origine courante. */
export function shareUrl(canonicalUrl: string | null | undefined, canonicalPath: string): string {
  if (canonicalUrl && /^https?:\/\//i.test(canonicalUrl)) return canonicalUrl;
  return new URL(canonicalPath, window.location.origin).toString();
}

export type ShareNetwork = "whatsapp" | "facebook" | "x";

/** Liens de partage des réseaux : de simples URL, aucun script tiers chargé, aucun numéro de téléphone (règle 10). */
export function shareTargets(url: string, text: string): { network: ShareNetwork; href: string }[] {
  const link = encodeURIComponent(url);
  return [
    { network: "whatsapp", href: `https://api.whatsapp.com/send?text=${encodeURIComponent(`${text} ${url}`)}` },
    { network: "facebook", href: `https://www.facebook.com/sharer/sharer.php?u=${link}` },
    { network: "x", href: `https://twitter.com/intent/tweet?url=${link}&text=${encodeURIComponent(text)}` },
  ];
}
