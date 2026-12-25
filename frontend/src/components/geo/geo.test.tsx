import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import apiClient from "@/api/client";
import { useNearMe } from "@/hooks/use-near-me";
import { GeoConsentSection } from "./GeoConsentSection";
import { NearMeControl } from "./NearMeControl";
import { ProvenanceCard } from "./ProvenanceCard";

const auth = vi.hoisted(() => ({ isAuthenticated: true }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));

const wrap = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  );
};

const mockGeolocation = (impl: (ok: PositionCallback, ko: PositionErrorCallback) => void) =>
  Object.defineProperty(navigator, "geolocation", { configurable: true, value: { getCurrentPosition: impl } });

afterEach(() => {
  vi.restoreAllMocks();
  auth.isAuthenticated = true;
});

describe("useNearMe", () => {
  it("invite un visiteur anonyme à se connecter, sans appel réseau", async () => {
    auth.isAuthenticated = false;
    const get = vi.spyOn(apiClient, "get");
    const { result } = renderHook(() => useNearMe(), { wrapper: wrap() });
    await act(() => result.current.activate());
    expect(result.current.issue).toBe("login");
    expect(get).not.toHaveBeenCalled();
  });

  it("ouvre le dialogue sans consentement, puis lit la position après acceptation", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { granted: false, granted_at: null } });
    const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: { granted: true, granted_at: "2026-12-08T10:00:00Z" } });
    mockGeolocation((ok) => ok({ coords: { latitude: -4.32512, longitude: 15.3222 } } as GeolocationPosition));
    const { result } = renderHook(() => useNearMe(), { wrapper: wrap() });
    await act(() => result.current.activate());
    expect(result.current.consentOpen).toBe(true);
    expect(result.current.near).toBeUndefined();
    await act(() => result.current.acceptConsent());
    expect(put).toHaveBeenCalledWith("geo/consent/", { granted: true });
    expect(result.current.near).toBe("-4.3251,15.3222");
    expect(result.current.consentOpen).toBe(false);
  });

  it("signale une position refusée par le navigateur", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { granted: true, granted_at: "x" } });
    mockGeolocation((_ok, ko) => ko({ code: 1 } as GeolocationPositionError));
    const { result } = renderHook(() => useNearMe(), { wrapper: wrap() });
    await act(() => result.current.activate());
    expect(result.current.issue).toBe("denied");
    expect(result.current.near).toBeUndefined();
  });
});

describe("NearMeControl", () => {
  it("affiche le lien de connexion pour un visiteur anonyme", async () => {
    auth.isAuthenticated = false;
    function Host() {
      const nearMe = useNearMe();
      return <NearMeControl nearMe={nearMe} />;
    }
    render(<Host />, { wrapper: wrap() });
    fireEvent.click(screen.getByRole("button", { name: "Près de moi" }));
    expect(await screen.findByText(/Connectez-vous pour trouver/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Se connecter" })).toBeInTheDocument();
  });
});

describe("GeoConsentSection", () => {
  it("lit puis modifie le consentement", async () => {
    vi.spyOn(apiClient, "get").mockResolvedValue({ data: { granted: false, granted_at: null } });
    const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: { granted: true, granted_at: "x" } });
    render(<GeoConsentSection />, { wrapper: wrap() });
    const toggle = await screen.findByRole("switch", { name: /Autoriser l'utilisation de ma position/ });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(put).toHaveBeenCalledWith("geo/consent/", { granted: true }));
  });
});

describe("ProvenanceCard", () => {
  it("affiche les zones et le nombre de zones masquées, sans effectif caché", async () => {
    vi.spyOn(apiClient, "get").mockImplementation(async (url: string) => {
      if (url.startsWith("geo/provenance/")) {
        return { data: { min_count: 10, communes: [{ commune_id: "m1", count: 14 }], cities: [], hidden_zones: 3 } };
      }
      return { data: [{ id: "c1", name: "Kinshasa", communes: [{ id: "m1", name: "Gombe" }] }] };
    });
    render(<ProvenanceCard kind="offer" id="o1" />, { wrapper: wrap() });
    expect(await screen.findByText("3 zones masquées (moins de 10 visiteurs)")).toBeInTheDocument();
    expect(await screen.findByText("Gombe (Kinshasa)")).toBeInTheDocument();
    expect(screen.getByText("14 visiteurs")).toBeInTheDocument();
  });

  it("propose Réessayer en cas d'erreur", async () => {
    vi.spyOn(apiClient, "get").mockRejectedValue({ isAxiosError: true, response: { status: 500, data: {} } });
    render(<ProvenanceCard kind="organization" id="g1" />, { wrapper: wrap() });
    expect(await screen.findByRole("button", { name: /Réessayer/ }, { timeout: 3000 })).toBeInTheDocument();
  });
});
