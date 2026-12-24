import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import type { TenderSubmission } from "@/api/types";
import { formatPrice } from "@/lib/format";
import { SubmissionReceipt } from "./SubmissionReceipt";

const organization = { id: "o1", name: "Org", logo: null };
const readable: TenderSubmission = {
  id: "s1",
  receipt_reference: "SOU-3F9A1C2B7D",
  tender: { id: "t1", reference: "AO-1", title: "Fournitures", organization, closes_at: "2099-01-01T10:00:00+01:00", status: "PUBLISHED" },
  amount: "4500.00",
  currency: "USD",
  note: "Livraison en deux lots.",
  submitted_at: "2026-12-07T10:00:00+01:00",
  document_sha256: "a".repeat(64),
  document_url: "/api/v1/tenders/submissions/s1/document/",
  is_awarded: false,
  unreadable: false,
};
const unreadable: TenderSubmission = { ...readable, id: "s2", receipt_reference: "SOU-0000000002", amount: null, currency: null, note: null, unreadable: true };

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
);
const downloadButton = () => screen.getByRole("button", { name: fr.tenders.receipt.download });

afterEach(() => vi.restoreAllMocks());
// Testing Library ramène les espaces insécables du format fr-FR à des espaces simples
const shownPrice = (amount: string, currency: "USD" | "CDF") => formatPrice(amount, currency).replace(/\s+/g, " ");

describe("SubmissionReceipt", () => {
  it("lisible : montant, note et téléchargement inchangés", () => {
    render(<SubmissionReceipt submission={readable} online />, { wrapper });
    expect(screen.getByText(shownPrice("4500.00", "USD"))).toBeInTheDocument();
    expect(screen.getByText("Livraison en deux lots.")).toBeInTheDocument();
    expect(screen.queryByText(fr.tenders.unreadable.title)).not.toBeInTheDocument();
    expect(downloadButton()).toBeEnabled();
  });

  it("illisible : « Contenu illisible » et l'aide à la place du montant et de la note, téléchargement désactivé", () => {
    const get = vi.spyOn(apiClient, "get");
    const { container } = render(<SubmissionReceipt submission={unreadable} online />, { wrapper });
    // Ce qui reste lisible : référence, date, empreinte
    expect(screen.getByText("SOU-0000000002")).toBeInTheDocument();
    expect(screen.getByText("a".repeat(64))).toBeInTheDocument();
    // Le libellé est un texte (lecteurs d'écran), sous l'intitulé « Montant »
    const label = screen.getByText(fr.tenders.unreadable.title);
    expect(label.tagName).toBe("DD");
    expect(label.previousElementSibling).toHaveTextContent(fr.tenders.receipt.amount);
    expect(screen.getByText(fr.tenders.unreadable.hint)).toBeInTheDocument();
    expect(screen.queryByText(fr.tenders.receipt.note)).not.toBeInTheDocument();
    expect(container).not.toHaveTextContent(/NaN|undefined|null/);
    // Bouton désactivé, décrit par l'aide
    const button = downloadButton();
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(fr.tenders.unreadable.hint);
    fireEvent.click(button);
    expect(get).not.toHaveBeenCalled();
  });

  it("téléchargement en 503 submission_unreadable : message dédié en français, pas le message générique", async () => {
    const body = new Blob([JSON.stringify({ detail: "Service indisponible.", code: "submission_unreadable" })], { type: "application/json" });
    const get = vi.spyOn(apiClient, "get").mockRejectedValue({ response: { status: 503, data: body } });
    render(<SubmissionReceipt submission={readable} online />, { wrapper });
    fireEvent.click(downloadButton());
    expect(await screen.findByRole("alert")).toHaveTextContent(fr.tenders.unreadable.downloadError);
    expect(screen.queryByText(fr.recruitment.errors.downloadFailed)).not.toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("tenders/submissions/s1/document/", expect.objectContaining({ responseType: "blob" }));
  });

  it("téléchargement en 503 sans ce code : le message d'échec commun", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ response: { status: 503, data: new Blob(["<html></html>"], { type: "text/html" }) } });
    render(<SubmissionReceipt submission={readable} online />, { wrapper });
    fireEvent.click(downloadButton());
    expect(await screen.findByRole("alert")).toHaveTextContent(fr.recruitment.errors.downloadFailed);
  });
});
