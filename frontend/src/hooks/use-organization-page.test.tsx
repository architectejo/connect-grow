import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { buildPostPayload, fieldErrorMessage, isFieldError, orgPageKeys, useOrganizationPage, useOrganizationPosts, usePublishPost, useSellerReviews } from "./use-organization-page";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const ORG = "11111111-1111-4111-8111-111111111111";
const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
const wrapperFor = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };

afterEach(() => vi.restoreAllMocks());

describe("buildPostPayload", () => {
  it("JSON sans image, espaces de bord retirés", () => {
    expect(buildPostPayload({ body: "  Bonjour  " })).toEqual({ body: "Bonjour" });
  });
  it("multipart avec image", () => {
    const file = new File(["x"], "a.png", { type: "image/png" });
    const payload = buildPostPayload({ body: "Salut", image: file });
    expect(payload).toBeInstanceOf(FormData);
    expect((payload as FormData).get("body")).toBe("Salut");
    expect((payload as FormData).get("image")).toBeInstanceOf(File);
  });
});

describe("erreurs de champ", () => {
  const err = (data: unknown, status = 400) => ({ response: { status, data } });
  it("lit le premier message du champ", () => {
    expect(fieldErrorMessage(err({ body: ["Ce champ est obligatoire."] }), "body")).toBe("Ce champ est obligatoire.");
    expect(isFieldError(err({ image: ["Image invalide."] }))).toBe(true);
  });
  it("un refus (403, 429) n'est pas une erreur de champ", () => {
    expect(isFieldError(err({ detail: "x", code: "DENY_PERMISSION" }, 403))).toBe(false);
    expect(isFieldError(err({ detail: "x", code: "post_limit_reached" }, 429))).toBe(false);
  });
});

describe("lectures", () => {
  it("page publique : URL du contrat", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { context_id: ORG } });
    const { result } = renderHook(() => useOrganizationPage(ORG), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`pages/organizations/${ORG}/`);
  });

  it("fil : première page sans paramètre, puis ?page=2", async () => {
    const post = (id: string) => ({ id, body: "x", image: null, created_at: "2026-12-01T10:00:00Z" });
    const get = vi
      .spyOn(apiClient, "get")
      .mockResolvedValueOnce({ data: { count: 2, next: "http://x/?page=2", previous: null, results: [post("a")] } })
      .mockResolvedValueOnce({ data: { count: 2, next: null, previous: null, results: [post("b")] } });
    const { result } = renderHook(() => useOrganizationPosts(ORG), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith(`pages/organizations/${ORG}/posts/`, { params: undefined });
    expect(result.current.data?.items).toHaveLength(1);
    await act(async () => {
      await result.current.fetchNextPage();
    });
    await waitFor(() => expect(result.current.data?.items.map((p) => p.id)).toEqual(["a", "b"]));
  });

  it("avis : filtre ?seller= de l'organisation", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { count: 0, next: null, previous: null, results: [] } });
    const { result } = renderHook(() => useSellerReviews(ORG), { wrapper: wrapperFor(newClient()) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("interactions/reviews/", { params: { seller: ORG, page: 1 } });
  });

  it("avis : rien n'est lu tant que l'onglet est désactivé", () => {
    const get = vi.spyOn(apiClient, "get");
    renderHook(() => useSellerReviews(ORG, false), { wrapper: wrapperFor(newClient()) });
    expect(get).not.toHaveBeenCalled();
  });
});

describe("usePublishPost", () => {
  it("201 : relit le fil et la page", async () => {
    const client = newClient();
    const spy = vi.spyOn(client, "invalidateQueries");
    vi.spyOn(apiClient, "post").mockResolvedValue({ data: { id: "p" } });
    const { result } = renderHook(() => usePublishPost(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ body: "Salut" });
    });
    expect(spy).toHaveBeenCalledWith({ queryKey: orgPageKeys.posts(ORG) });
  });

  it("403 DENY_PERMISSION : erreur sans relecture du fil", async () => {
    const client = newClient();
    const spy = vi.spyOn(client, "invalidateQueries");
    vi.spyOn(apiClient, "post").mockRejectedValue({ response: { status: 403, data: { detail: "x", code: "DENY_PERMISSION" } } });
    const { result } = renderHook(() => usePublishPost(ORG), { wrapper: wrapperFor(client) });
    await act(async () => {
      await result.current.mutateAsync({ body: "Salut" }).catch(() => undefined);
    });
    expect(spy).not.toHaveBeenCalled();
  });
});
