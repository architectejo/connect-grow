import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import identity from "@/api/__fixtures__/backend-identity.json";
import { writeDraft } from "@/lib/draft";
import PostEditor from "./PostEditor";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("@/components/layout/AccountShell", () => ({ RequireAuth: ({ children }: { children: ReactNode }) => <>{children}</> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u1" }, isAuthenticated: true }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: { type: "USER", id: "u1", name: "Marie", capabilities: ["offer.publish"], confirmed: true }, contexts: [], isLoading: false }),
}));
// jsdom ne sait pas redimensionner une image
vi.mock("@/lib/image", async (original) => ({ ...(await original<typeof import("@/lib/image")>()), compressImage: async (file: File) => file }));
vi.mock("@/hooks/use-features", () => ({ useFeatures: () => ({ exchangeEnabled: false }) }));

const post = {
  ...identity.post_detail_organization,
  id: "p1",
  title: "Réparation de plomberie",
  description: "Intervention rapide dans toute la ville de Kinshasa.",
  post_type: "SERVICE",
  price: "20.00",
  is_quote_only: false,
  main_image: "/media/offers/a.webp",
  images: [],
  is_owner: true,
};

beforeEach(() => {
  window.HTMLElement.prototype.scrollIntoView = () => {};
  // jsdom n'a pas ResizeObserver, utilisé par l'interrupteur de Radix
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => ({
    data: url === "marketplace/posts/p1/" ? post : [],
  })) as never);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const ShownState = () => <p>fiche : {JSON.stringify(useLocation().state)}</p>;

async function openPriceStep() {
  render(
    <MemoryRouter initialEntries={["/edit-post/p1"]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/edit-post/:id" element={<PostEditor />} />
          <Route path="/post/:id" element={<ShownState />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /Prix et lieu/ }));
}

const publishFromPreview = async () => {
  fireEvent.click(screen.getByRole("button", { name: /Continuer/ }));
  fireEvent.click(await screen.findByRole("button", { name: /Enregistrer/ }));
};

// Machine de développement lente : délais propres à ce fichier, indépendants de la configuration
vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

describe("Éditeur d'offre : « Sur devis »", () => {
  it("un prix vide est refusé tant que « Sur devis » n'est pas coché", async () => {
    await openPriceStep();
    fireEvent.change(screen.getByRole("textbox", { name: "Prix" }), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Continuer/ }));
    expect(await screen.findByText("Indiquez un prix, ou cochez « Sur devis ».")).toBeInTheDocument();
  });

  it("un prix en francs congolais refuse les décimales, un prix en dollars les accepte", async () => {
    const refusal = "Un prix en francs congolais s'écrit sans décimales.";
    await openPriceStep();
    fireEvent.click(screen.getByRole("radio", { name: /FC|CDF|Franc/i }));
    fireEvent.change(screen.getByRole("textbox", { name: "Prix" }), { target: { value: "1500,5" } });
    fireEvent.click(screen.getByRole("button", { name: /Continuer/ }));
    expect(await screen.findByText(refusal)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /USD|Dollar|\$/i }));
    await waitFor(() => expect(screen.queryByText(refusal)).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Continuer/ }));
    expect(await screen.findByRole("button", { name: /Enregistrer/ })).toBeInTheDocument();
  });

  it("« Sur devis » masque le prix et n'en envoie aucun", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { ...post, price: null, is_quote_only: true } } as never);
    await openPriceStep();
    fireEvent.click(screen.getByRole("switch", { name: /Sur devis/ }));
    expect(screen.queryByRole("textbox", { name: "Prix" })).not.toBeInTheDocument();
    await publishFromPreview();
    await waitFor(() => expect(patch).toHaveBeenCalled());
    const body = patch.mock.calls[0][1] as FormData;
    expect(body.get("is_quote_only")).toBe("true");
    expect(body.has("price")).toBe(false);
  });

  it("affiche l'erreur de prix renvoyée par le serveur", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue({ response: { status: 400, data: { price: ["Le prix ne peut pas être négatif."] } } });
    await openPriceStep();
    await publishFromPreview();
    expect(await screen.findByText("Le prix ne peut pas être négatif.")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Prix" })).toBeInTheDocument();
  });
});

describe("Éditeur d'offre : proposition de partage (CDC 3.8)", () => {
  it("la création mène à la fiche avec « justPublished »", async () => {
    URL.createObjectURL = () => "blob:photo";
    URL.revokeObjectURL = () => {};
    writeDraft("u1:USER:u1", {
      post_type: "SERVICE",
      category: "cat1",
      title: "Réparation de plomberie",
      description: "Intervention rapide dans toute la ville de Kinshasa.",
      is_quote_only: true,
      commune: "m1",
    });
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: { ...post, id: "p2" } } as never);
    render(
      <MemoryRouter initialEntries={["/create-post"]}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <Routes>
            <Route path="/create-post" element={<PostEditor />} />
            <Route path="/post/:id" element={<ShownState />} />
          </Routes>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [new File(["x"], "a.jpg", { type: "image/jpeg" })] } });
    await screen.findByRole("img");
    for (const nextStep of ["Titre", "Prix", null]) {
      fireEvent.click(screen.getByRole("button", { name: /Continuer/ }));
      if (nextStep) await screen.findByRole("textbox", { name: new RegExp(nextStep) }).catch(() => undefined);
    }
    fireEvent.click(await screen.findByRole("button", { name: /Publier/ }));
    expect(await screen.findByText('fiche : {"justPublished":true}')).toBeInTheDocument();
    localStorage.clear();
  });

  it("la modification ne propose rien", async () => {
    vi.spyOn(apiClient, "patch").mockResolvedValue({ data: post } as never);
    await openPriceStep();
    await publishFromPreview();
    expect(await screen.findByText("fiche : null")).toBeInTheDocument();
  });
});
