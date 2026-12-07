import { describe, expect, it } from "vitest";
import { availableMetrics, changeKind, classifyExportError, filenameFromDisposition, hasAnyActivity, parseStatsDays } from "./stats";

const axiosError = (status: number, data: unknown = {}) => ({ isAxiosError: true, response: { status, data, headers: {} } });

describe("parseStatsDays", () => {
  it("accepte 7, 30 et 90, sinon 30", () => {
    expect(parseStatsDays("7")).toBe(7);
    expect(parseStatsDays("90")).toBe(90);
    expect(parseStatsDays("15")).toBe(30);
    expect(parseStatsDays(null)).toBe(30);
    expect(parseStatsDays("abc")).toBe(30);
  });
});

describe("changeKind", () => {
  it("distingue hausse, baisse, stabilité, nouveauté et absence de données", () => {
    expect(changeKind({ current: 8, previous: 4, change_percent: 100 })).toBe("up");
    expect(changeKind({ current: 2, previous: 4, change_percent: -50 })).toBe("down");
    expect(changeKind({ current: 4, previous: 4, change_percent: 0 })).toBe("flat");
    expect(changeKind({ current: 5, previous: 0, change_percent: null })).toBe("new");
    expect(changeKind({ current: 0, previous: 0, change_percent: null })).toBe("none");
  });
});

describe("availableMetrics", () => {
  const point = { date: "2026-12-07", views: 1, contacts: 0, shares: 0, favorites: 0 };
  it("omet les abonnés quand la clé est absente (contexte personnel)", () => {
    const c = { current: 0, previous: 0, change_percent: null };
    expect(availableMetrics([point], { views: c, contacts: c, shares: c, favorites: c })).toEqual(["views", "contacts", "shares", "favorites"]);
    expect(availableMetrics([{ ...point, new_followers: 1 }], { views: c, contacts: c, shares: c, favorites: c, new_followers: c })).toContain("new_followers");
  });
});

describe("hasAnyActivity", () => {
  it("est faux quand tous les jours valent zéro", () => {
    expect(hasAnyActivity([{ views: 0 }, { views: 0 }], ["views"])).toBe(false);
    expect(hasAnyActivity([{ views: 0 }, { views: 2 }], ["views"])).toBe(true);
  });
});

describe("classifyExportError", () => {
  it("distingue plan, refus, limite, réseau et autre", async () => {
    expect(await classifyExportError(axiosError(403, { code: "plan_required" }))).toBe("plan");
    expect(await classifyExportError(axiosError(403, { code: "DENY_PERMISSION" }))).toBe("forbidden");
    expect(await classifyExportError(axiosError(429))).toBe("rateLimited");
    expect(await classifyExportError({ isAxiosError: true })).toBe("network");
    expect(await classifyExportError(axiosError(500))).toBe("other");
  });

  it("lit le code dans un corps blob", async () => {
    const blob = new Blob([JSON.stringify({ detail: "x", code: "plan_required" })], { type: "application/json" });
    expect(await classifyExportError(axiosError(403, blob))).toBe("plan");
  });
});

describe("filenameFromDisposition", () => {
  it("lit le nom annoncé, sinon le repli", () => {
    expect(filenameFromDisposition('attachment; filename="statistiques-offer-2026-12-07.csv"', "x.csv")).toBe("statistiques-offer-2026-12-07.csv");
    expect(filenameFromDisposition(undefined, "x.csv")).toBe("x.csv");
    expect(filenameFromDisposition('attachment; filename="../../etc"', "x.csv")).toBe("x.csv");
  });
});
