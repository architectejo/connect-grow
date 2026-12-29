import { fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import { usePageMeta } from "@/hooks/use-page-meta";
import { serverShareUrl } from "@/lib/share";
import { ShareMenu } from "./ShareMenu";

const URL = "https://site.test/post/1";

afterEach(() => {
  Reflect.deleteProperty(navigator, "share");
  Reflect.deleteProperty(navigator, "clipboard");
});

const open = () => {
  render(<ShareMenu url={URL} title="Vélo" label="Partager l'annonce" />);
  fireEvent.click(screen.getByRole("button", { name: "Partager l'annonce" }));
};

// Machine de développement lente : le premier rendu du fichier peut dépasser 5 s
vi.setConfig({ testTimeout: 60_000 });

describe("Partage", () => {
  it("propose la copie et les réseaux ; le partage natif seulement s'il existe", () => {
    open();
    expect(screen.queryByRole("button", { name: "Partager avec une application" })).not.toBeInTheDocument();
    for (const network of ["WhatsApp", "Facebook", "X", "LinkedIn"]) {
      const link = screen.getByRole("link", { name: `${network} (nouvel onglet)` });
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
  });

  it("LinkedIn reçoit un lien de partage standard, avec la seule adresse encodée", () => {
    open();
    expect(screen.getByRole("link", { name: "LinkedIn (nouvel onglet)" })).toHaveAttribute(
      "href",
      `https://www.linkedin.com/sharing/share-offsite/?url=${encodeURIComponent(URL)}`,
    );
  });

  it("copie le lien canonique", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    open();
    fireEvent.click(screen.getByRole("button", { name: "Copier le lien" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(URL));
  });

  it("utilise le partage natif de l'appareil", async () => {
    const share = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    open();
    fireEvent.click(screen.getByRole("button", { name: "Partager avec une application" }));
    await waitFor(() => expect(share).toHaveBeenCalledWith({ title: "Vélo", text: "Vélo", url: URL }));
  });
});

describe("Lien d'aperçu serveur", () => {
  it("copie l'URL share et la donne à WhatsApp", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const share = serverShareUrl("offer", "uuid-1", URL, "https://api.example.cd/api/v1/");
    render(<ShareMenu url={share} title="Vélo" label="Partager l'annonce" />);
    fireEvent.click(screen.getByRole("button", { name: "Partager l'annonce" }));
    expect(screen.getByRole("link", { name: "WhatsApp (nouvel onglet)" }).getAttribute("href")).toContain(
      encodeURIComponent("share/offer/uuid-1/"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Copier le lien" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("https://api.example.cd/api/v1/share/offer/uuid-1/"));
  });
});

describe("Titre et balises de la page", () => {
  it("pose le titre, l'Open Graph et le lien canonique, puis les retire en quittant la page", () => {
    document.title = "Connecte+";
    const content = (name: string) => document.head.querySelector(`meta[property="${name}"]`)?.getAttribute("content");
    const { unmount } = renderHook(() => usePageMeta({ title: "Vélo", description: "Très bon état", url: URL }));
    expect(document.title).toBe("Vélo | Connecte+");
    expect(content("og:title")).toBe("Vélo");
    expect(content("og:description")).toBe("Très bon état");
    expect(content("og:url")).toBe(URL);
    expect(document.head.querySelector('link[rel="canonical"]')).toHaveAttribute("href", URL);
    unmount();
    expect(document.title).toBe("Connecte+");
    expect(content("og:title")).toBeUndefined();
    expect(document.head.querySelector('link[rel="canonical"]')).toBeNull();
  });
});
