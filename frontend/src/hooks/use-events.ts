import { useRef } from "react";
import { toast } from "sonner";
import i18n from "@/i18n";
import { isUuid } from "@/lib/organization-filter";
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData, type QueryClient } from "@tanstack/react-query";
import apiClient, { unwrapList } from "@/api/client";
import type {
  CheckInAccepted,
  CheckInInfo,
  MyCheckIn,
  StaffAssignment,
  TicketVerification,
  EventCalendar,
  EventCategory,
  EventDetail,
  EventFilters,
  EventCard,
  EventFormValues,
  EventOrder,
  EventOrderBody,
  EventSummary,
  ManagedEvent,
  Paginated,
  Ticket,
  TicketStatus,
  TicketTypeBody,
  Uuid,
} from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { useTracked } from "@/hooks/use-billing";
import { keepsIdempotencyKey, newIdempotencyKey } from "@/lib/billing";
import { orderNeedsPolling, toRequestBody } from "@/lib/events";
import { apiErrorCode, httpStatus, shouldRetryQuery } from "@/lib/errors";

/**
 * Clés React Query. Le catalogue public (`list`, `calendar`, `detail`) survit au changement de profil ; l'espace
 * organisateur (`manage`) dépend du profil actif et est réinitialisé avec lui (lib/active-context). Commandes et billets
 * sont personnels : jamais sous `manage`, jamais conservés après la sortie de l'écran (`gcTime: 0` pour les billets).
 */
export const eventKeys = {
  all: ["events"] as const,
  list: (filters: EventFilters) => ["events", "list", filters] as const,
  calendar: (city: string, month: string, commune: string, free: string, organization = "", category = "") =>
    ["events", "calendar", city, month, commune, free, organization, category] as const,
  categories: ["events", "categories"] as const,
  detail: (id: Uuid) => ["events", "detail", id] as const,
  order: (id: Uuid) => ["events", "order", id] as const,
  tickets: (status: string) => ["events", "tickets", status] as const,
  manageAll: ["events", "manage"] as const,
  manageLists: ["events", "manage", "list"] as const,
  manageList: (status: string) => ["events", "manage", "list", status] as const,
  manageTrash: ["events", "manage", "trash"] as const,
  manageDetail: (id: Uuid) => ["events", "manage", "detail", id] as const,
  summary: (id: Uuid) => ["events", "manage", "summary", id] as const,
  staff: (id: Uuid) => ["events", "manage", "staff", id] as const,
  /** Personnels, hors de `manage` : ils ne se vident pas au changement de profil. */
  myCheckIns: ["events", "my-check-ins"] as const,
  checkIn: (id: Uuid) => ["events", "check-in", id] as const,
};

const PUBLIC_STALE_TIME = 60 * 1000;
/** Le référentiel change rarement : pas de relecture à chaque écran sur un réseau faible. */
const CATEGORIES_STALE_TIME = 5 * 60 * 1000;

const cleanParams = (filters: object) => Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== undefined && v !== ""));

function nextPage<T>(last: Paginated<T>, pages: Paginated<T>[]) {
  return last.next ? pages.length + 1 : undefined;
}

function dedupe<T extends { id: Uuid }>(pages: Paginated<T>[]): T[] {
  const seen = new Set<Uuid>();
  return pages.flatMap((p) => p.results).filter((item) => !seen.has(item.id) && !!seen.add(item.id));
}

// --- Lectures publiques ---

export function useEvents(filters: EventFilters, enabled = true) {
  return useInfiniteQuery({
    queryKey: eventKeys.list(filters),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<EventCard>>("events/", { params: { ...cleanParams(filters), ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled,
    staleTime: PUBLIC_STALE_TIME,
    retry: shouldRetryQuery,
    select: (data) => ({ events: dedupe(data.pages), count: data.pages[0]?.count ?? 0 }),
  });
}

/** Catégories actives, dans l'ordre du back-office. */
export function useEventCategories() {
  return useQuery({
    queryKey: eventKeys.categories,
    queryFn: async () => unwrapList<EventCategory>((await apiClient.get("events/categories/", { params: { page_size: 100 } })).data),
    staleTime: CATEGORIES_STALE_TIME,
    retry: shouldRetryQuery,
  });
}

/** Calendrier mensuel d'une ville (la ville est obligatoire côté serveur). */
export function useEventCalendar(params: { city: string; month: string; commune?: string; free?: string; organization?: string; category?: string }) {
  const { city, month, commune = "", free = "", organization = "", category = "" } = params;
  return useQuery({
    queryKey: eventKeys.calendar(city, month, commune, free, organization, category),
    queryFn: async () => (await apiClient.get<EventCalendar>("events/calendar/", { params: cleanParams({ city, month, commune, free, organization, category }) })).data,
    enabled: !!city && (!organization || isUuid(organization)),
    staleTime: PUBLIC_STALE_TIME,
    placeholderData: keepPreviousData,
    retry: shouldRetryQuery,
  });
}

export function useEvent(id: Uuid | undefined) {
  return useQuery({
    queryKey: eventKeys.detail(id ?? ""),
    queryFn: async () => (await apiClient.get<EventDetail>(`events/${id}/`)).data,
    enabled: !!id,
    staleTime: 15 * 1000, // les places restantes bougent
    retry: shouldRetryQuery,
  });
}

// --- Achat (connecté, à titre personnel) ---

/**
 * Commande de billets. Une clé d'idempotence par intention (événement, type, quantité et paiement identiques) : gardée
 * tant que l'issue est inconnue (réseau coupé, 429, 5xx) pour rejouer sans double débit, abandonnée après une réponse
 * définitive. Corps et numéro ne vivent qu'en mémoire du composant ; jamais de relance automatique ni de file hors ligne.
 * Le montant n'est jamais envoyé (le serveur le refuse).
 */
export function useCreateOrder(eventId: Uuid) {
  const queryClient = useQueryClient();
  const intent = useRef<{ fingerprint: string; key: string } | null>(null);

  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (body: EventOrderBody) => {
      const fingerprint = JSON.stringify([eventId, body]);
      if (intent.current?.fingerprint !== fingerprint) intent.current = { fingerprint, key: newIdempotencyKey() };
      return (await apiClient.post<EventOrder>(`events/${eventId}/orders/`, body, { headers: { "Idempotency-Key": intent.current.key } })).data;
    },
    onSuccess: () => {
      intent.current = null;
      void queryClient.invalidateQueries({ queryKey: eventKeys.detail(eventId) });
      void queryClient.invalidateQueries({ queryKey: ["events", "tickets"] });
    },
    onError: (error) => {
      if (!keepsIdempotencyKey(error)) intent.current = null;
      // Places ou ventes changées : la fiche se rafraîchit
      void queryClient.invalidateQueries({ queryKey: eventKeys.detail(eventId) });
    },
  });
}

/** Suivi d'une commande : relecture du serveur tant qu'elle est en attente de paiement, 10 minutes au plus. */
export const useOrderTracking = (id: Uuid) => useTracked<EventOrder>(eventKeys.order(id), `events/orders/${id}/`, orderNeedsPolling);

export function useMyTickets(status: TicketStatus | "") {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: eventKeys.tickets(status),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<Ticket>>("events/tickets/", { params: { ...(status ? { status } : {}), ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    gcTime: 0, // le jeton du QR ne reste pas en mémoire une fois l'écran quitté
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

// --- Espace organisateur (profil actif) ---

export function useManagedEvents(status: string, enabled = true) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: eventKeys.manageList(status),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<ManagedEvent>>("events/manage/", { params: { ...(status ? { status } : {}), ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

export function useManagedEvent(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: eventKeys.manageDetail(id ?? ""),
    queryFn: async () => (await apiClient.get<ManagedEvent>(`events/manage/${id}/`)).data,
    enabled: !!id && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

export function useEventSummary(id: Uuid | undefined) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: eventKeys.summary(id ?? ""),
    queryFn: async () => (await apiClient.get<EventSummary>(`events/manage/${id}/summary/`)).data,
    enabled: !!id && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
  });
}

/** Après une écriture : la fiche gérée, la liste, le bilan et la fiche publique sont relus. */
function useAfterWrite() {
  const queryClient = useQueryClient();
  return (event?: ManagedEvent) => {
    if (event) queryClient.setQueryData(eventKeys.manageDetail(event.id), event);
    void queryClient.invalidateQueries({ queryKey: eventKeys.manageAll });
    void queryClient.invalidateQueries({ queryKey: ["events", "list"] });
    void queryClient.invalidateQueries({ queryKey: ["events", "calendar"] });
    if (event) void queryClient.invalidateQueries({ queryKey: eventKeys.detail(event.id) });
  };
}

/** Les listes de l'accueil montrent les événements en ligne. */
const refreshHome = (queryClient: QueryClient) => void queryClient.invalidateQueries({ queryKey: ["home"] });

export function useCreateEvent() {
  const afterWrite = useAfterWrite();
  return useMutation({
    networkMode: "always", // jamais en pause puis envoyée au retour du réseau, au nom du profil actif du moment
    mutationFn: async (values: Partial<EventFormValues>) => (await apiClient.post<ManagedEvent>("events/manage/", toRequestBody(values))).data,
    onSuccess: afterWrite,
  });
}

export function useUpdateEvent(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (values: Partial<EventFormValues>) => (await apiClient.patch<ManagedEvent>(`events/manage/${id}/`, toRequestBody(values))).data,
    onSuccess: afterWrite,
  });
}

/**
 * Retrait de la photo, seul dans la demande : le serveur l'accepte alors même pour un événement annulé ou terminé.
 * Le fichier est effacé : jamais mis en pause pour partir plus tard, au retour du réseau.
 */
export function useRemoveEventPhoto(id: Uuid) {
  const queryClient = useQueryClient();
  const afterWrite = useAfterWrite();
  return useMutation({
    networkMode: "always",
    mutationFn: async () => (await apiClient.patch<ManagedEvent>(`events/manage/${id}/`, { image: null })).data,
    onSuccess: afterWrite,
    onError: () => void queryClient.invalidateQueries({ queryKey: eventKeys.manageDetail(id) }),
  });
}

export function usePublishEvent(id: Uuid) {
  const queryClient = useQueryClient();
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async () => (await apiClient.post<ManagedEvent>(`events/manage/${id}/publish/`)).data,
    onSuccess: (event) => {
      afterWrite(event);
      refreshHome(queryClient);
    },
  });
}

export function usePostponeEvent(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (body: { starts_at: string; ends_at: string }) => (await apiClient.post<ManagedEvent>(`events/manage/${id}/postpone/`, body)).data,
    onSuccess: afterWrite,
  });
}

export function useCancelEvent(id: Uuid) {
  const queryClient = useQueryClient();
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (message: string) => (await apiClient.post<ManagedEvent>(`events/manage/${id}/cancel/`, { message })).data,
    onSuccess: (event) => {
      afterWrite(event);
      refreshHome(queryClient);
    },
  });
}

// --- Corbeille (ECA-06-S7) ---

export function useTrashedEvents(enabled = true) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: eventKeys.manageTrash,
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<ManagedEvent>>("events/manage/trash/", { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: enabled && isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

/** Retire tout de suite la ligne de la corbeille en mémoire : la relecture qui suit peut échouer. */
function dropFromTrash(queryClient: QueryClient, id: Uuid) {
  queryClient.setQueryData<InfiniteData<Paginated<ManagedEvent>>>(eventKeys.manageTrash, (data) =>
    data && { ...data, pages: data.pages.map((page) => ({ ...page, results: page.results.filter((event) => event.id !== id) })) },
  );
}

/**
 * L'événement quitte la liste et les pages publiques. Ses fiches répondent désormais 404 : elles sont retirées du cache
 * sans être relues. Jamais mise en pause hors ligne pour partir plus tard.
 */
export function useTrashEvent(id: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async () => (await apiClient.post<ManagedEvent>(`events/manage/${id}/trash/`)).data,
    onSuccess: () => {
      for (const queryKey of [eventKeys.manageDetail(id), eventKeys.summary(id), eventKeys.detail(id)]) queryClient.removeQueries({ queryKey });
      for (const queryKey of [eventKeys.manageLists, eventKeys.manageTrash, ["events", "list"], ["events", "calendar"]]) {
        void queryClient.invalidateQueries({ queryKey });
      }
      refreshHome(queryClient);
      toast.success(i18n.t("events.trash.moved"));
    },
  });
}

export function useRestoreEvent(id: Uuid) {
  const queryClient = useQueryClient();
  const afterWrite = useAfterWrite();
  return useMutation({
    networkMode: "always",
    mutationFn: async () => (await apiClient.post<ManagedEvent>(`events/manage/${id}/restore/`)).data,
    onSuccess: (event) => {
      dropFromTrash(queryClient, id);
      afterWrite(event);
      refreshHome(queryClient);
      toast.success(i18n.t("events.trash.restored"));
    },
  });
}

/** Suppression définitive, après confirmation à l'écran. Irréversible : jamais différée au retour du réseau. */
export function useDeleteEvent(id: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async () => {
      await apiClient.post(`events/manage/${id}/delete/`, { confirm: true });
    },
    onSuccess: () => {
      dropFromTrash(queryClient, id);
      queryClient.removeQueries({ queryKey: eventKeys.manageDetail(id) });
      void queryClient.invalidateQueries({ queryKey: eventKeys.manageTrash });
      toast.success(i18n.t("events.trash.deleted"));
    },
  });
}

export function useCreateTicketType(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async (body: TicketTypeBody) => (await apiClient.post<ManagedEvent>(`events/manage/${id}/ticket-types/`, body)).data,
    onSuccess: afterWrite,
  });
}

export function useUpdateTicketType(id: Uuid) {
  const afterWrite = useAfterWrite();
  return useMutation({
    mutationFn: async ({ typeId, body }: { typeId: Uuid; body: Partial<TicketTypeBody> }) =>
      (await apiClient.patch<ManagedEvent>(`events/manage/${id}/ticket-types/${typeId}/`, body)).data,
    onSuccess: afterWrite,
  });
}

/** La caméra attend la réponse : un envoi ne reste pas en suspens. Le renvoyer ne crée jamais deux entrées. */
const CHECK_IN_TIMEOUT_MS = 10_000;
/** Relecture de l'écran de contrôle : compteur, retrait d'une désignation, annulation. */
const CHECK_IN_REFRESH_MS = 60_000;

/**
 * Droit d'ouvrir l'écran de contrôle et compteur d'entrées. `gcTime: 0` : une réponse d'une visite précédente (dont un
 * refus) ne décide jamais de l'ouverture. `enabled` faux après un accès perdu : plus aucune relecture.
 */
export function useCheckInInfo(id: Uuid, enabled = true) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: eventKeys.checkIn(id),
    queryFn: async () => (await apiClient.get<CheckInInfo>(`events/manage/${id}/check-in/`)).data,
    enabled: enabled && !!id && isAuthenticated,
    staleTime: 0,
    gcTime: 0,
    // Refus du serveur : plus de relecture périodique
    refetchInterval: (query) => (!enabled || [403, 404].includes(httpStatus(query.state.error) ?? 0) ? false : CHECK_IN_REFRESH_MS),
    retry: shouldRetryQuery,
  });
}

/** Événements que ce compte contrôle par désignation : toujours personnel, quel que soit le profil actif. */
export function useMyCheckIns() {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: eventKeys.myCheckIns,
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<MyCheckIn>>("events/my-check-ins/", { params: pageParam > 1 ? { page: pageParam } : {} })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    // Exception voulue : aucune notification n'avertit la personne désignée, qui revient souvent d'une messagerie
    refetchOnWindowFocus: true,
    retry: shouldRetryQuery,
    select: (data) => {
      const seen = new Set<Uuid>();
      return data.pages.flatMap((p) => p.results).filter((row) => !seen.has(row.event.id) && !!seen.add(row.event.id));
    },
  });
}

// --- Équipe de contrôle (ECA-06-S4) ---

export function useEventStaff(eventId: Uuid) {
  const { isAuthenticated } = useAuth();
  return useInfiniteQuery({
    queryKey: eventKeys.staff(eventId),
    queryFn: async ({ pageParam }) =>
      (await apiClient.get<Paginated<StaffAssignment>>(`events/manage/${eventId}/staff/`, { params: { page_size: 100, ...(pageParam > 1 ? { page: pageParam } : {}) } })).data,
    initialPageParam: 1,
    getNextPageParam: nextPage,
    enabled: isAuthenticated,
    staleTime: 0,
    retry: shouldRetryQuery,
    select: (data) => dedupe(data.pages),
  });
}

/** `201` : désignation créée ; `200` : la personne l'était déjà (renvoi sans danger). Jamais différée ni relancée. */
export function useAssignStaff(eventId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (membershipId: Uuid) => {
      const response = await apiClient.post<StaffAssignment>(`events/manage/${eventId}/staff/`, { membership_id: membershipId });
      return { assignment: response.data, created: response.status === 201 };
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: eventKeys.staff(eventId) });
      void queryClient.invalidateQueries({ queryKey: eventKeys.myCheckIns });
    },
    onError: (error) => {
      const code = apiErrorCode(error);
      if (httpStatus(error) === 404 || code === "event_not_editable") void queryClient.invalidateQueries({ queryKey: eventKeys.manageDetail(eventId) });
      if (code === "event_staff_limit_reached") void queryClient.invalidateQueries({ queryKey: eventKeys.staff(eventId) });
    },
  });
}

export function useRevokeStaff(eventId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (assignmentId: Uuid) => {
      await apiClient.delete(`events/manage/${eventId}/staff/${assignmentId}/`);
    },
    onSuccess: (_data, assignmentId) => {
      // La ligne part tout de suite : la relecture qui suit peut échouer
      queryClient.setQueryData<InfiniteData<Paginated<StaffAssignment>>>(eventKeys.staff(eventId), (data) =>
        data && { ...data, pages: data.pages.map((page) => ({ ...page, results: page.results.filter((row) => row.id !== assignmentId) })) },
      );
      void queryClient.invalidateQueries({ queryKey: eventKeys.staff(eventId) });
      void queryClient.invalidateQueries({ queryKey: eventKeys.myCheckIns });
    },
    onError: (error) => {
      if (httpStatus(error) === 404) void queryClient.invalidateQueries({ queryKey: eventKeys.staff(eventId) });
    },
  });
}

/**
 * Contrôle d'une entrée. Jamais mis en pause hors ligne ni relancé : un scan doit réussir ou échouer tout de suite.
 * Le jeton n'est ni gardé dans le cache des mutations (`gcTime: 0`) ni journalisé.
 */
export function useCheckIn(eventId: Uuid) {
  const queryClient = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (token: string) =>
      (await apiClient.post<CheckInAccepted>(`events/manage/${eventId}/check-in/`, { token }, { timeout: CHECK_IN_TIMEOUT_MS })).data,
    onSuccess: () => {
      // Compteur de la porte avancé sans requête ; la relecture périodique corrige les écarts entre plusieurs portes
      queryClient.setQueryData<CheckInInfo>(eventKeys.checkIn(eventId), (info) => info && { ...info, checked_in: info.checked_in + 1 });
      void queryClient.invalidateQueries({ queryKey: eventKeys.summary(eventId) });
    },
    onError: (error) => {
      void queryClient.invalidateQueries({ queryKey: eventKeys.summary(eventId) });
      // L'événement vient peut-être d'être annulé
      if (apiErrorCode(error) === "ticket_cancelled") void queryClient.invalidateQueries({ queryKey: eventKeys.checkIn(eventId) });
    },
  });
}

/**
 * Vérification d'authenticité d'un billet, en lecture seule : ne consomme pas le billet et ne touche à aucun compteur.
 * Le jeton n'est ni gardé dans le cache (`gcTime: 0`) ni journalisé.
 */
export function useVerifyTicket(eventId: Uuid) {
  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (token: string) =>
      (await apiClient.post<TicketVerification>(`events/manage/${eventId}/verify/`, { token }, { timeout: CHECK_IN_TIMEOUT_MS })).data,
  });
}
