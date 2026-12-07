import { useEffect } from "react";
import { useTranslation } from "react-i18next";

export interface PageMeta {
  title: string;
  description?: string | null;
  image?: string | null;
  url?: string;
  siteName?: string;
  locale?: string;
}

/** Pose une balise de l'en-tête et renvoie de quoi la remettre en l'état. */
function setTag(selector: string, create: () => Element, attribute: string, value: string): () => void {
  const existing = document.head.querySelector(selector);
  const element = existing ?? document.head.appendChild(create());
  const previous = existing?.getAttribute(attribute) ?? null;
  element.setAttribute(attribute, value);
  return () => {
    if (!existing) element.remove();
    else if (previous !== null) element.setAttribute(attribute, previous);
  };
}

function setMeta(key: "name" | "property", name: string, content: string) {
  return setTag(
    `meta[${key}="${name}"]`,
    () => {
      const meta = document.createElement("meta");
      meta.setAttribute(key, name);
      return meta;
    },
    "content",
    content,
  );
}

/**
 * Titre de l'onglet, balises Open Graph et lien canonique de la page affichée, restaurés en la quittant.
 * Limite : les robots des réseaux sociaux n'exécutent pas le JavaScript ; leurs aperçus demandent un rendu serveur.
 */
export function usePageMeta(meta: PageMeta | undefined) {
  const { t } = useTranslation();
  const { title, description, image, url, siteName, locale } = meta ?? {};

  useEffect(() => {
    if (!title) return;
    const previousTitle = document.title;
    document.title = t("share.pageTitle", { title });
    const restore = [setMeta("property", "og:title", title), setMeta("name", "twitter:title", title), setMeta("property", "og:type", "website")];
    if (description) {
      restore.push(
        setMeta("name", "description", description),
        setMeta("property", "og:description", description),
        setMeta("name", "twitter:description", description),
      );
    }
    if (image) restore.push(setMeta("property", "og:image", image), setMeta("name", "twitter:image", image));
    if (siteName) restore.push(setMeta("property", "og:site_name", siteName));
    if (locale) restore.push(setMeta("property", "og:locale", locale));
    if (url) {
      restore.push(
        setMeta("property", "og:url", url),
        setTag(
          'link[rel="canonical"]',
          () => {
            const link = document.createElement("link");
            link.setAttribute("rel", "canonical");
            return link;
          },
          "href",
          url,
        ),
      );
    }
    return () => {
      document.title = previousTitle;
      restore.reverse().forEach((undo) => undo());
    };
  }, [title, description, image, url, siteName, locale, t]);
}
