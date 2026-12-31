import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { JobOfferBody, ManagedJobOffer } from "@/api/types";
import { JobForm } from "./JobForm";

vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("@/hooks/use-marketplace", () => ({ useCities: () => ({ data: [] }) }));

const offer = (over: Partial<ManagedJobOffer> = {}) =>
  ({
    id: "j1", title: "Chauffeur livreur", contract_type: "CDI", description: "Livraisons à Gombe.", deadline: "2099-01-01T10:00:00+01:00",
    city: null, requirements_essential: "", requirements_preferred: "", salary_text: "", status: "PUBLISHED", questions_locked: false,
    screening_questions: [
      { id: "u1", kind: "YES_NO", text: "Permis B ?", required: true, options: [] },
      { id: "u2", kind: "SHORT_TEXT", text: "Disponibilité ?", required: false, options: [] },
    ],
    ...over,
  }) as ManagedJobOffer;

const renderForm = (enabled: boolean, over: Partial<ManagedJobOffer> = {}) => {
  vi.spyOn(apiClient, "get").mockResolvedValue({
    data: { screening: { enabled, max_questions: 5, question_max_length: 200, max_options: 6, option_max_length: 80, guidance_text: "Rappel réglé." } },
  } as never);
  const onSubmit = vi.fn<(body: JobOfferBody) => void>();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <JobForm orgId="o1" offer={offer(over)} isPending={false} error={null} onSubmit={onSubmit} onCancel={() => {}} />
    </QueryClientProvider>,
  );
  return { onSubmit, client };
};
const save = () => fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));

// La case à cocher Radix mesure son champ caché dans un formulaire ; jsdom n'a pas ResizeObserver
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("JobForm : questions de présélection", () => {
  it("interrupteur fermé : section absente et champ non envoyé", async () => {
    const { onSubmit, client } = renderForm(false);
    await vi.waitFor(() => expect(client.getQueryState(["jobs", "org", "o1", "offer-form"])?.status).toBe("success"));
    expect(apiClient.get).toHaveBeenCalledWith("jobs/organizations/o1/offer-form/");
    expect(screen.queryByRole("button", { name: "Ajouter une question" })).toBeNull();
    save();
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("screening_questions");
  });

  it("réordonne par boutons et envoie la liste dans le nouvel ordre", async () => {
    const { onSubmit } = renderForm(true);
    fireEvent.click(await screen.findByRole("button", { name: "Monter la question 2" }));
    expect(screen.getByText("Rappel réglé.")).toBeTruthy();
    save();
    expect(onSubmit.mock.calls[0][0].screening_questions?.map((q) => q.id)).toEqual(["u2", "u1"]);
  });

  it("questions figées : lecture seule expliquée, champ non envoyé", async () => {
    const { onSubmit } = renderForm(true, { questions_locked: true });
    expect(await screen.findByText(/les questions ne peuvent plus changer/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Ajouter une question" })).toBeNull();
    expect(screen.getByText("Permis B ?")).toBeTruthy();
    save();
    expect(onSubmit.mock.calls[0][0]).not.toHaveProperty("screening_questions");
  });
});
