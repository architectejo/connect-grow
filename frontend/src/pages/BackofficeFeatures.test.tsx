import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import BackofficeFeatures from "./BackofficeFeatures";

vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { staff: { is_staff: true, backoffice: { features: true, finance: true, finance_export: true } } } }),
}));
afterEach(() => vi.restoreAllMocks());

const renderPage = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <BackofficeFeatures />
      </MemoryRouter>
    </QueryClientProvider>,
  );
};

describe("BackofficeFeatures", () => {
  it("demande confirmation puis bascule", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { results: [{ key: "jobs", label: "Emplois", enabled: true }] } });
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { key: "jobs", label: "Emplois", enabled: false } });
    renderPage();
    fireEvent.click(await screen.findByRole("switch", { name: "Emplois" }));
    expect(await screen.findByText("Désactiver « Emplois » ?")).toBeTruthy();
    expect(patch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Confirmer" }));
    await waitFor(() => expect(patch).toHaveBeenCalledWith("backoffice/features/jobs/", { enabled: false }));
  });

  it("affiche un accès refusé sur 403", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ isAxiosError: true, response: { status: 403, data: { code: "DENY_PERMISSION" }, headers: {} } });
    renderPage();
    expect(await screen.findByText(/réservé au personnel/)).toBeTruthy();
  });
});
