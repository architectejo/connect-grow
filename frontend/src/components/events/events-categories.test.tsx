import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import EventDetailPage from "@/pages/EventDetail";
import EventEditor from "@/pages/EventEditor";
import Events from "@/pages/Events";

/** Catégories d'événements, écrans (ECA-06-S1). Réponses simulées d'après le contrat du plan ECA-06, §2.3. */

const state = vi.hoisted(() => ({ active: { type: "ORGANIZATION", id: "o1", name: "Démo Scène", role: "OWNER", confirmed: false, capabilities: [] as string[] } }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true, user: { full_name: "Rose" } }) }));
vi.mock("@/contexts/ActiveContextContext", () => ({ useActiveContext: () => ({ active: state.active }) }));
vi.mock("@/components/layout/AccountShell", () => ({ AccountShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main> }));

vi.setConfig({ testTimeout: 60_000 });
configure({ asyncUtilTimeout: 10_000 }); // une panne serveur est relancée une fois après 1 s

const CULTURE = { id: "k1", name: "Culture & divertissement", slug: "culture-divertissement", description: "Concerts, théâtre, expositions." };
const SPORT = { id: "k2", name: "Sport & fitness", slug: "sport-fitness", description: "" };
const RETIRED = { id: "k9", name: "Privé / familial", slug: "prive-familial" };
const ref = ({ id, name, slug }: { id: string; name: string; slug: string }) => ({ id, name, slug });

const page = (results: unknown[]) => ({ count: results.length, next: null, previous: null, results });
const refusal = (data: Record<string, unknown>, status = 400) => ({ isAxiosError: true, response: { status, data, headers: {} } });
const outage = () => refusal({}, 500);

const card = (over: Record<string, unknown> = {}) => ({
  id: "e1", title: "Concert Démo", status: "PUBLISHED", starts_at: "2027-01-20T18:00:00+01:00", ends_at: "2027-01-20T22:00:00+01:00",
  city: { id: "c1", name: "Kinshasa" }, commune: null, venue_name: "Salle Démo", image: null,
  organizer: { type: "ORGANIZATION", id: "o1", display_name: "Démo Scène", photo: null }, is_free: true, price_from: [], sold_out: false, ...over,
});
const detail = (over: Record<string, unknown> = {}) => ({
  ...card(), description: "Une grande soirée.", address: "", previous_starts_at: null, cancellation_message: "", ticketing_available: true, ticket_types: [], ...over,
});
const managed = (over: Record<string, unknown> = {}) => detail({ status: "DRAFT", published_at: null, cancelled_at: null, category: null, ...over });

type Answer = unknown | ((params: Record<string, unknown>) => unknown);
let answers: Record<string, Answer>;
let requests: { url: string; params: Record<string, unknown> }[];
const callsTo = (url: string) => requests.filter((r) => r.url === url);

beforeAll(() => {
  // Radix Select en jsdom
  Element.prototype.scrollIntoView ??= () => {};
  Element.prototype.hasPointerCapture ??= () => false;
  Element.prototype.releasePointerCapture ??= () => {};
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
});
beforeEach(() => {
  requests = [];
  answers = {
    "marketplace/cities/": [{ id: "c1", name: "Kinshasa", communes: [{ id: "m1", name: "Gombe", city: "c1" }] }],
    "events/categories/": page([CULTURE, SPORT]),
    "events/": page([card()]),
    "events/manage/e1/summary/": { event_id: "e1", ticket_types: [], totals: { issued: 0, checked_in: 0, attendance_rate: 0 }, revenue: null },
  };
  vi.spyOn(apiClient, "get").mockImplementation((async (url: string, config?: { params?: Record<string, unknown> }) => {
    const params = config?.params ?? {};
    requests.push({ url, params });
    const answer = answers[url];
    const value = await (typeof answer === "function" ? answer(params) : answer);
    if (value && typeof value === "object" && "isAxiosError" in value) throw value;
    return { data: value ?? page([]) };
  }) as never);
});
afterEach(() => vi.restoreAllMocks());

const Location = () => <output data-testid="adresse">{useLocation().search}</output>;
const address = () => new URLSearchParams(screen.getByTestId("adresse").textContent ?? "");

const Previous = () => {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Précédent du navigateur</button>;
};
const goBack = () => fireEvent.click(screen.getByRole("button", { name: "Précédent du navigateur" }));

let client: QueryClient;
/** `path` : une adresse, ou l'historique du navigateur dont la dernière est ouverte. */
const renderRoutes = (path: string | string[], routes: ReactNode) => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[path].flat()}>
      <QueryClientProvider client={client}>
        <Routes>
          {routes}
          <Route path="*" element={<p>ailleurs</p>} />
        </Routes>
        <Location />
        <Previous />
      </QueryClientProvider>
    </MemoryRouter>,
  );
};
const renderAt = (path: string | string[], route: string, element: ReactNode) => renderRoutes(path, <Route path={route} element={element} />);

describe("formulaire de l'organisateur", () => {
  const field = () => screen.findByLabelText<HTMLSelectElement>("Catégorie");
  const labels = (select: HTMLSelectElement) => within(select).getAllByRole("option").map((o) => o.textContent);
  const edit = (over: Record<string, unknown> = {}) => {
    answers["events/manage/e1/"] = managed(over);
    return renderAt("/events/manage/e1", "/events/manage/:id", <EventEditor />);
  };
  const save = () => fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));

  it("création : catégories du serveur dans leur ordre, choix envoyé, description de la catégorie affichée", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: managed({ category: ref(CULTURE) }) });
    renderAt("/events/manage/new", "/events/manage/new", <EventEditor />);
    const select = await field();
    await waitFor(() => expect(labels(select)).toEqual(["Aucune", CULTURE.name, SPORT.name]));
    expect(callsTo("events/categories/")).toEqual([{ url: "events/categories/", params: { page_size: 100 } }]);
    expect(select).toHaveAccessibleDescription("Facultative pour un brouillon, à choisir avant de publier.");
    fireEvent.change(select, { target: { value: "k1" } });
    expect(select).toHaveAccessibleDescription(CULTURE.description);

    fireEvent.change(screen.getByLabelText("Titre"), { target: { value: "Grand concert" } });
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Une grande soirée." } });
    fireEvent.change(screen.getByLabelText("Ville"), { target: { value: "c1" } });
    fireEvent.change(screen.getByLabelText("Nom du lieu"), { target: { value: "Salle Démo" } });
    fireEvent.change(screen.getByLabelText("Début"), { target: { value: "2027-01-20T18:00" } });
    fireEvent.change(screen.getByLabelText("Fin"), { target: { value: "2027-01-20T22:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Créer le brouillon" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("events/manage/", expect.objectContaining({ category_id: "k1" })));
  });

  it("brouillon sans catégorie : enregistré sans erreur, `category_id` nul", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: managed() });
    edit();
    expect((await field()).value).toBe("");
    save();
    await waitFor(() => expect(patch).toHaveBeenCalledWith("events/manage/e1/", expect.objectContaining({ category_id: null })));
    expect(await screen.findByText("Modifications enregistrées.")).toBeInTheDocument();
  });

  it("catégorie désactivée déjà portée : affichée, signalée et renvoyée telle quelle ; après publication, plus de choix « Aucune »", async () => {
    const published = managed({ status: "PUBLISHED", category: RETIRED });
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: published });
    edit({ status: "PUBLISHED", category: RETIRED });
    const select = await field();
    await waitFor(() => expect(labels(select)).toEqual([CULTURE.name, SPORT.name, "Privé / familial (n'est plus proposée)"]));
    expect(select.value).toBe("k9");
    fireEvent.change(screen.getByLabelText("Titre"), { target: { value: "Titre corrigé" } });
    save();
    await waitFor(() => expect(patch).toHaveBeenCalledWith("events/manage/e1/", expect.objectContaining({ title: "Titre corrigé", category_id: "k9" })));
  });

  it("événement publié avant les catégories : il peut rester sans catégorie", async () => {
    edit({ status: "PUBLISHED", category: null });
    const select = await field();
    await waitFor(() => expect(labels(select)).toEqual(["Aucune", CULTURE.name, SPORT.name]));
    expect(select.value).toBe("");
  });

  it("panne : catégorie actuelle gardée, « Réessayer » recharge et rend le focus au champ", async () => {
    answers["events/categories/"] = outage();
    edit({ category: ref(SPORT) });
    expect(await screen.findByText("Les catégories n'ont pas pu être chargées.", undefined, { timeout: 10_000 })).toBeInTheDocument();
    const select = await field();
    expect(labels(select)).toEqual(["Aucune", SPORT.name]);
    expect(select.value).toBe("k2");
    answers["events/categories/"] = page([CULTURE, SPORT]);
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => expect(labels(select)).toEqual(["Aucune", CULTURE.name, SPORT.name]));
    await waitFor(() => expect(select).toHaveFocus());
    expect(screen.queryByRole("button", { name: "Réessayer" })).not.toBeInTheDocument();
  });

  it("chargement annoncé, puis référentiel vide expliqué", async () => {
    let release: (value: unknown) => void = () => {};
    answers["events/categories/"] = () => new Promise((resolve) => (release = resolve));
    edit();
    const select = await field();
    await waitFor(() => expect(labels(select)).toEqual(["Chargement des catégories…"]));
    expect(select).toHaveAttribute("aria-busy", "true");
    release(page([]));
    expect(await screen.findByText(/Aucune catégorie n'est proposée pour le moment/)).toBeInTheDocument();
    expect(labels(select)).toEqual(["Aucune"]);
    expect(select).not.toHaveAttribute("aria-busy");
  });

  it("hors ligne sans liste : dit que les catégories viendront au retour du réseau, puis les charge", async () => {
    onlineManager.setOnline(false);
    try {
      renderAt("/events/manage/new", "/events/manage/new", <EventEditor />);
      const select = await field();
      expect(select).toHaveAccessibleDescription("Les catégories se chargeront au retour du réseau.");
      onlineManager.setOnline(true);
      await waitFor(() => expect(labels(select)).toEqual(["Aucune", CULTURE.name, SPORT.name]));
    } finally {
      onlineManager.setOnline(true);
    }
  });

  it("catégorie désactivée pendant la saisie : erreur sur le champ avec focus, liste relue, message effacé au nouveau choix", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue(refusal({ category_id: ["Catégorie inconnue."] }));
    edit();
    const select = await field();
    await waitFor(() => expect(labels(select)).toContain(CULTURE.name));
    fireEvent.change(select, { target: { value: "k1" } });
    answers["events/categories/"] = page([SPORT]);
    save();
    expect(await screen.findByText("La catégorie choisie n'est pas acceptée ou n'est plus proposée. Vérifiez ce champ, puis enregistrez de nouveau.")).toBeInTheDocument();
    expect(select).toBeInvalid();
    expect(select).toHaveFocus();
    expect(select).toHaveAccessibleDescription(expect.stringContaining("La catégorie choisie n'est pas acceptée"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument(); // pas de doublon en bas du formulaire
    await waitFor(() => expect(labels(select)).toEqual(["Aucune", SPORT.name]));
    fireEvent.change(select, { target: { value: "k2" } });
    expect(screen.queryByText(/n'est pas acceptée/)).not.toBeInTheDocument();
    expect(select).toBeValid();
  });

  it.each([
    ["sans catégorie enregistrée, le champ revient à « Aucune »", null, "", null],
    ["le champ revient à la catégorie enregistrée", ref(SPORT), "k2", "k2"],
  ])("catégorie retirée de la liste pendant la saisie, %s : premier envoi retenu, le suivant part sans nouveau choix", async (_name, category, shown, sent) => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: managed({ category }) });
    edit({ category });
    const select = await field();
    await waitFor(() => expect(labels(select)).toContain(CULTURE.name));
    fireEvent.change(select, { target: { value: "k1" } });
    answers["events/categories/"] = page([SPORT]);
    await client.invalidateQueries({ queryKey: ["events", "categories"] }); // relecture en arrière-plan
    await waitFor(() => expect(select.value).toBe(shown));
    expect(select).toBeInvalid();

    save();
    expect(select).toHaveFocus();
    expect(select).toBeInvalid();
    expect(select).toHaveAccessibleDescription(expect.stringContaining("Vérifiez ce champ, puis enregistrez de nouveau."));
    expect(patch).not.toHaveBeenCalled();

    save();
    await waitFor(() => expect(patch).toHaveBeenCalledWith("events/manage/e1/", expect.objectContaining({ category_id: sent })));
    expect(patch).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(select).toBeValid());
  });

  it("refus du serveur puis second envoi sans nouveau choix : retenu lui aussi, le troisième part", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockRejectedValueOnce(refusal({ category_id: ["Catégorie inconnue."] })).mockResolvedValue({ data: managed() });
    edit();
    const select = await field();
    await waitFor(() => expect(labels(select)).toContain(CULTURE.name));
    fireEvent.change(select, { target: { value: "k1" } });
    answers["events/categories/"] = page([SPORT]);
    save();
    await waitFor(() => expect(labels(select)).toEqual(["Aucune", SPORT.name]));
    screen.getByLabelText("Titre").focus();
    save();
    expect(select).toHaveFocus();
    expect(patch).toHaveBeenCalledTimes(1);
    expect(screen.getByText(/Vérifiez ce champ, puis enregistrez de nouveau/)).toBeInTheDocument();
    save();
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(2));
    expect(patch).toHaveBeenLastCalledWith("events/manage/e1/", expect.objectContaining({ category_id: null }));
    await waitFor(() => expect(select).toBeValid());
  });

  it("refus de plusieurs champs : la catégorie sur son champ, le reste en bas", async () => {
    vi.spyOn(apiClient, "patch").mockRejectedValue(refusal({ category_id: ["Catégorie inconnue."], venue_name: ["Nom du lieu refusé."] }));
    edit();
    await field();
    save();
    expect(await screen.findByRole("alert")).toHaveTextContent("Nom du lieu refusé.");
    expect(screen.getByText(/n'est pas acceptée/)).toBeInTheDocument();
  });

  it("publication refusée faute de catégorie : quoi faire, accès direct au champ ; le message part une fois la catégorie enregistrée", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(refusal({ category_id: ["Choisissez une catégorie avant de publier."] }));
    edit();
    const select = await field();
    await waitFor(() => expect(labels(select)).toContain(CULTURE.name));
    fireEvent.click(screen.getByRole("button", { name: "Publier" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choisissez une catégorie avant de publier : sélectionnez-la dans « Informations », enregistrez, puis publiez. Si aucune n'est proposée, la publication attendra qu'il y en ait une.");
    fireEvent.click(screen.getByRole("button", { name: "Choisir une catégorie" }));
    expect(select).toHaveFocus();

    const saved = managed({ category: ref(CULTURE) });
    vi.spyOn(apiClient, "patch").mockResolvedValue({ data: saved });
    answers["events/manage/e1/"] = saved;
    fireEvent.change(select, { target: { value: "k1" } });
    save();
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Publier" })).toBeEnabled();
  });

  it("autre refus de publication : message habituel, sans bouton de catégorie", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(refusal({ detail: "x", code: "organizer_not_public" }, 409));
    edit();
    await field();
    fireEvent.click(screen.getByRole("button", { name: "Publier" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Choisir une catégorie" })).not.toBeInTheDocument();
  });
});

describe("filtre de la liste et du calendrier", () => {
  const open = (search = "") => renderAt(`/events${search}`, "/events", <Events />);
  const filter = () => screen.findByRole("combobox", { name: "Catégorie" });
  const choose = async (name: string) => {
    fireEvent.keyDown(await filter(), { key: "Enter" }); // ouverture au clavier
    fireEvent.click(await screen.findByRole("option", { name }));
  };

  it("choisir une catégorie l'écrit dans l'adresse sans perdre le reste, « Toutes » la retire", async () => {
    open("?organization=11111111-2222-4333-8444-555555555555");
    await waitFor(async () => expect(await filter()).toHaveTextContent("Toutes les catégories"));
    await waitFor(() => expect(callsTo("events/categories/")).toHaveLength(1));
    await choose(SPORT.name);
    await waitFor(() => expect(address().get("category")).toBe("sport-fitness"));
    expect(address().get("organization")).toBe("11111111-2222-4333-8444-555555555555");
    await waitFor(() =>
      expect(callsTo("events/").at(-1)?.params).toEqual({ when: "upcoming", organization: "11111111-2222-4333-8444-555555555555", category: "sport-fitness" }),
    );
    expect(await filter()).toHaveTextContent(SPORT.name);
    await choose("Toutes les catégories");
    await waitFor(() => expect(address().has("category")).toBe(false));
  });

  it("lien partagé : catégorie lue dans l'adresse, cumulée avec gratuit et passés, puis avec la ville du calendrier", async () => {
    answers["events/calendar/"] = { city: { id: "c1", name: "Kinshasa" }, month: "2027-01", timezone: "Africa/Kinshasa", count: 0, days: [] };
    open("?category=culture-divertissement");
    await waitFor(async () => expect(await filter()).toHaveTextContent(CULTURE.name));
    fireEvent.click(screen.getByRole("button", { name: "Gratuits" }));
    fireEvent.click(screen.getByRole("button", { name: "Passés" }));
    await waitFor(() => expect(callsTo("events/").at(-1)?.params).toEqual({ free: "true", when: "past", category: "culture-divertissement" }));
    fireEvent.click(screen.getByRole("button", { name: "Calendrier" }));
    await waitFor(() => expect(callsTo("events/calendar/").at(-1)?.params).toMatchObject({ city: "c1", free: "true", category: "culture-divertissement" }));
    expect(address().get("category")).toBe("culture-divertissement");
  });

  it.each([
    ["liste", "events/", null],
    ["calendrier", "events/calendar/", "Calendrier"],
  ])("catégorie inconnue, %s : retour à toutes les catégories, avec une explication et sans écran d'erreur", async (_name, url, button) => {
    answers[url] = (params: Record<string, unknown>) =>
      params.category ? refusal({ category: ["Catégorie inconnue."] }) : { ...page([card()]), days: [{ date: "2027-01-20", events: [card()] }] };
    open(button ? "?category=inconnue&x=1" : "?category=inconnue");
    if (button) {
      answers["events/"] = page([]);
      fireEvent.click(screen.getByRole("button", { name: button }));
    }
    expect(await screen.findByText(/Cette catégorie n'existe pas ou plus/)).toBeInTheDocument();
    expect(address().has("category")).toBe(false);
    expect(address().get("x")).toBe(button ? "1" : null);
    expect(await screen.findByRole("link", { name: "Concert Démo" })).toBeInTheDocument();
    expect(await filter()).toHaveTextContent("Toutes les catégories");
    expect(screen.queryByRole("button", { name: "Réessayer" })).not.toBeInTheDocument();
    expect(callsTo(url).filter((r) => r.params.category)).toHaveLength(1);
    await choose(CULTURE.name);
    await waitFor(() => expect(screen.queryByText(/Cette catégorie n'existe pas ou plus/)).not.toBeInTheDocument());
  });

  it.each(["?category=", "?category=%20%20"])("catégorie vide dans l'adresse (« %s ») : toutes les catégories, sans message", async (search) => {
    open(search);
    expect(await screen.findByRole("link", { name: "Concert Démo" })).toBeInTheDocument();
    expect(callsTo("events/").at(-1)?.params).toEqual({ when: "upcoming" });
    expect(await filter()).toHaveTextContent("Toutes les catégories");
    expect(screen.queryByText(/Cette catégorie n'existe pas ou plus/)).not.toBeInTheDocument();
  });

  it("catégorie en double dans l'adresse : la première compte, un nouveau choix remplace les deux", async () => {
    open("?category=culture-divertissement&category=sport-fitness");
    await waitFor(async () => expect(await filter()).toHaveTextContent(CULTURE.name));
    expect(callsTo("events/").at(-1)?.params).toMatchObject({ category: "culture-divertissement" });
    await choose(SPORT.name);
    await waitFor(() => expect(address().getAll("category")).toEqual(["sport-fitness"]));
  });

  it("Précédent du navigateur : la catégorie d'avant revient, sans le message d'une catégorie inconnue", async () => {
    answers["events/"] = (params: Record<string, unknown>) => (params.category === "inconnue" ? refusal({ category: ["Catégorie inconnue."] }) : page([card()]));
    renderAt(["/events?category=culture-divertissement", "/events?category=inconnue"], "/events", <Events />);
    expect(await screen.findByText(/Cette catégorie n'existe pas ou plus/)).toBeInTheDocument();
    goBack();
    await waitFor(async () => expect(await filter()).toHaveTextContent(CULTURE.name));
    expect(address().get("category")).toBe("culture-divertissement");
    expect(callsTo("events/").at(-1)?.params).toMatchObject({ category: "culture-divertissement" });
    expect(screen.queryByText(/Cette catégorie n'existe pas ou plus/)).not.toBeInTheDocument();
  });

  it("autre refus 400 ou panne : l'adresse garde la catégorie, « Réessayer » reste proposé", async () => {
    answers["events/"] = refusal({ city: ["Ville inconnue."] });
    open("?category=culture-divertissement");
    expect(await screen.findByRole("button", { name: "Réessayer" })).toBeInTheDocument();
    expect(address().get("category")).toBe("culture-divertissement");
  });

  it("catégorie désactivée mais filtrable : son nom vient des événements trouvés", async () => {
    answers["events/"] = page([card({ category: RETIRED })]);
    open("?category=prive-familial");
    await waitFor(async () => expect(await filter()).toHaveTextContent(RETIRED.name));
  });

  it("référentiel vide : pas de filtre inutile ; panne : liste visible et « Réessayer » sur le filtre", async () => {
    answers["events/categories/"] = page([]);
    const { unmount } = open();
    expect(await screen.findByRole("link", { name: "Concert Démo" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("combobox", { name: "Catégorie" })).not.toBeInTheDocument());
    unmount();

    answers["events/categories/"] = outage();
    open();
    expect(await screen.findByText("Catégories indisponibles.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Concert Démo" })).toBeInTheDocument();
    answers["events/categories/"] = page([CULTURE]);
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => expect(screen.queryByText("Catégories indisponibles.")).not.toBeInTheDocument());
    expect(await filter()).toHaveFocus();
  });
});

describe("retour de la fiche vers la liste", () => {
  const back = () => screen.findByRole("link", { name: "Tous les événements" });

  it("venu de la liste : les filtres de l'adresse reviennent avec le lien", async () => {
    const search = "?organization=11111111-2222-4333-8444-555555555555&category=sport-fitness";
    answers["events/e1/"] = detail();
    renderRoutes(`/events${search}`, [<Route key="liste" path="/events" element={<Events />} />, <Route key="fiche" path="/events/:id" element={<EventDetailPage />} />]);
    fireEvent.click(await screen.findByRole("link", { name: "Concert Démo" }));
    expect(await back()).toHaveAttribute("href", `/events${search}`);
    fireEvent.click(await back());
    expect(await screen.findByRole("combobox", { name: "Catégorie" })).toBeInTheDocument();
    expect(screen.getByTestId("adresse")).toHaveTextContent(search);
  });

  it("ouvert par un lien direct : la liste entière", async () => {
    answers["events/e1/"] = detail();
    renderAt("/events/e1", "/events/:id", <EventDetailPage />);
    expect(await back()).toHaveAttribute("href", "/events");
  });
});

describe("étiquette sur la carte et la fiche", () => {
  it("carte : nom de la catégorie ; rien si elle est nulle ou absente", async () => {
    answers["events/"] = page([card({ category: ref(CULTURE) }), card({ id: "e2", title: "Sans catégorie", category: null }), card({ id: "e3", title: "Serveur antérieur" })]);
    renderAt("/events", "/events", <Events />);
    await screen.findByRole("link", { name: "Concert Démo" });
    const cards = screen.getAllByRole("article");
    expect(within(cards[0]).getByText(CULTURE.name)).toBeInTheDocument();
    expect(within(cards[0]).getByText("Catégorie :")).toBeInTheDocument();
    for (const other of cards.slice(1)) expect(within(other).queryByText("Catégorie :")).not.toBeInTheDocument();
  });

  it("fiche : étiquette, ou aucune étiquette vide", async () => {
    answers["events/e1/"] = detail({ category: ref(SPORT) });
    const { unmount } = renderAt("/events/e1", "/events/:id", <EventDetailPage />);
    expect(await screen.findByText(SPORT.name)).toBeInTheDocument();
    unmount();
    answers["events/e1/"] = detail({ category: null });
    renderAt("/events/e1", "/events/:id", <EventDetailPage />);
    expect(await screen.findByRole("heading", { level: 1, name: "Concert Démo" })).toBeInTheDocument();
    expect(screen.queryByText("Catégorie :")).not.toBeInTheDocument();
  });
});
