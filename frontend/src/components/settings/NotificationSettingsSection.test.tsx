import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import DigestUnsubscribe from "@/pages/DigestUnsubscribe";
import { NotificationSettingsSection } from "./NotificationSettingsSection";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
const prefs = {
  preferences: [{ notification_type: "MESSAGE", push_enabled: true, mail_enabled: true }],
  digest_enabled: true,
};

function mockGet(vapid: { public_key: string; enabled: boolean }) {
  return vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url.includes("vapid-key")) return { data: vapid } as never;
    if (url.includes("push/devices")) return { data: [] } as never;
    return { data: prefs } as never;
  });
}

describe("Section notifications", () => {
  afterEach(() => vi.restoreAllMocks());

  it("signale un navigateur sans push et un fournisseur non configuré", async () => {
    mockGet({ public_key: "", enabled: false });
    render(<QueryClientProvider client={client()}><NotificationSettingsSection /></QueryClientProvider>);
    expect(await screen.findByText(/ne permet pas les notifications push/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: /Activer les notifications push/ })).toBeDisabled();
  });

  it("envoie le réglage e-mail d'un type", async () => {
    mockGet({ public_key: "AQID", enabled: true });
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: prefs } as never);
    render(<QueryClientProvider client={client()}><NotificationSettingsSection /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("switch", { name: /E-mail : Messages/ }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith("interactions/notification-preferences/", {
        preferences: [{ notification_type: "MESSAGE", mail_enabled: false }],
      }),
    );
  });
});

describe("Désabonnement du résumé", () => {
  afterEach(() => vi.restoreAllMocks());
  const renderAt = (url: string) =>
    render(
      <MemoryRouter initialEntries={[url]}>
        <QueryClientProvider client={client()}>
          <Routes><Route path="/digest/unsubscribe" element={<DigestUnsubscribe />} /></Routes>
        </QueryClientProvider>
      </MemoryRouter>,
    );

  it("envoie le jeton et confirme", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { digest_enabled: false } } as never);
    renderAt("/digest/unsubscribe?token=abc");
    expect(await screen.findByText(/ne recevrez plus le résumé/)).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("interactions/digest/unsubscribe/", null, { params: { token: "abc" } });
  });

  it("affiche un message sans jeton", () => {
    renderAt("/digest/unsubscribe");
    expect(screen.getByText(/invalide ou a expiré/)).toBeInTheDocument();
  });
});
