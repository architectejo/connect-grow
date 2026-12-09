import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@/i18n";
import type { User } from "@/api/types";
import { BackofficeNav } from "./BackofficeNav";
import { RequireBackoffice, allowFinance } from "./RequireBackoffice";

let auth: { user: User | null; isAuthenticated: boolean; isLoading: boolean };
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("@/components/layout/AppShell", () => ({ AppShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div> }));

const base = { id: "u", email: null, full_name: "A" } as User;
const withStaff = (features: boolean, finance: boolean, is_staff = true): User => ({ ...base, staff: { is_staff, backoffice: { features, finance, finance_export: false } } });
const Where = () => <output data-testid="where">{useLocation().pathname}</output>;

const renderGuard = (allow?: (u: User | null) => boolean) =>
  render(
    <MemoryRouter initialEntries={["/admin/finance"]}>
      <Routes>
        <Route path="/admin/finance" element={<RequireBackoffice allow={allow}><p>Contenu</p></RequireBackoffice>} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );

beforeEach(() => {
  auth = { user: null, isAuthenticated: false, isLoading: false };
});

describe("RequireBackoffice", () => {
  it("renvoie un visiteur à la connexion", () => {
    renderGuard();
    expect(screen.getByTestId("where").textContent).toBe("/login");
  });
  it("affiche l'accès refusé à un compte sans droit", () => {
    auth = { user: withStaff(true, true, false), isAuthenticated: true, isLoading: false };
    renderGuard();
    expect(screen.getByText(/réservé au personnel/)).toBeInTheDocument();
    expect(screen.queryByText("Contenu")).not.toBeInTheDocument();
  });
  it("refuse la finance sans droit finance mais autorise le contenu avec", () => {
    auth = { user: withStaff(true, false), isAuthenticated: true, isLoading: false };
    const { unmount } = renderGuard(allowFinance);
    expect(screen.queryByText("Contenu")).not.toBeInTheDocument();
    unmount();
    auth = { user: withStaff(false, true), isAuthenticated: true, isLoading: false };
    renderGuard(allowFinance);
    expect(screen.getByText("Contenu")).toBeInTheDocument();
  });
});

describe("BackofficeNav", () => {
  it("masque les entrées sans droit", () => {
    auth = { user: withStaff(false, true), isAuthenticated: true, isLoading: false };
    render(<MemoryRouter><BackofficeNav /></MemoryRouter>);
    expect(screen.getByRole("link", { name: "Finance" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Fonctionnalités" })).not.toBeInTheDocument();
  });
});
