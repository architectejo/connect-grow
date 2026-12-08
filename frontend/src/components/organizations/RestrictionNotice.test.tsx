import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import "@/i18n";
import fr from "@/i18n/locales/fr";
import { RestrictionNotice } from "@/components/common/RestrictionNotice";

const renderNotice = (props: Partial<Parameters<typeof RestrictionNotice>[0]> = {}) =>
  render(
    <MemoryRouter>
      <RestrictionNotice measure="PUBLICATION_BLOCK" organizationId="org-1" canViewDetail {...props} />
    </MemoryRouter>,
  );

describe("RestrictionNotice (E21)", () => {
  it("texte de la mesure, lien « Voir le détail » pour les administrateurs, role=alert, avertissement (jamais destructive)", () => {
    renderNotice();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(fr.errors.restriction.PUBLICATION_BLOCK);
    expect(alert.className).not.toMatch(/destructive/);
    expect(screen.getByRole("link", { name: fr.errors.restriction.seeDetail })).toHaveAttribute("href", "/organizations/org-1/restrictions");
  });

  it("autres rôles : texte « visible des administrateurs », aucun lien", () => {
    renderNotice({ canViewDetail: false });
    expect(screen.getByText(fr.errors.restriction.askAdmin)).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("mesure absente ou inconnue : texte générique ; le notice est focalisable", () => {
    renderNotice({ measure: null });
    expect(screen.getByText(fr.errors.restriction.generic)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveAttribute("tabindex", "-1");
  });
});
