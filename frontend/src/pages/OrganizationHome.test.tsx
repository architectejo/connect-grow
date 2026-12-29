import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { configure, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import fixture from "@/api/__fixtures__/organization-lifecycle.json";
import { ActiveContextProvider } from "@/contexts/ActiveContextContext";
import { activeContextStore } from "@/lib/active-context";
import OrganizationHome from "./OrganizationHome";

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: "11111111-1111-4111-8111-111111111111", full_name: "Compte Test" }, isAuthenticated: true }),
}));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

const ORG_ID = fixture.internal_dormant.id;

/** `internal/` d'un éditeur : `capabilities` est la liste complète du rôle, même quand une restriction en retire une partie. */
const EDITOR = {
  ...fixture.internal_dormant,
  my_role: "EDITOR",
  lifecycle: { status: "ACTIVE", since: "2026-11-01T08:00:00Z", closure_effective_at: null },
  capabilities: [
    "campaign.view_internal", "contact.view_requesters", "event.cancel", "event.check_in", "event.delete", "event.edit", "event.publish",
    "event.view_internal", "job.edit", "job.publish", "job.view_internal", "job.withdraw", "offer.delete", "offer.edit", "offer.publish",
    "offer.view_internal", "org.leave", "org.view_internal", "review.reply", "stats.view",
  ],
  restrictions: { suspended: false, measures: [] as string[] },
  restricted_capabilities: [] as string[],
};

let internal: unknown;
beforeEach(() => {
  localStorage.clear();
  activeContextStore._resetForTests();
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url === "accounts/contexts/") return { data: fixture.contexts };
    if (url === `accounts/organizations/${ORG_ID}/internal/`) return { data: internal };
    throw new Error(`Appel inattendu : ${url}`);
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

/** Lignes de « Ce que vous pouvez faire », dans l'ordre affiché. */
const abilities = async (organization: unknown) => {
  internal = organization;
  render(
    <MemoryRouter initialEntries={[`/organizations/${ORG_ID}`]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ActiveContextProvider>
          <Routes>
            <Route path="/organizations/:id" element={<OrganizationHome />} />
          </Routes>
        </ActiveContextProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  const card = await screen.findByRole("region", { name: "Votre rôle" });
  return within(card).getAllByRole("listitem").map((item) => item.textContent);
};

describe("espace de l'organisation : « Ce que vous pouvez faire » (ECA-06-S3)", () => {
  it("éditeur : offres, événements et contrôle des entrées nommés", async () => {
    expect(await abilities(EDITOR)).toEqual([
      "Publier et modifier les offres",
      "Publier et modifier les événements",
      "Contrôler les entrées des événements",
      "Publier et modifier les offres d'emploi",
      "Répondre aux avis",
      "Voir qui a demandé à contacter l'organisation",
      "Consulter les statistiques",
    ]);
  });

  it("publication bloquée : ni offres ni événements annoncés, le contrôle des entrées reste", async () => {
    const blocked = {
      ...EDITOR,
      restrictions: { suspended: false, measures: ["PUBLICATION_BLOCK"] },
      restricted_capabilities: ["event.edit", "event.publish", "job.edit", "job.publish", "job.withdraw", "offer.edit", "offer.publish"],
    };
    expect(await abilities(blocked)).toEqual([
      "Contrôler les entrées des événements",
      "Répondre aux avis",
      "Voir qui a demandé à contacter l'organisation",
      "Consulter les statistiques",
    ]);
  });

  it.each([
    ["ONG", ["Publier et modifier les offres d'emploi", "Lancer et gérer les campagnes", "Consulter les statistiques"]],
    ["BOUTIQUE", ["Publier et modifier les offres d'emploi", "Consulter les statistiques"]],
  ])("les campagnes ne sont annoncées qu'à une ONG (%s)", async (orgType, expected) => {
    const organization = {
      ...EDITOR,
      my_role: "ADMIN",
      org_type: orgType,
      capabilities: ["campaign.publish", "campaign.view_internal", "job.publish", "stats.view"],
    };
    expect(await abilities(organization)).toEqual(expected);
  });
});
