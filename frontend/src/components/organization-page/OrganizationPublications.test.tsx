import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { OrganizationFilterBanner } from "./OrganizationFilterBanner";
import { OrganizationCampaigns, OrganizationEvents, OrganizationJobs, OrganizationTenders } from "./OrganizationPublications";

const ORG = "3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e";
const empty = { data: { count: 0, next: null, previous: null, results: [] } };
let client: QueryClient;
const wrap = (ui: ReactNode, url = "/") => (
  <QueryClientProvider client={client}>
    <MemoryRouter initialEntries={[url]}>{ui}</MemoryRouter>
  </QueryClientProvider>
);

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
});
afterEach(() => vi.restoreAllMocks());

describe("publications d'une organisation", () => {
  it.each([
    ["events/", OrganizationEvents, "Aucun événement"],
    ["campaigns/", OrganizationCampaigns, "Aucune campagne"],
    ["jobs/offers/", OrganizationJobs, "Aucune offre d'emploi"],
    ["tenders/", OrganizationTenders, "Aucun appel d'offres"],
  ] as const)("%s : filtre par organisation et état vide", async (url, Component, text) => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue(empty);
    render(wrap(<Component orgId={ORG} />));
    expect(await screen.findByText(new RegExp(text))).toBeInTheDocument();
    expect(get.mock.calls[0][0]).toBe(url);
    expect((get.mock.calls[0][1] as { params: Record<string, string> }).params.organization).toBe(ORG);
  });

  it("propose Réessayer en cas d'erreur (400)", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ isAxiosError: true, response: { status: 400, data: { organization: ["Identifiant invalide."] }, headers: {} } });
    render(wrap(<OrganizationTenders orgId="nope" />));
    expect(await screen.findByRole("button", { name: /réessayer/i })).toBeInTheDocument();
  });
});

describe("OrganizationFilterBanner", () => {
  const Where = () => <p data-testid="where">{useLocation().search}</p>;
  const page = (
    <Routes>
      <Route path="/events" element={<><OrganizationFilterBanner organization={ORG} /><Where /></>} />
    </Routes>
  );

  it("affiche le nom et retire le filtre", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { display_name: "Boutique Lumière" } });
    render(wrap(page, `/events?organization=${ORG}`));
    expect(await screen.findByText("Filtré sur : Boutique Lumière")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retirer le filtre/i }));
    await waitFor(() => expect(screen.getByTestId("where")).toHaveTextContent(/^$/));
  });

  it("ne rend rien sans filtre", () => {
    const { container } = render(wrap(<OrganizationFilterBanner organization="" />));
    expect(container).toBeEmptyDOMElement();
  });
});
