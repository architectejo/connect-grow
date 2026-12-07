import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import SellerRoute from "./SellerRoute";

vi.mock("./SellerProfile", () => ({ default: () => <div data-testid="seller-profile" /> }));

const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/seller/:contextType/:id" element={<SellerRoute />} />
          <Route path="/organizations/:id/page" element={<div data-testid="org-page" />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

afterEach(() => vi.restoreAllMocks());

describe("SellerRoute", () => {
  it("organisation avec une page : redirige vers la page", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { context_id: "o1" } });
    renderAt("/seller/organization/o1");
    expect(await screen.findByTestId("org-page")).toBeInTheDocument();
  });

  it("organisation sans page (404) : profil vendeur habituel", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ response: { status: 404, data: { code: "not_found" } } });
    renderAt("/seller/organization/o1");
    expect(await screen.findByTestId("seller-profile")).toBeInTheDocument();
  });

  it("prestataire : aucun appel à la page d'organisation", () => {
    const get = vi.spyOn(apiClient, "get");
    renderAt("/seller/provider/p1");
    expect(screen.getByTestId("seller-profile")).toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
  });
});
