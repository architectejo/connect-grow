import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import SellerRoute from "./SellerRoute";

vi.mock("./SellerProfile", () => ({ default: () => <div data-testid="seller-profile" /> }));

function Where() {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <p data-testid="where">{pathname + search}</p>
      <button type="button" onClick={() => navigate(-1)}>précédent</button>
    </>
  );
}

const renderAt = (...history: string[]) =>
  render(
    <MemoryRouter initialEntries={history}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/seller/:contextType/:id" element={<SellerRoute />} />
          <Route path="/organizations/:id/page" element={<div data-testid="org-page" />} />
          <Route path="/subscriptions/plans/:id" element={<div data-testid="plan" />} />
        </Routes>
        <Where />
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

  it("transmet les paramètres ; le retour arrière revient à la fiche d'origine, sans repasser par la redirection", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { context_id: "o1" } });
    renderAt("/subscriptions/plans/p1", "/seller/organization/o1?tab=subscriptions");
    expect(await screen.findByTestId("org-page")).toBeInTheDocument();
    expect(screen.getByTestId("where")).toHaveTextContent("/organizations/o1/page?tab=subscriptions");
    fireEvent.click(screen.getByRole("button", { name: "précédent" }));
    expect(await screen.findByTestId("plan")).toBeInTheDocument();
  });

  it("organisation sans page publique (404, dormante par exemple) : profil vendeur habituel, sans redirection", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ response: { status: 404, data: { code: "not_found" } } });
    renderAt("/seller/organization/o1?tab=subscriptions");
    expect(await screen.findByTestId("seller-profile")).toBeInTheDocument();
    expect(screen.getByTestId("where")).toHaveTextContent("/seller/organization/o1?tab=subscriptions");
  });

  it("prestataire : aucun appel à la page d'organisation", () => {
    const get = vi.spyOn(apiClient, "get");
    renderAt("/seller/provider/p1");
    expect(screen.getByTestId("seller-profile")).toBeInTheDocument();
    expect(get).not.toHaveBeenCalled();
  });
});
