import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import "@/i18n";
import { FollowButton } from "./FollowButton";

vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ isAuthenticated: false }) }));
vi.mock("@/hooks/use-follows", () => ({
  useFollowState: () => ({}),
  useFollowToggle: () => ({ follow: {}, unfollow: {} }),
  useNotifyPreference: () => ({}),
}));

describe("FollowButton visiteur", () => {
  it("renvoie vers la connexion en mémorisant la page d'origine", () => {
    render(
      <MemoryRouter initialEntries={["/organizations/abc/public?x=1"]}>
        <FollowButton type="organization" id="abc" name="Org" />
      </MemoryRouter>,
    );
    const href = screen.getByRole("link").getAttribute("href");
    expect(href).toBe(`/login?next=${encodeURIComponent("/organizations/abc/public?x=1")}`);
  });
});
