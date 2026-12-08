import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import apiClient from "@/api/client";
import fixture from "@/api/__fixtures__/organization-lifecycle.json";
import type { OrganizationInternal } from "@/api/types";
import { OrganizationAnnouncerProvider } from "./organization-announcer";
import { OrganizationStateBanners } from "./OrganizationStateBanners";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { id: "u" }, isAuthenticated: true }) }));
const online = vi.hoisted(() => ({ value: true }));
vi.mock("@/hooks/use-online-status", () => ({ useOnlineStatus: () => online.value }));

const base = fixture.internal_dormant as unknown as OrganizationInternal;
const make = (patch: Partial<OrganizationInternal>): OrganizationInternal => ({ ...base, ...patch });
const active = (patch: Partial<OrganizationInternal> = {}) =>
  make({ lifecycle: { status: "ACTIVE", since: base.created_at, closure_effective_at: null, origin: null }, restrictions: { suspended: false, measures: [] }, ...patch });

let client: QueryClient;
const renderBanners = (org: OrganizationInternal) =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <OrganizationAnnouncerProvider>
          <OrganizationStateBanners org={org} />
        </OrganizationAnnouncerProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );

beforeEach(() => {
  online.value = true;
  client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
});
afterEach(() => vi.restoreAllMocks());

describe("bannières d'état d'une organisation disponible (spec L1-17 §5)", () => {
  it("organisation saine : aucune bannière", () => {
    const { container } = renderBanners(active());
    expect(container.querySelector("[data-testid]")).toBeNull();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("une seule mesure : sa phrase ; plusieurs : la liste des libellés ; lien de détail avec org.view_restrictions", () => {
    const { unmount } = renderBanners(active({ restrictions: { suspended: false, measures: ["PUBLICATION_BLOCK"] } }));
    expect(screen.getByText(fr.restriction.banner.title)).toBeInTheDocument();
    expect(screen.getByText(fr.restriction.measure.PUBLICATION_BLOCK.effect)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: fr.restriction.banner.detail })).toHaveAttribute("href", `/organizations/${base.id}/restrictions`);
    unmount();
    renderBanners(active({ restrictions: { suspended: false, measures: ["PROFILE_EDIT_BLOCK", "CONTACT_BLOCK"] } }));
    const items = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual([fr.restriction.measure.CONTACT_BLOCK.label, fr.restriction.measure.PROFILE_EDIT_BLOCK.label]);
  });

  it("rôle sans org.view_restrictions : texte « visible des administrateurs », aucun lien, aucune catégorie ni motif", () => {
    renderBanners(active({ capabilities: ["org.view_internal"], restrictions: { suspended: false, measures: ["MESSAGING_BLOCK"] } }));
    expect(screen.getByText(fr.restrictions.reduced.who)).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("aucun rôle vivant sur les bannières (pas de role=alert ni de région)", () => {
    renderBanners(active({ lifecycle: { status: "DORMANT", since: base.created_at, closure_effective_at: null, origin: "AUTOMATIC" }, restrictions: { suspended: false, measures: ["CONTACT_BLOCK"] }, governance: { primary_admin_state: "MISSING", under_review: true } }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // seule la région d'annonce unique de la page existe
    expect(screen.getAllByRole("status")).toHaveLength(1);
  });

  it("ordre : restriction, administration à régulariser, en cours d'examen, inactive ; elles se cumulent", () => {
    renderBanners(
      active({
        lifecycle: { status: "DORMANT", since: base.created_at, closure_effective_at: null, origin: "AUTOMATIC" },
        restrictions: { suspended: false, measures: ["PUBLICATION_BLOCK"] },
        governance: { primary_admin_state: "MISSING", under_review: true },
      }),
    );
    const order = ["restriction-banner", "governance-missing", "governance-review", "dormant-banner"].map((id) => screen.getByTestId(id));
    for (let i = 1; i < order.length; i++) expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("PUBLIC_VISIBILITY_HIDDEN seule : la bannière s'affiche (le profil n'est pas public)", () => {
    renderBanners(active({ restrictions: { suspended: false, measures: ["PUBLIC_VISIBILITY_HIDDEN"] } }));
    expect(screen.getByTestId("restriction-banner")).toBeInTheDocument();
  });
});

describe("organisation inactive : confirmer l'activité (spec §5.3, contrat §3.3)", () => {
  const dormant = (patch: Partial<OrganizationInternal> = {}) => make(patch);

  it("sans org.confirm_activity : texte « un administrateur peut confirmer », aucun bouton", () => {
    renderBanners(dormant({ capabilities: ["org.view_internal", "org.leave"] }));
    expect(screen.getByText(fr.org.dormant.askAdmin)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("200 : POST resume/ {confirm: true}, annonce dans la région unique, bouton avec le libellé exact", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: active() });
    renderBanners(dormant());
    fireEvent.click(screen.getByRole("button", { name: fr.org.dormant.confirm }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`accounts/organizations/${base.id}/resume/`, { confirm: true }));
    expect(await screen.findByText(fr.org.dormant.done)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(fr.org.dormant.done);
  });

  it("409 organization_not_dormant : même issue qu'un succès (annonce), relecture de l'organisation et des profils", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 409, data: { detail: "x", code: "organization_not_dormant" } } });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    renderBanners(dormant());
    fireEvent.click(screen.getByRole("button", { name: fr.org.dormant.confirm }));
    expect(await screen.findByText(fr.org.dormant.done)).toBeInTheDocument();
    expect(invalidate).toHaveBeenCalledTimes(2);
  });

  it("403 DENY_RESTRICTION : texte de la mesure sous le bouton, relecture des profils", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_RESTRICTION", measure: "PROFILE_EDIT_BLOCK" } } });
    renderBanners(dormant());
    fireEvent.click(screen.getByRole("button", { name: fr.org.dormant.confirm }));
    expect(await screen.findByText(fr.errors.restriction.PROFILE_EDIT_BLOCK)).toBeInTheDocument();
  });

  it("autre refus : message sous le bouton (role=alert)", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_SECURITY" } } });
    renderBanners(dormant());
    fireEvent.click(screen.getByRole("button", { name: fr.org.dormant.confirm }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/limité/);
  });

  it("hors ligne : bouton désactivé avec la raison, aucun envoi", () => {
    online.value = false;
    const post = vi.spyOn(apiClient, "post");
    renderBanners(dormant());
    expect(screen.getByRole("button", { name: fr.org.dormant.confirm })).toBeDisabled();
    expect(screen.getByText(fr.common.offlineAction)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });
});
