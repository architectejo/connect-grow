import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { CloseAccountSection, blockerActionPath } from "./CloseAccountSection";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const renderIt = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CloseAccountSection />
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe("CloseAccountSection", () => {
  afterEach(() => vi.restoreAllMocks());

  it("liste les organisations bloquantes avec le lien d'action", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({
      data: {
        organizations: [{ organization_id: "o1", name: "Acme", status: "ACTIVE", other_members_count: 2, suggested_action: "transfer_ownership" }],
        has_other_blocker: false,
      },
    });
    renderIt();
    expect(await screen.findByText(/Acme/)).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("accounts/me/account-deletion-blockers/");
    expect(screen.getByRole("link", { name: /autre administrateur principal/i })).toHaveAttribute("href", "/organizations/o1/team");
  });

  it("indique l'absence de blocage", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { organizations: [], has_other_blocker: false } });
    renderIt();
    await waitFor(() => expect(screen.getByText(/Aucun blocage/)).toBeInTheDocument());
  });

  it("affiche l'erreur avec Réessayer", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue(new Error("x"));
    renderIt();
    expect(await screen.findByRole("button", { name: /Réessayer/ })).toBeInTheDocument();
  });

  it("route les actions suggérées", () => {
    const base = { organization_id: "o", name: "n", status: "SUSPENDED" as const, other_members_count: 0 };
    expect(blockerActionPath({ ...base, suggested_action: "wait_for_unsuspension" })).toBe("/organizations/o/restrictions");
    expect(blockerActionPath({ ...base, suggested_action: "archive" })).toBe("/organizations/o");
  });
});
