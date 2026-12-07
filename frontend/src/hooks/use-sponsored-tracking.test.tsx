import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import type { SponsoredSlot } from "@/api/types";
import { SponsoredCard } from "@/components/billing/SponsoredResults";

type Callback = (entries: Partial<IntersectionObserverEntry>[]) => void;
let callbacks: Callback[] = [];
let fetchMock: ReturnType<typeof vi.fn>;

const slot: SponsoredSlot = {
  sponsored: true,
  label: "Sponsorisé",
  promotion_id: "p1",
  tracking_token: "signed-token",
  target_type: "OFFER",
  target_id: "o1",
  title: "Générateur 5 kVA",
  image_url: null,
};

const renderCard = (value: SponsoredSlot = slot) =>
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <SponsoredCard slot={value} />
      </QueryClientProvider>
    </MemoryRouter>,
  );

const bodies = () => fetchMock.mock.calls.map(([, init]) => JSON.parse(init.body as string) as { type: string; tokens: string[] });

beforeEach(() => {
  callbacks = [];
  fetchMock = vi.fn().mockResolvedValue({ status: 204 });
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(cb: Callback) {
        callbacks.push(cb);
      }
      observe() {}
      disconnect() {}
      unobserve() {}
    },
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("comptage d'une carte Sponsorisé", () => {
  it("n'envoie rien à la simple réception de la liste, puis un seul affichage quand la carte est réellement visible", () => {
    renderCard();
    expect(fetchMock).not.toHaveBeenCalled();
    callbacks[0]([{ isIntersecting: true, intersectionRatio: 0.2 }]);
    expect(fetchMock).not.toHaveBeenCalled();
    callbacks[0]([{ isIntersecting: true, intersectionRatio: 0.8 }]);
    callbacks[0]([{ isIntersecting: true, intersectionRatio: 1 }]);
    expect(bodies()).toEqual([{ type: "impression", tokens: ["signed-token"] }]);
  });

  it("envoie le clic à l'ouverture, après l'affichage, sans attendre de réponse", () => {
    renderCard();
    callbacks[0]([{ isIntersecting: true, intersectionRatio: 1 }]);
    const link = screen.getByRole("link", { name: "Générateur 5 kVA" });
    fireEvent.click(link); // la navigation reste celle du routeur : le comptage n'attend rien
    expect(bodies().map((b) => b.type)).toEqual(["impression", "click"]);
  });

  it("un clic sans affichage préalable envoie d'abord l'affichage", () => {
    renderCard();
    fireEvent.click(screen.getByRole("link", { name: "Générateur 5 kVA" }));
    expect(bodies().map((b) => b.type)).toEqual(["impression", "click"]);
  });

  it("ignore l'échec du comptage : la navigation et l'affichage ne sont pas touchés", async () => {
    fetchMock.mockRejectedValue(new Error("réseau"));
    renderCard();
    expect(() => fireEvent.click(screen.getByRole("link", { name: "Générateur 5 kVA" }))).not.toThrow();
    expect(screen.getByRole("link", { name: "Générateur 5 kVA" })).toBeInTheDocument();
  });

  it("sans jeton, rien n'est envoyé, et la carte reste libellée Sponsorisé", () => {
    renderCard({ ...slot, tracking_token: undefined });
    fireEvent.click(screen.getByRole("link", { name: "Générateur 5 kVA" }));
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByText("Sponsorisé")).toBeInTheDocument();
  });

  it("n'écrit rien en stockage local", () => {
    const set = vi.spyOn(Storage.prototype, "setItem");
    renderCard();
    callbacks[0]([{ isIntersecting: true, intersectionRatio: 1 }]);
    fireEvent.click(screen.getByRole("link", { name: "Générateur 5 kVA" }));
    expect(set).not.toHaveBeenCalled();
    set.mockRestore();
  });
});
