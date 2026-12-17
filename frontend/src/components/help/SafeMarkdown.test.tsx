import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import "@/i18n";
import { SafeMarkdown } from "./SafeMarkdown";

describe("SafeMarkdown", () => {
  it("rend titres, gras, liste et lien sûr", () => {
    render(<SafeMarkdown source={"# Démarrer\n\nVoir **ceci**.\n\n- un\n- deux\n\n[site](https://exemple.cd)"} />);
    expect(screen.getByRole("heading", { name: "Démarrer" })).toBeInTheDocument();
    expect(screen.getByText("ceci").tagName).toBe("STRONG");
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "site" })).toHaveAttribute("href", "https://exemple.cd");
  });
  it("n'injecte aucune balise <script> et neutralise javascript:", () => {
    const { container } = render(<SafeMarkdown source={"<script>alert(1)</script> <img src=x onerror=alert(1)>\n\n[piège](javascript:alert(1))"} />);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(container.textContent).toContain("<script>alert(1)</script>");
    expect(container.textContent).toContain("piège");
  });
});

describe("SafeMarkdown : textes légaux (ECA-04)", () => {
  it("rend titres, liste, tableau défilant et citation en encadré", () => {
    const source = "# CGU\n\n## 1. Objet\n\n- un\n- deux\n\n| Donnée | Durée |\n|---|---|\n| Compte | 1 an |\n\n> ⚖️ À valider par un juriste : âge minimum.";
    const { container } = render(<SafeMarkdown source={source} />);
    expect(screen.getByRole("heading", { name: "CGU" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "1. Objet" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    const region = screen.getByRole("region", { name: /Tableau/ });
    expect(region).toHaveClass("overflow-x-auto");
    expect(region).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("columnheader", { name: "Donnée" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "1 an" })).toBeInTheDocument();
    const aside = container.querySelector("aside");
    expect(aside).toHaveTextContent("À valider par un juriste : âge minimum.");
  });
});
