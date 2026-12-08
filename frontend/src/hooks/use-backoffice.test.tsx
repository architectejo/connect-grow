import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { useFeatureSwitches, useFinanceDashboard, useToggleFeature } from "./use-backoffice";
import { STEP_UP_CANCELLED, useStepUp } from "./use-step-up";

const wrapper = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return { Wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> };
};
const stepUpError = { isAxiosError: true, response: { status: 403, data: { code: "second_factor_required" }, headers: {} } };
afterEach(() => vi.restoreAllMocks());

describe("hooks back-office", () => {
  it("liste les interrupteurs", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: { results: [{ key: "jobs", label: "Emplois", enabled: true }] } });
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useFeatureSwitches(), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("backoffice/features/");
    expect(result.current.data).toHaveLength(1);
  });

  it("bascule par PATCH", async () => {
    const patch = vi.spyOn(apiClient, "patch").mockResolvedValue({ data: { key: "jobs", label: "Emplois", enabled: false } });
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useToggleFeature(), { wrapper: Wrapper });
    result.current.mutate({ key: "jobs", enabled: false });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(patch).toHaveBeenCalledWith("backoffice/features/jobs/", { enabled: false });
  });

  it("lit le tableau finance avec la période", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: {} });
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useFinanceDashboard("2026-01-01", "2026-01-31", "month"), { wrapper: Wrapper });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(get).toHaveBeenCalledWith("backoffice/finance/dashboard/", { params: { from: "2026-01-01", to: "2026-01-31", group_by: "month" } });
  });
});

function Harness({ action, onDone }: { action: () => Promise<string>; onDone: (r: unknown) => void }) {
  const { run, dialog } = useStepUp();
  return (
    <>
      <button onClick={() => run(action).then(onDone, onDone)}>go</button>
      {dialog}
    </>
  );
}

describe("step-up", () => {
  it("ouvre le dialogue, confirme avec le code puis rejoue l'action", async () => {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { active: true, valid_until: "x" } });
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: {} });
    const action = vi.fn().mockRejectedValueOnce(stepUpError).mockResolvedValueOnce("ok");
    const onDone = vi.fn();
    const { Wrapper } = wrapper();
    render(<Harness action={action} onDone={onDone} />, { wrapper: Wrapper });
    fireEvent.click(screen.getByText("go"));
    expect(await screen.findByText("Confirmez votre identité")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Envoyer le code" }));
    const input = await screen.findByLabelText("Code reçu par SMS");
    fireEvent.change(input, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirmer" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith("ok"));
    expect(post).toHaveBeenCalledWith("backoffice/step-up/request/");
    expect(post).toHaveBeenCalledWith("backoffice/step-up/confirm/", { code: "123456" });
    expect(action).toHaveBeenCalledTimes(2);
  });

  it("affiche l'erreur no_phone et permet d'annuler", async () => {
    vi.spyOn(apiClient, "post").mockRejectedValue({ isAxiosError: true, response: { status: 409, data: { code: "no_phone" }, headers: {} } });
    const action = vi.fn().mockRejectedValueOnce(stepUpError);
    const onDone = vi.fn();
    const { Wrapper } = wrapper();
    render(<Harness action={action} onDone={onDone} />, { wrapper: Wrapper });
    fireEvent.click(screen.getByText("go"));
    fireEvent.click(await screen.findByRole("button", { name: "Envoyer le code" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Aucun numéro de téléphone");
    fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(STEP_UP_CANCELLED));
    expect(action).toHaveBeenCalledTimes(1);
  });

  it("ne rejoue pas une autre erreur", async () => {
    const action = vi.fn().mockRejectedValue(new Error("boom"));
    const onDone = vi.fn();
    const { Wrapper } = wrapper();
    render(<Harness action={action} onDone={onDone} />, { wrapper: Wrapper });
    fireEvent.click(screen.getByText("go"));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(screen.queryByText("Confirmez votre identité")).toBeNull();
  });
});
