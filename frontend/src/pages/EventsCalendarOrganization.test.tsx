import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import Events from "./Events";

vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: null, isAuthenticated: false }) }));
afterEach(() => vi.restoreAllMocks());

const ORG = "11111111-2222-4333-8444-555555555555";

describe("Événements : calendrier filtré par organisation", () => {
  it("garde le sélecteur de vue et envoie ?organization= au calendrier", async () => {
    const get = vi.spyOn(apiClient, "get").mockImplementation((async (url: string) => {
      if (url.includes("cities")) return { data: [{ id: "c1", name: "Kinshasa", communes: [] }] };
      if (url.startsWith("pages/organizations/")) return { data: { display_name: "Atelier" } };
      if (url === "events/calendar/") return { data: { days: [] } };
      return { data: { count: 0, next: null, previous: null, results: [] } };
    }) as never);
    render(
      <MemoryRouter initialEntries={[`/events?organization=${ORG}`]}>
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <Events />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Calendrier" }));
    await waitFor(() =>
      expect(get.mock.calls.some(([url, cfg]) => url === "events/calendar/" && (cfg as { params: Record<string, string> }).params.organization === ORG)).toBe(true),
    );
  });
});
