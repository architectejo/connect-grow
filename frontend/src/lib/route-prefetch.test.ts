import { describe, expect, it } from "vitest";
import { prefetchRouteForHref, routeLoaderFor } from "./route-prefetch";

describe("route-prefetch", () => {
  it("trouve le chargeur des pages connues", () => {
    expect(routeLoaderFor("/marketplace")).toBeTypeOf("function");
    expect(routeLoaderFor("/post/abc-123")).toBeTypeOf("function");
    expect(routeLoaderFor("/seller/user/42")).toBeTypeOf("function");
  });

  it("ignore les chemins inconnus ou trop profonds", () => {
    expect(routeLoaderFor("/")).toBeUndefined();
    expect(routeLoaderFor("/post/abc/edit")).toBeUndefined();
    expect(routeLoaderFor("/admin")).toBeUndefined();
  });

  it("ne fait rien pour un lien externe, un ancrage ou une valeur vide", () => {
    expect(() => prefetchRouteForHref("https://exemple.org/marketplace", "http://localhost")).not.toThrow();
    expect(() => prefetchRouteForHref("#contenu", "http://localhost")).not.toThrow();
    expect(() => prefetchRouteForHref(null)).not.toThrow();
  });
});
