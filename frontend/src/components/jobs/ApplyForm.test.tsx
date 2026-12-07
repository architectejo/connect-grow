import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { ApplyForm } from "./ApplyForm";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const form = { cv_max_mb: 5, message_max_length: 4000, consent_version: "2026-12", consent_text: "J'accepte que mon CV soit transmis à l'organisation." };
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
);
const pick = (label: RegExp, file: File) => fireEvent.change(screen.getByLabelText(label), { target: { files: [file] } });
const pdf = () => new File(["%PDF-1.4"], "mon-cv.pdf", { type: "application/pdf" });

// Radix (case à cocher) mesure l'élément avec ResizeObserver, absent de jsdom
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

afterEach(() => vi.restoreAllMocks());

describe("ApplyForm", () => {
  it("sans CV ni consentement : rien n'est envoyé et les deux erreurs sont dites", async () => {
    const post = vi.spyOn(apiClient, "post");
    render(<ApplyForm offerId="o1" form={form} />, { wrapper });
    fireEvent.click(screen.getByRole("button", { name: /Envoyer ma candidature/ }));
    expect(await screen.findByText("Joignez votre CV au format PDF.")).toBeInTheDocument();
    expect(screen.getByText("Vous devez accepter pour envoyer votre candidature.")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("refuse un fichier qui n'est pas un PDF, sans appel réseau", async () => {
    const post = vi.spyOn(apiClient, "post");
    render(<ApplyForm offerId="o1" form={form} />, { wrapper });
    pick(/Votre CV/, new File(["x"], "cv.png", { type: "image/png" }));
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: /Envoyer ma candidature/ }));
    expect(await screen.findByText("Le CV doit être un fichier PDF.")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("envoie le CV et le consentement, puis garde la candidature", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "a1", offer: { id: "o1" }, status: "RECEIVED" }, status: 201 });
    render(<ApplyForm offerId="o1" form={form} />, { wrapper });
    pick(/Votre CV/, pdf());
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: /Envoyer ma candidature/ }));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect((post.mock.calls[0][1] as FormData).get("consent")).toBe("true");
  });

  it("affiche l'erreur du serveur en français et demande de re-sélectionner le CV", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 409, data: { detail: "Closed", code: "offer_closed" } } });
    render(<ApplyForm offerId="o1" form={form} />, { wrapper });
    pick(/Votre CV/, pdf());
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: /Envoyer ma candidature/ }));
    expect(await screen.findByText("Cette offre est fermée : les candidatures ne sont plus acceptées.")).toBeInTheDocument();
    expect(screen.queryByText("mon-cv.pdf")).not.toBeInTheDocument();
  });
});
