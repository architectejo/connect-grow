import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { jobKeys, useApplyToJob, useMyApplication, useWithdrawApplication } from "./use-jobs";
import { tenderKeys, useMySubmission, useOrgSubmissions, useSubmitBid, useWithdrawBid } from "./use-tenders";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: true }) }));

const ID = "11111111-1111-4111-8111-111111111111";
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const wrapperFor = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
const file = new File(["%PDF-1.4"], "cv.pdf", { type: "application/pdf" });
const httpError = (status: number, data: unknown) => Object.assign(new Error("http"), { response: { status, data } });

afterEach(() => vi.restoreAllMocks());

describe("useMyApplication", () => {
  it("vaut null quand je n'ai pas postulé (404 application_not_found)", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue(httpError(404, { detail: "x", code: "application_not_found" }));
    const { result } = renderHook(() => useMyApplication(ID), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data).toBeNull();
  });
  it("une autre erreur reste une erreur", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue(httpError(500, {}));
    const { result } = renderHook(() => useMyApplication(ID), { wrapper: wrapperFor(newClient()) });
    // Une panne serveur est relancée une fois, après environ 1 s : le délai par défaut (1 s) ne suffit pas.
    await waitFor(() => expect(result.current.isError).toBe(true), { timeout: 3000 });
  });
});

describe("useApplyToJob", () => {
  it("envoie un multipart (CV, message, consentement) puis garde la candidature en cache", async () => {
    const application = { id: "a1", offer: { id: ID }, status: "RECEIVED" };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: application, status: 201 });
    const client = newClient();
    const { result } = renderHook(() => useApplyToJob(ID), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ message: "Bonjour", consent: true, cv: file });
    });
    const [url, body] = post.mock.calls[0] as [string, FormData];
    expect(url).toBe(`jobs/offers/${ID}/apply/`);
    expect(body).toBeInstanceOf(FormData);
    expect(body.get("consent")).toBe("true");
    expect(body.get("cv")).toBeInstanceOf(File);
    expect(client.getQueryData(jobKeys.myApplication(ID))).toEqual(application);
  });
  it("sur 409 already_applied, relit l'état de ma candidature et ne relance pas", async () => {
    const post = vi.spyOn(apiClient, "post").mockRejectedValue(httpError(409, { detail: "x", code: "already_applied" }));
    const client = newClient();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const { result } = renderHook(() => useApplyToJob(ID), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ message: "", consent: true, cv: file }).catch(() => undefined);
    });
    expect(post).toHaveBeenCalledTimes(1);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: jobKeys.myApplication(ID) });
  });
});

describe("useWithdrawApplication", () => {
  it("retire la candidature par POST et met à jour la fiche", async () => {
    const withdrawn = { id: "a1", offer: { id: ID }, status: "WITHDRAWN", cv_url: null };
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: withdrawn });
    const client = newClient();
    const { result } = renderHook(() => useWithdrawApplication(), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync("a1");
    });
    expect(post).toHaveBeenCalledWith("jobs/applications/a1/withdraw/");
    expect((client.getQueryData(jobKeys.myApplication(ID)) as { status: string }).status).toBe("WITHDRAWN");
  });
});

describe("useSubmitBid", () => {
  const draft = { amount: "4500,50", currency: "USD" as const, note: "", document: file };
  it("201 : dépôt ; 200 : remplacement, et l'accusé du serveur est mis en cache", async () => {
    const receipt = { id: "s1", receipt_reference: "SOU-3F9A1C2B7D" };
    const post = vi.spyOn(apiClient, "post").mockResolvedValueOnce({ data: receipt, status: 201 }).mockResolvedValueOnce({ data: receipt, status: 200 });
    const client = newClient();
    const { result } = renderHook(() => useSubmitBid(ID), { wrapper: wrapperFor(client) });
    let first: { replaced: boolean } | undefined;
    let second: { replaced: boolean } | undefined;
    await act(async () => {
      first = await result.current.mutateAsync(draft);
    });
    await act(async () => {
      second = await result.current.mutateAsync(draft);
    });
    expect(first?.replaced).toBe(false);
    expect(second?.replaced).toBe(true);
    const body = post.mock.calls[0][1] as FormData;
    expect(post.mock.calls[0][0]).toBe(`tenders/${ID}/submissions/`);
    expect(body.get("amount")).toBe("4500.50");
    expect(client.getQueryData(tenderKeys.mySubmission(ID))).toEqual(receipt);
  });
  it("un échec ne montre aucun accusé : rien n'est mis en cache", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue(httpError(409, { detail: "x", code: "tender_closed" }));
    const client = newClient();
    const { result } = renderHook(() => useSubmitBid(ID), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync(draft).catch(() => undefined);
    });
    expect(client.getQueryData(tenderKeys.mySubmission(ID))).toBeUndefined();
  });
});

describe("useWithdrawBid et useMySubmission", () => {
  it("retire par DELETE puis vide la soumission en cache", async () => {
    const del = vi.spyOn(apiClient, "delete").mockResolvedValue({ status: 204 });
    const client = newClient();
    client.setQueryData(tenderKeys.mySubmission(ID), { id: "s1" });
    const { result } = renderHook(() => useWithdrawBid(ID), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync();
    });
    expect(del).toHaveBeenCalledWith(`tenders/${ID}/my-submission/`);
    expect(client.getQueryData(tenderKeys.mySubmission(ID))).toBeNull();
  });
  it("404 submission_not_found : pas de soumission (null) ; désactivé en profil personnel", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValue(httpError(404, { detail: "x", code: "submission_not_found" }));
    const { result } = renderHook(() => useMySubmission(ID), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(result.current.data).toBeNull();
    get.mockClear();
    renderHook(() => useMySubmission(ID, false), { wrapper: wrapperFor(newClient()) });
    expect(get).not.toHaveBeenCalled();
  });
});

describe("useOrgSubmissions", () => {
  it("403 submissions_sealed : erreur lisible, jamais relancée", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValue(httpError(403, { detail: "x", code: "submissions_sealed", submissions_count: 3, closes_at: "2026-12-12T17:00:00+01:00" }));
    const client = new QueryClient();
    const { result } = renderHook(() => useOrgSubmissions(ID, ID), { wrapper: wrapperFor(client) });
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(get).toHaveBeenCalledTimes(1);
    expect(get.mock.calls[0][0]).toBe(`tenders/organizations/${ID}/tenders/${ID}/submissions/`);
  });
});
