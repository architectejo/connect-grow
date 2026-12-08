import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { contextsKeys } from "./use-contexts";
import {
  organizationKeys,
  useCreateOrganization,
  useDeleteOrganizationDocument,
  useLeaveOrganization,
  useOrganization,
  useOrganizationDocuments,
  useOrganizationLimits,
  useOrganizationRestrictions,
  useCancelClosure,
  useCancelNameChangeRequest,
  useCreateNameChangeRequest,
  useNameChangeRequests,
  useUploadNameChangeDocument,
  useRequestClosure,
  useResumeOrganization,
  useUpdateOrganization,
  useUploadOrganizationDocument,
} from "./use-organizations";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const ORG = "11111111-1111-4111-8111-111111111111";
const DOC = "22222222-2222-4222-8222-222222222222";
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const wrapperFor = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };

describe("hooks d'organisation", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lit les limites, le détail interne et les pièces aux chemins du contrat", async () => {
    const get = vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => ({
      data: url.endsWith("kyc/documents/") ? { count: 0, next: null, previous: null, results: [] } : { id: ORG },
    }));
    const wrapper = wrapperFor(newClient());
    renderHook(() => useOrganizationLimits(), { wrapper });
    renderHook(() => useOrganization(ORG), { wrapper });
    const docs = renderHook(() => useOrganizationDocuments(ORG), { wrapper });
    await waitFor(() => expect(docs.result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("accounts/organizations/limits/");
    expect(get).toHaveBeenCalledWith(`accounts/organizations/${ORG}/internal/`);
    expect(get).toHaveBeenCalledWith(`accounts/organizations/${ORG}/kyc/documents/`);
  });

  it("ne lit pas les pièces quand la lecture est désactivée (rôle sans org.verification_submit)", () => {
    const get = vi.spyOn(apiClient, "get");
    const docs = renderHook(() => useOrganizationDocuments(ORG, { enabled: false }), { wrapper: wrapperFor(newClient()) });
    expect(get).not.toHaveBeenCalled();
    expect(docs.result.current.fetchStatus).toBe("idle");
  });

  it("ne lit rien sans identifiant", () => {
    const get = vi.spyOn(apiClient, "get");
    renderHook(() => useOrganization(undefined), { wrapper: wrapperFor(newClient()) });
    expect(get).not.toHaveBeenCalled();
  });

  it("création : POST, puis cache du détail et rechargement de la liste des profils", async () => {
    const created = { id: ORG, name: "Aide Kin" };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: created });
    const client = newClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useCreateOrganization(), { wrapper: wrapperFor(client) });
    await act(() => result.current.mutateAsync({ name: "Aide Kin", org_type: "ONG" }));
    expect(post).toHaveBeenCalledWith("accounts/organizations/", { name: "Aide Kin", org_type: "ONG" });
    expect(client.getQueryData(organizationKeys.internal(ORG))).toEqual(created);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: contextsKeys.all });
  });

  it("modification : PATCH sur l'organisation", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { id: ORG } });
    const { result } = renderHook(() => useUpdateOrganization(ORG), { wrapper: wrapperFor(newClient()) });
    await act(() => result.current.mutateAsync({ description: "Texte" }));
    expect(patch).toHaveBeenCalledWith(`accounts/organizations/${ORG}/`, { description: "Texte" });
  });

  it("fermeture : POST closure/ avec motif et mot de passe ; sortie du profil actif AVANT le rechargement des profils", async () => {
    const order: string[] = [];
    const response = { organization_id: ORG, lifecycle_status: "CLOSING", closure_effective_at: "2026-12-20T10:00:00Z", pending_obligations: [] };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: response });
    const client = newClient();
    vi.spyOn(client, "invalidateQueries").mockImplementation(async () => {
      order.push("invalidate");
    });
    const { result } = renderHook(() => useRequestClosure(ORG, () => order.push("before")), { wrapper: wrapperFor(client) });
    let data: unknown;
    await act(async () => {
      data = await result.current.mutateAsync({ reason_code: "activity_ended", password: "secret-1" });
    });
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/closure/`, { confirm: true, password: "secret-1", reason_code: "activity_ended" });
    expect(data).toEqual(response);
    expect(order).toEqual(["before", "invalidate"]);
  });

  it("fermeture : action sensible, jamais mise en pause hors ligne, jamais relancée, mot de passe non conservé", async () => {
    const client = newClient();
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "reauthentication_failed" } } });
    const { result } = renderHook(() => useRequestClosure(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ reason_code: "other", password: "mauvais" }).catch(() => undefined);
    });
    const mutation = client.getMutationCache().getAll()[0];
    expect(mutation?.options.networkMode).toBe("always");
    expect(mutation?.options.retry).toBe(false);
    expect(mutation?.options.gcTime).toBe(0);
    expect(apiClient.post).toHaveBeenCalledTimes(1);
  });

  it("annulation : DELETE closure/ sans corps ni mot de passe, profils rechargés", async () => {
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: { organization_id: ORG, lifecycle_status: "ACTIVE", closure_effective_at: null, pending_obligations: [] } });
    const client = newClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useCancelClosure(ORG), { wrapper: wrapperFor(client) });
    await act(() => result.current.mutateAsync());
    expect(del).toHaveBeenCalledWith(`accounts/organizations/${ORG}/closure/`);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: contextsKeys.all });
  });

  it("reprise d'activité : POST resume/ {confirm: true}, détail mis à jour dans le cache, profils rechargés", async () => {
    const internal = { id: ORG, lifecycle: { status: "ACTIVE" } };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: internal });
    const client = newClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useResumeOrganization(ORG), { wrapper: wrapperFor(client) });
    await act(() => result.current.mutateAsync());
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/resume/`, { confirm: true });
    expect(client.getQueryData(organizationKeys.internal(ORG))).toEqual(internal);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: contextsKeys.all });
    expect(client.getMutationCache().getAll()[0]?.options.networkMode).toBe("always");
  });

  it("restrictions : effectives par défaut, historique à la demande (`history=true`), aucune requête si désactivé", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [] } });
    const wrapper = wrapperFor(newClient());
    const off = renderHook(() => useOrganizationRestrictions(ORG, { enabled: false }), { wrapper });
    expect(off.result.current.fetchStatus).toBe("idle");
    expect(get).not.toHaveBeenCalled();
    const active = renderHook(() => useOrganizationRestrictions(ORG), { wrapper });
    await waitFor(() => expect(active.result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenLastCalledWith(`accounts/organizations/${ORG}/restrictions/`, { params: {} });
    const past = renderHook(() => useOrganizationRestrictions(ORG, { history: true }), { wrapper });
    await waitFor(() => expect(past.result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenLastCalledWith(`accounts/organizations/${ORG}/restrictions/`, { params: { history: "true" } });
  });

  it("départ : POST leave/, détail retiré du cache, profils rechargés après la sortie du profil actif", async () => {
    const order: string[] = [];
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ status: 204, data: "" });
    const client = newClient();
    client.setQueryData(organizationKeys.internal(ORG), { id: ORG });
    vi.spyOn(client, "invalidateQueries").mockImplementation(async () => {
      order.push("invalidate");
    });
    const { result } = renderHook(() => useLeaveOrganization(ORG, () => order.push("before")), { wrapper: wrapperFor(client) });
    await act(() => result.current.mutateAsync());
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/leave/`);
    expect(client.getQueryData(organizationKeys.internal(ORG))).toBeUndefined();
    expect(order).toEqual(["before", "invalidate"]);
  });

  it("dépôt d'une pièce : multipart document_type + file, jamais d'autre champ", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: DOC } });
    const { result } = renderHook(() => useUploadOrganizationDocument(ORG), { wrapper: wrapperFor(newClient()) });
    const file = new File(["%PDF"], "rccm.pdf", { type: "application/pdf" });
    await act(() => result.current.mutateAsync({ type: "RCCM", file }));
    const [url, body] = post.mock.calls[0] as [string, FormData];
    expect(url).toBe(`accounts/organizations/${ORG}/kyc/documents/`);
    expect(body).toBeInstanceOf(FormData);
    expect([...body.keys()].sort()).toEqual(["document_type", "file"]);
    expect(body.get("document_type")).toBe("RCCM");
  });

  it("suppression d'une pièce : DELETE sur la pièce de l'organisation", async () => {
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ status: 204 });
    const { result } = renderHook(() => useDeleteOrganizationDocument(ORG), { wrapper: wrapperFor(newClient()) });
    await act(() => result.current.mutateAsync(DOC));
    expect(del).toHaveBeenCalledWith(`accounts/organizations/${ORG}/kyc/documents/${DOC}/`);
  });

  it("une pièce déposée relance la lecture de l'état de vérification et des pièces", async () => {
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: DOC } });
    const client = newClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useUploadOrganizationDocument(ORG), { wrapper: wrapperFor(client) });
    await act(() => result.current.mutateAsync({ type: "RCCM", file: new File(["x"], "a.pdf") }));
    const keys = invalidate.mock.calls.map(([filter]) => JSON.stringify((filter as { queryKey: unknown }).queryKey));
    expect(keys).toEqual(
      expect.arrayContaining([
        JSON.stringify(organizationKeys.verification(ORG)),
        JSON.stringify(organizationKeys.documents(ORG)),
        JSON.stringify(organizationKeys.internal(ORG)),
      ]),
    );
  });
});

describe("demande de modification du nom (hooks)", () => {
  afterEach(() => vi.restoreAllMocks());
  const REQ = "33333333-3333-4333-8333-333333333333";

  it("liste, création, annulation et dépôt de pièce aux chemins du contrat", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [] } });
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: REQ } });
    const wrapper = wrapperFor(newClient());
    const list = renderHook(() => useNameChangeRequests(ORG), { wrapper });
    await waitFor(() => expect(list.result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`accounts/organizations/${ORG}/name-change-requests/`, { params: { page_size: 5 } });

    const create = renderHook(() => useCreateNameChangeRequest(ORG), { wrapper });
    const body = { change_type: "TYPO_CORRECTION", proposed_display_name: "A", proposed_legal_name: "", reason_code: "typo", note: "", confirm: true, password: "pw" } as const;
    await act(async () => {
      await create.result.current.mutateAsync(body);
    });
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/name-change-requests/`, body);

    const cancel = renderHook(() => useCancelNameChangeRequest(ORG), { wrapper });
    await act(async () => {
      await cancel.result.current.mutateAsync(REQ);
    });
    expect(post).toHaveBeenCalledWith(`accounts/organizations/${ORG}/name-change-requests/${REQ}/cancel/`);

    const upload = renderHook(() => useUploadNameChangeDocument(ORG), { wrapper });
    await act(async () => {
      await upload.result.current.mutateAsync({ requestId: REQ, type: "NAME_CHANGE_PROOF", file: new File(["x"], "p.pdf", { type: "application/pdf" }) });
    });
    const form = post.mock.calls.at(-1)![1] as FormData;
    expect(post.mock.calls.at(-1)![0]).toBe(`accounts/organizations/${ORG}/kyc/documents/`);
    expect(form.get("name_change_request_id")).toBe(REQ);
    expect(form.get("document_type")).toBe("NAME_CHANGE_PROOF");
  });

  it("aucune lecture quand la capacité manque ; pas de requête sans le droit", () => {
    const get = vi.spyOn(apiClient, "get");
    renderHook(() => useNameChangeRequests(ORG, { enabled: false }), { wrapper: wrapperFor(newClient()) });
    expect(get).not.toHaveBeenCalled();
  });
});
