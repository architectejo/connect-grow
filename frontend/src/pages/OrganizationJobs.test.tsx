import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { waitFor, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { OrganizationInternal } from "@/api/types";
import OrganizationJobApplications from "./OrganizationJobApplications";
import OrganizationJobs from "./OrganizationJobs";

// ECA-09-S1 : chaque geste de l'écran suit sa capacité `job.*` ; les capacités empruntées auparavant n'ouvrent plus rien.

const org = vi.hoisted(() => ({ id: "o1", name: "Org", capabilities: [] as string[], restricted_capabilities: [] as string[] }));
vi.mock("@/components/organizations/OrganizationPage", () => ({
  OrganizationPage: ({ children }: { children: (o: OrganizationInternal) => ReactNode }) => <>{children(org as unknown as OrganizationInternal)}</>,
}));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => true }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const offer = (id: string, status: string) => ({
  id, title: `Offre ${status}`, contract_type: "CDI", contract_type_label: "CDI", status, is_open: status === "PUBLISHED",
  deadline: "2099-01-01T10:00:00+01:00", applications_count: 1,
});
const application = {
  id: "a1", candidate_name: "Candide Un", message: "", status: "RECEIVED", status_label: "Reçue",
  created_at: "2026-12-01T10:00:00+01:00", status_changed_at: null, cv_url: "/api/v1/jobs/applications/a1/cv/",
};

const renderAt = (path: string, route: string, element: ReactNode) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
};
const openOffers = () => renderAt("/organizations/o1/jobs", "/organizations/:id/jobs", <OrganizationJobs />);
const openApplications = () => renderAt("/organizations/o1/jobs/j1/applications", "/organizations/:id/jobs/:offerId/applications", <OrganizationJobApplications />);
const shown = (role: "button" | "link", name: string) => screen.queryAllByRole(role, { name }).length > 0;

beforeEach(() => {
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => ({
    data: url.endsWith("/offer-form/")
      ? { screening: { enabled: false, max_questions: 5, question_max_length: 200, max_options: 6, option_max_length: 80, guidance_text: "" } }
      : url.endsWith("/applications/") ? page([application]) : page([offer("j1", "PUBLISHED"), offer("j2", "DRAFT")]),
  })) as never);
});
afterEach(() => vi.restoreAllMocks());

vi.setConfig({ testTimeout: 60_000 });

const ACTIONS = ["Nouvelle offre", "Modifier", "Fermer l'offre", "Publier"] as const;

describe("offres d'emploi d'une organisation", () => {
  it.each([
    [["job.publish"], ["Nouvelle offre"]],
    [["job.edit"], ["Modifier"]],
    [["job.withdraw"], ["Fermer l'offre"]],
    [["job.edit", "job.publish"], ["Nouvelle offre", "Modifier", "Publier"]],
  ])("avec %s : seuls les gestes correspondants", async (capabilities, expected) => {
    org.capabilities = ["job.view_internal", ...capabilities];
    openOffers();
    await screen.findByText("Offre PUBLISHED");
    expect(ACTIONS.filter((name) => shown("button", name))).toEqual(expected);
    expect(shown("link", "Voir les candidatures")).toBe(false);
  });

  it.each([
    ["publication bloquée", ["job.edit", "job.publish"], true],
    ["aucune mesure", [], false],
  ])("fermer une offre, %s : la confirmation annonce ou non l'impossibilité de rouvrir", async (_case, restricted, announced) => {
    org.capabilities = ["job.view_internal", "job.withdraw"];
    org.restricted_capabilities = restricted;
    openOffers();
    fireEvent.click(await screen.findByRole("button", { name: "Fermer l'offre" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog.textContent?.includes("vous ne pourrez pas rouvrir cette offre")).toBe(announced);
    org.restricted_capabilities = [];
  });

  it("les candidatures suivent job.view_applications", async () => {
    org.capabilities = ["job.view_internal", "job.view_applications"];
    openOffers();
    await screen.findByText("Offre PUBLISHED");
    expect(shown("link", "Voir les candidatures")).toBe(true);
  });

  it("les capacités offer.* et contact.manage_channels n'ouvrent plus rien", async () => {
    org.capabilities = ["offer.view_internal", "offer.publish", "offer.edit", "contact.manage_channels"];
    openOffers();
    expect(await screen.findByText("Votre rôle dans cette organisation ne permet pas de voir cette section.")).toBeTruthy();
    expect(screen.queryByText("Offre PUBLISHED")).toBeNull();
    expect(apiClient.get).not.toHaveBeenCalled();
  });
});

describe("publication : « Publier aussi sur mes réseaux »", () => {
  const publishDraft = async () => {
    org.capabilities = ["job.view_internal", "job.edit", "job.publish"];
    openOffers();
    fireEvent.click(await screen.findByRole("button", { name: "Publier" }));
  };

  it("propose les liens de partage une fois l'offre publiée par le serveur, puis se ferme", async () => {
    vi.spyOn(apiClient, "patch").mockResolvedValue({ data: offer("j2", "PUBLISHED") } as never);
    await publishDraft();
    expect(await screen.findByRole("dialog", { name: "Publier aussi sur mes réseaux" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "LinkedIn (nouvel onglet)" }).getAttribute("href")).toContain("j2");
    fireEvent.click(screen.getByRole("button", { name: "Pas maintenant" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it.each([
    ["publiée", "Publier l", "PUBLISHED"],
    ["enregistrée en brouillon", "brouillon", "DRAFT"],
  ])("offre créée %s : partage proposé seulement si elle est en ligne", async (_case, button, status) => {
    org.capabilities = ["job.view_internal", "job.publish"];
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: offer("j3", status) } as never);
    openOffers();
    fireEvent.click(await screen.findByRole("button", { name: "Nouvelle offre" }));
    const fill = (id: string, value: string) => fireEvent.change(document.getElementById(`job-${id}`)!, { target: { value } });
    fill("title", "Comptable");
    fill("contract", "CDI");
    fill("description", "Tenue des comptes et déclarations de l'organisation à Kinshasa.");
    fill("deadline", "2099-01-01T10:00");
    fireEvent.click(screen.getByRole("button", { name: new RegExp(button) }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    await screen.findByRole("button", { name: "Nouvelle offre", hidden: true });
    expect(screen.queryByRole("dialog") !== null).toBe(status === "PUBLISHED");
  });

  it("ne propose rien si la publication est refusée", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue({ response: { status: 400, data: { deadline: ["Date passée."] } } });
    await publishDraft();
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("candidatures reçues", () => {
  it.each([
    [["job.view_applications"], false],
    [["job.view_applications", "job.manage_applications"], true],
  ])("avec %s : lecture et CV, liste des statuts seulement avec job.manage_applications", async (capabilities, canManage) => {
    org.capabilities = capabilities;
    openApplications();
    await screen.findByText("Candide Un");
    expect(screen.queryByRole("button", { name: "Télécharger le CV" })).not.toBeNull();
    expect(screen.queryByRole("combobox", { name: "Statut" }) !== null).toBe(canManage);
  });

  it("sans job.view_applications : aucune requête", () => {
    org.capabilities = ["job.manage_applications", "contact.manage_channels"];
    openApplications();
    expect(screen.getByText("Seuls les administrateurs de l'organisation peuvent lire les candidatures et les CV.")).toBeTruthy();
    expect(apiClient.get).not.toHaveBeenCalled();
  });
});
