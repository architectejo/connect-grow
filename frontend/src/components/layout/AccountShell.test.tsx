import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import "@/i18n";
import { centerWhenActive } from "@/lib/scroll";
import { AccountShell } from "./AccountShell";

vi.mock("./AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: { full_name: "A" }, isAuthenticated: true, isLoading: false }) }));
const state = vi.hoisted(() => ({ contexts: [] as { type: string }[] }));
vi.mock("@/contexts/ActiveContextContext", () => ({
  useActiveContext: () => ({ active: { type: "USER", id: "u", name: "A", capabilities: [], confirmed: false }, contexts: state.contexts, unavailable: [] }),
}));
vi.mock("@/hooks/use-account", () => ({ useNotifications: () => ({ data: [] }) }));

const renderShell = (hideMobileNav?: boolean) =>
  render(
    <MemoryRouter>
      <AccountShell hideMobileNav={hideMobileNav}>contenu</AccountShell>
    </MemoryRouter>,
  );

describe("AccountShell", () => {
  it("place « Mes billets » en 3e position de la liste", () => {
    renderShell();
    const links = screen.getAllByRole("link").map((l) => l.getAttribute("href"));
    const mobile = links.slice(links.length / 2);
    expect(mobile.indexOf("/events/tickets")).toBeLessThanOrEqual(2);
  });

  it("« Mes contrôles » seulement pour un membre d'une organisation, quel que soit le profil actif", () => {
    const { unmount } = renderShell();
    expect(screen.queryByRole("link", { name: "Mes contrôles" })).not.toBeInTheDocument();
    unmount();
    state.contexts = [{ type: "USER" }, { type: "ORGANIZATION" }];
    renderShell();
    expect(screen.getAllByRole("link", { name: "Mes contrôles" })[0]).toHaveAttribute("href", "/events/check-ins");
    state.contexts = [];
  });

  it("masque la rangée mobile avec hideMobileNav", () => {
    const withNav = renderShell().container.querySelectorAll("nav").length;
    const without = renderShell(true).container.querySelectorAll("nav").length;
    expect(without).toBe(withNav - 1);
  });

  it("centre l'onglet actif seulement", () => {
    const active = document.createElement("a");
    active.setAttribute("aria-current", "page");
    active.scrollIntoView = vi.fn();
    const other = document.createElement("a");
    other.scrollIntoView = vi.fn();
    centerWhenActive(active);
    centerWhenActive(other);
    expect(active.scrollIntoView).toHaveBeenCalledWith({ inline: "center", block: "nearest" });
    expect(other.scrollIntoView).not.toHaveBeenCalled();
  });
});
