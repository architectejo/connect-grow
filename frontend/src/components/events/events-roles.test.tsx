import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, configure, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import type { ContextType, OrganizationRole } from "@/api/types";
import EventCheckIn from "@/pages/EventCheckIn";
import EventEditor from "@/pages/EventEditor";
import EventsManage from "@/pages/EventsManage";

/**
 * Témoin ECA-06-S3 (CA-7) : ce que chaque rôle voit dans l'espace organisateur. Les attentes sont écrites à la main et
 * parlent de boutons et d'écrans, jamais de noms de capacité. Écrit et vert AVANT le passage à `event.*`, sauf la page de
 * création (`create`), ajoutée ensuite : elle s'ouvrait à l'analyste, que le serveur refusait à l'envoi.
 */

// Depuis ECA-06-S4, l'écran de contrôle suit la réponse du serveur (`checkInStatus`) et non le profil actif
const state = vi.hoisted(() => ({ active: {} as Record<string, unknown>, checkInStatus: 200 }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 });

// --- Capacités renvoyées par le serveur (`capabilities_for_context`, offres et événements) ---

const CONTENT = [
  "event.cancel", "event.check_in", "event.edit", "event.publish", "event.view_internal",
  "offer.delete", "offer.edit", "offer.publish", "offer.view_internal", "review.reply", "stats.view",
];
const READ_ONLY = ["event.view_internal", "offer.view_internal", "stats.view"];
const TEAM = ["org.leave", "org.view_internal"];
/** Blocage de publication : le serveur retire publier et modifier, jamais annuler ni contrôler. */
const PUBLICATION_BLOCKED = ["event.edit", "event.publish", "offer.edit", "offer.publish"];

interface Actor {
  type: ContextType;
  role: OrganizationRole | null;
  capabilities: string[];
  confirmed?: boolean;
}

const ACTORS = {
  OWNER: { type: "ORGANIZATION", role: "OWNER", capabilities: [...CONTENT, ...TEAM, "org.archive"] },
  ADMIN: { type: "ORGANIZATION", role: "ADMIN", capabilities: [...CONTENT, ...TEAM] },
  EDITOR: { type: "ORGANIZATION", role: "EDITOR", capabilities: [...CONTENT, ...TEAM] },
  ANALYST: { type: "ORGANIZATION", role: "ANALYST", capabilities: [...READ_ONLY, ...TEAM] },
  MEMBER: { type: "ORGANIZATION", role: "MEMBER", capabilities: TEAM },
  PROVIDER: { type: "PROVIDER", role: null, capabilities: CONTENT },
  USER: { type: "USER", role: null, capabilities: CONTENT },
  EDITOR_BLOCKED: { type: "ORGANIZATION", role: "EDITOR", capabilities: [...CONTENT, ...TEAM].filter((c) => !PUBLICATION_BLOCKED.includes(c)) },
  UNCONFIRMED: { type: "ORGANIZATION", role: "EDITOR", capabilities: [], confirmed: false },
} satisfies Record<string, Actor>;

// --- Ce que chacun voit ---

/** Boutons et liens d'action observés ; `null` : écran refusé. */
interface View {
  list: string[] | null;
  /** Page « Nouvel événement » : formulaire, création fermée à ce profil organisateur, ou écran réservé aux organisateurs. */
  create: "form" | "closed" | "refused";
  draft: string[] | null;
  published: string[] | null;
  scan: boolean;
}

const MANAGER: View = {
  list: ["Créer un événement", "Contrôler les entrées"],
  create: "form",
  draft: ["Publier", "Enregistrer", "Ajouter un type", "Modifier"],
  published: ["Contrôler les entrées", "Reporter", "Annuler l'événement", "Enregistrer", "Ajouter un type", "Modifier"],
  scan: true,
};
const READER: View = { list: [], create: "closed", draft: [], published: [], scan: false };
const REFUSED: View = { list: null, create: "refused", draft: null, published: null, scan: false };

const EXPECTED: Record<keyof typeof ACTORS, View> = {
  OWNER: MANAGER,
  ADMIN: MANAGER,
  EDITOR: MANAGER,
  ANALYST: READER,
  MEMBER: REFUSED,
  PROVIDER: MANAGER,
  USER: REFUSED,
  EDITOR_BLOCKED: { list: ["Contrôler les entrées"], create: "closed", draft: [], published: ["Contrôler les entrées", "Annuler l'événement"], scan: true },
  UNCONFIRMED: MANAGER,
};

// --- Lecture des écrans ---

const LIST_ACTIONS = ["Créer un événement", "Contrôler les entrées"];
const SHEET_ACTIONS = ["Publier", "Contrôler les entrées", "Reporter", "Annuler l'événement", "Enregistrer", "Ajouter un type", "Modifier"];

const managed = (id: string, status: "DRAFT" | "PUBLISHED") => ({
  id, title: `Concert ${id}`, status, description: "Une soirée.", address: "",
  starts_at: "2027-01-20T18:00:00+01:00", ends_at: "2027-01-20T22:00:00+01:00", previous_starts_at: null, cancellation_message: "",
  city: { id: "c1", name: "Kinshasa" }, commune: null, venue_name: "Salle Démo", image: null,
  organizer: { type: "ORGANIZATION", id: "o1", display_name: "Démo Scène", photo: null },
  is_free: false, price_from: [], sold_out: false, ticketing_available: true, published_at: null, cancelled_at: null,
  ticket_types: [
    { id: "t1", name: "Standard", description: "", price: "10.00", currency: "USD", is_free: false, quota: 100, sold: 0, held: 0, max_per_order: 5, sales_start: null, sales_end: null, is_active: true },
  ],
});
const DRAFT = managed("brouillon", "DRAFT");
const PUBLISHED = managed("publie", "PUBLISHED");

const ANSWERS: Record<string, unknown> = {
  "marketplace/cities/": [{ id: "c1", name: "Kinshasa", communes: [] }],
  "events/categories/": { count: 0, next: null, previous: null, results: [] },
  "events/manage/": { count: 2, next: null, previous: null, results: [DRAFT, PUBLISHED] },
  "events/manage/brouillon/": DRAFT,
  "events/manage/publie/": PUBLISHED,
  "events/manage/publie/summary/": { event_id: "publie", ticket_types: [], totals: { issued: 0, checked_in: 0, attendance_rate: 0 }, revenue: null },
};

const CHECK_IN_URL = "events/manage/publie/check-in/";
ANSWERS[CHECK_IN_URL] = {
  event: { id: "publie", title: PUBLISHED.title, status: "PUBLISHED", starts_at: PUBLISHED.starts_at, ends_at: PUBLISHED.ends_at, venue_name: PUBLISHED.venue_name },
  check_in_opens_at: "2027-01-20T16:00:00+01:00", checked_in: 0,
};
/** Refus du serveur au contrôle : l'analyste voit l'événement (403), le membre et le compte personnel n'apprennent rien (404). */
const CHECK_IN_REFUSALS: Partial<Record<keyof typeof ACTORS, number>> = { ANALYST: 403, MEMBER: 404, USER: 404 };

beforeEach(() => {
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
    if (url === CHECK_IN_URL && state.checkInStatus !== 200) {
      const data = state.checkInStatus === 403 ? { code: "DENY_PERMISSION" } : {};
      throw { isAxiosError: true, response: { status: state.checkInStatus, data, headers: {} } };
    }
    if (!(url in ANSWERS)) throw new Error(`Appel inattendu : ${url}`);
    return { data: ANSWERS[url] };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const open = (path: string, route: string, element: ReactNode) => {
  cleanup();
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
};
/** Libellés affichés, lus en une fois (`getByRole` avec un nom coûte trop cher ici) ; un interrupteur n'a pas de texte. */
const shownLabels = () => Array.from(document.querySelectorAll("main button, main a"), (el) => el.textContent?.trim() ?? "");

/** Attend l'écran chargé (titre de l'événement) ou refusé, puis relève les actions affichées. */
const readActions = async (title: string, actions: string[]): Promise<string[] | null> => {
  const heading = await screen.findByText((text) => text === title || text === "Réservé aux organisateurs");
  if (heading.textContent !== title) return null;
  const shown = shownLabels();
  return actions.filter((action) => shown.includes(action));
};

const CREATE_SCREENS: Record<string, View["create"]> = {
  "Nouvel événement": "form",
  "Votre rôle ou une restriction en cours ne permet pas de créer un événement avec ce profil.": "closed",
  "Réservé aux organisateurs": "refused",
};
const readCreate = async (): Promise<View["create"]> => {
  const found = await screen.findByText((text) => text in CREATE_SCREENS);
  const view = CREATE_SCREENS[found.textContent ?? ""];
  expect(shownLabels().includes("Créer le brouillon")).toBe(view === "form");
  return view;
};

const observe = async (actor: Actor): Promise<View> => {
  state.active = { id: "o1", name: "Démo Scène", confirmed: true, ...actor };
  open("/events/manage", "/events/manage", <EventsManage />);
  const list = await readActions(PUBLISHED.title, LIST_ACTIONS);
  open("/events/manage/new", "/events/manage/new", <EventEditor />);
  const create = await readCreate();
  open("/events/manage/brouillon", "/events/manage/:id", <EventEditor />);
  const draft = await readActions(DRAFT.title, SHEET_ACTIONS);
  open("/events/manage/publie", "/events/manage/:id", <EventEditor />);
  const published = await readActions(PUBLISHED.title, SHEET_ACTIONS);
  open("/events/manage/publie/scan", "/events/manage/:id/scan", <EventCheckIn />);
  await screen.findByText((text) => [PUBLISHED.title, "Votre rôle ne permet pas de contrôler les entrées.", "Contrôle introuvable"].includes(text));
  return { list, create, draft, published, scan: screen.queryByLabelText("Contenu du QR code") !== null };
};

const sorted = (view: View): View => ({
  list: view.list && [...view.list].sort(),
  create: view.create,
  draft: view.draft && [...view.draft].sort(),
  published: view.published && [...view.published].sort(),
  scan: view.scan,
});
const NAMES = Object.keys(ACTORS) as (keyof typeof ACTORS)[];

describe("espace organisateur : boutons et écrans de chaque rôle (ECA-06-S3, CA-7)", () => {
  it.each(NAMES)("%s", async (name) => {
    state.checkInStatus = CHECK_IN_REFUSALS[name] ?? 200;
    expect(sorted(await observe(ACTORS[name]))).toEqual(sorted(EXPECTED[name]));
  });
});
