import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import type { ManagedTender, OpenedSubmission, OrganizationInternal } from "@/api/types";
import { formatPrice } from "@/lib/format";
import OrganizationTenderSubmissions from "./OrganizationTenderSubmissions";

const org = vi.hoisted(() => ({ id: "o1", name: "Org", capabilities: ["contact.manage_channels", "offer.view_internal"] }));
vi.mock("@/components/organizations/OrganizationPage", () => ({
  OrganizationPage: ({ children }: { children: (o: OrganizationInternal) => ReactNode }) => <>{children(org as unknown as OrganizationInternal)}</>,
}));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const tender: ManagedTender = {
  id: "t1",
  reference: "AO-1",
  title: "Fournitures de bureau",
  organization: { id: "o1", name: "Org", logo: null },
  category: null,
  city: null,
  closes_at: "2026-12-01T10:00:00+01:00",
  status: "CLOSED",
  is_open: false,
  submission_mode: "ONLINE",
  published_at: null,
  description: "d",
  conditions: "",
  offline_instructions: "",
  awarded_to: null,
  submission_form: { document_max_mb: 10, note_max_length: 2000, currencies: ["USD", "CDF"] },
  submissions_count: 2,
  sealed: false,
  opened_at: "2026-12-01T10:00:00+01:00",
  created_at: "2026-11-01T10:00:00+01:00",
};
const readable: OpenedSubmission = {
  id: "s1",
  receipt_reference: "SOU-1111111111",
  bidder: { context_type: "ORGANIZATION", context_id: "o2", name: "Bureau Plus" },
  amount: "4500.00",
  currency: "USD",
  note: "Livraison en deux lots.",
  submitted_at: "2026-11-20T10:00:00+01:00",
  document_sha256: "a".repeat(64),
  document_url: "/api/v1/tenders/submissions/s1/document/",
  is_awarded: false,
  unreadable: false,
};
const unreadable: OpenedSubmission = {
  ...readable,
  id: "s2",
  receipt_reference: "SOU-2222222222",
  bidder: { context_type: "ORGANIZATION", context_id: "o3", name: "Papeterie Kin" },
  amount: null,
  currency: null,
  note: null,
  document_sha256: "b".repeat(64),
  document_url: "/api/v1/tenders/submissions/s2/document/",
  unreadable: true,
};

let submissions: OpenedSubmission[];
let documentError: unknown;

beforeEach(() => {
  submissions = [readable, unreadable];
  documentError = { response: { status: 404, data: new Blob() } };
  vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
    if (url === "tenders/organizations/o1/tenders/t1/") return { data: tender };
    if (url === "tenders/organizations/o1/tenders/t1/submissions/") return { data: { count: submissions.length, next: null, previous: null, results: submissions } };
    if (url.startsWith("tenders/submissions/")) throw documentError;
    throw new Error(`URL inattendue : ${url}`);
  });
});
afterEach(() => vi.restoreAllMocks());
// Testing Library ramène les espaces insécables du format fr-FR à des espaces simples
const shownPrice = (amount: string, currency: "USD" | "CDF") => formatPrice(amount, currency).replace(/\s+/g, " ");

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={["/organizations/o1/tenders/t1"]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path="/organizations/:id/tenders/:tenderId" element={<OrganizationTenderSubmissions />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );

const rowOf = async (bidder: string) => {
  const heading = await screen.findByRole("heading", { level: 3, name: bidder });
  return heading.closest("li") as HTMLElement;
};

describe("Soumissions reçues par l'émetteur : contenu illisible (ECA-02)", () => {
  it("ligne lisible inchangée : montant, note, téléchargement et attribution", async () => {
    renderPage();
    const row = within(await rowOf("Bureau Plus"));
    expect(row.getByText(shownPrice("4500.00", "USD"))).toBeInTheDocument();
    expect(row.getByText("Livraison en deux lots.")).toBeInTheDocument();
    expect(row.queryByText(fr.tenders.unreadable.title)).not.toBeInTheDocument();
    expect(row.getByRole("button", { name: fr.tenders.receipt.download })).toBeEnabled();
    expect(row.getByRole("button", { name: fr.tenders.org.award })).toBeEnabled();
  });

  it("ligne illisible : « Contenu illisible » et l'aide à la place du montant et de la note, sans NaN ni undefined", async () => {
    renderPage();
    const element = await rowOf("Papeterie Kin");
    const row = within(element);
    expect(row.getByText("SOU-2222222222")).toBeInTheDocument();
    expect(row.getByText("b".repeat(64))).toBeInTheDocument();
    const label = row.getByText(fr.tenders.unreadable.title);
    expect(label.previousElementSibling).toHaveTextContent(fr.tenders.receipt.amount);
    expect(row.getByText(fr.tenders.unreadable.hint)).toBeInTheDocument();
    expect(row.queryByText(fr.tenders.receipt.note)).not.toBeInTheDocument();
    expect(element).not.toHaveTextContent(/NaN|undefined|null|—/);
    const download = row.getByRole("button", { name: fr.tenders.receipt.download });
    expect(download).toBeDisabled();
    expect(download).toHaveAccessibleDescription(fr.tenders.unreadable.hint);
    // La page ne plante pas : les deux lignes sont là, dans l'ordre de dépôt
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
  });

  it("téléchargement en 503 submission_unreadable : message dédié sur la ligne", async () => {
    documentError = { response: { status: 503, data: new Blob([JSON.stringify({ detail: "x", code: "submission_unreadable" })], { type: "application/json" }) } };
    renderPage();
    const row = within(await rowOf("Bureau Plus"));
    fireEvent.click(row.getByRole("button", { name: fr.tenders.receipt.download }));
    expect(await row.findByRole("alert")).toHaveTextContent(fr.tenders.unreadable.downloadError);
  });

  it("les autres erreurs de téléchargement gardent leur message (404)", async () => {
    renderPage();
    const row = within(await rowOf("Bureau Plus"));
    fireEvent.click(row.getByRole("button", { name: fr.tenders.receipt.download }));
    expect(await row.findByRole("alert")).toHaveTextContent(fr.recruitment.errors.downloadNotFound);
  });
});
