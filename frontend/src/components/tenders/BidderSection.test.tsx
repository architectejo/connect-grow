import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import type { TenderDetail } from "@/api/types";
import { BidderSection } from "./BidderSection";

const state = vi.hoisted(() => ({ active: { type: "USER", id: "u1", name: "Moi" } as { type: string; id: string; name: string } }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const tender: TenderDetail = {
  id: "t1",
  reference: "AO-1",
  title: "Fournitures",
  organization: { id: "o1", name: "Org", logo: null },
  category: null,
  city: null,
  closes_at: "2099-01-01T10:00:00+01:00",
  status: "PUBLISHED",
  is_open: true,
  submission_mode: "ONLINE",
  published_at: null,
  description: "d",
  conditions: "",
  offline_instructions: "",
  awarded_to: null,
  submission_form: { document_max_mb: 10, note_max_length: 2000, currencies: ["USD", "CDF"] },
};
const receipt = {
  id: "s1",
  receipt_reference: "SOU-3F9A1C2B7D",
  tender: { id: "t1", reference: "AO-1", title: "Fournitures", organization: tender.organization, closes_at: tender.closes_at, status: "PUBLISHED" },
  amount: "4500.00",
  currency: "USD",
  note: "",
  submitted_at: "2026-12-07T10:00:00+01:00",
  document_sha256: "a".repeat(64),
  document_url: "/api/v1/tenders/submissions/s1/document/",
  is_awarded: false,
};
const wrapper = ({ children }: { children: ReactNode }) => (
  <MemoryRouter>
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
  </MemoryRouter>
);

beforeEach(() => {
  state.active = { type: "USER", id: "u1", name: "Moi" };
});
afterEach(() => vi.restoreAllMocks());

describe("BidderSection", () => {
  it("en profil personnel : demande de choisir un profil, sans aucune requête", () => {
    const get = vi.spyOn(apiClient, "get");
    render(<BidderSection tender={tender} />, { wrapper });
    expect(screen.getByText(/choisissez un profil d'organisation ou de prestataire/)).toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
  });

  it("en profil organisation sans soumission : le formulaire de dépôt au nom du profil", async () => {
    state.active = { type: "ORGANIZATION", id: "o2", name: "Mon organisation" };
    vi.spyOn(apiClient, "get").mockRejectedValue({ response: { status: 404, data: { detail: "x", code: "submission_not_found" } } });
    render(<BidderSection tender={tender} />, { wrapper });
    expect(await screen.findByText("Vous répondez au nom de : Mon organisation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Déposer ma soumission" })).toBeInTheDocument();
  });

  it("avec une soumission : l'accusé du serveur (SOU-…), remplacer et retirer avant la clôture", async () => {
    state.active = { type: "ORGANIZATION", id: "o2", name: "Mon organisation" };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: receipt });
    render(<BidderSection tender={tender} />, { wrapper });
    expect(await screen.findByText("SOU-3F9A1C2B7D")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remplacer ma soumission" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retirer ma soumission" })).toBeInTheDocument();
    expect(screen.queryByText(fr.tenders.unreadable.replaceBeforeClose)).not.toBeInTheDocument();
  });

  it("soumission illisible (ECA-02) : « Contenu illisible » sur l'accusé, puis montant et note à ressaisir au remplacement", async () => {
    state.active = { type: "ORGANIZATION", id: "o2", name: "Mon organisation" };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...receipt, amount: null, currency: null, note: null, unreadable: true } });
    render(<BidderSection tender={tender} />, { wrapper });
    expect(await screen.findByText("SOU-3F9A1C2B7D")).toBeInTheDocument();
    expect(screen.getByText("Contenu illisible")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Télécharger le document" })).toBeDisabled();
    // Appel encore ouvert : invitation à remplacer la soumission avant la clôture
    expect(screen.getByText(fr.tenders.unreadable.replaceBeforeClose)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remplacer ma soumission" }));
    expect(screen.getByText(/saisissez de nouveau le montant et la note/)).toBeInTheDocument();
    expect(screen.getByLabelText("Montant proposé")).toHaveValue("");
    expect(screen.getByLabelText("Note (facultative)")).toHaveValue("");
  });

  it("après la clôture : plus de remplacement ni de retrait", async () => {
    state.active = { type: "ORGANIZATION", id: "o2", name: "Mon organisation" };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: receipt });
    render(<BidderSection tender={{ ...tender, status: "CLOSED", is_open: false }} />, { wrapper });
    expect(await screen.findByText("SOU-3F9A1C2B7D")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Remplacer ma soumission" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retirer ma soumission" })).not.toBeInTheDocument();
  });

  it("soumission illisible après la clôture : pas d'invitation à la remplacer", async () => {
    state.active = { type: "ORGANIZATION", id: "o2", name: "Mon organisation" };
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...receipt, amount: null, currency: null, note: null, unreadable: true } });
    render(<BidderSection tender={{ ...tender, status: "CLOSED", is_open: false }} />, { wrapper });
    expect(await screen.findByText("Contenu illisible")).toBeInTheDocument();
    expect(screen.queryByText(fr.tenders.unreadable.replaceBeforeClose)).not.toBeInTheDocument();
  });

  it("appel hors plateforme : les instructions, aucun formulaire", () => {
    render(<BidderSection tender={{ ...tender, submission_mode: "OFFLINE", offline_instructions: "Déposez au guichet." }} />, { wrapper });
    expect(screen.getByText("Déposez au guichet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Déposer ma soumission" })).not.toBeInTheDocument();
  });
});
