import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { isCacheableApiContent, isSensitiveIdentityRequest } from "./cache-rules";

const ORG = "11111111-1111-4111-8111-111111111111";
const url = (path: string) => new URL(path, "http://localhost");
const cacheable = (path: string, method = "GET") => isCacheableApiContent({ url: url(path), request: new Request("http://localhost" + path, { method }) });

/** Cycle de vie des organisations (L1-17) : restrictions, fermeture et reprise sont privées, réseau seul, jamais en cache hors ligne. */
describe("règles de cache : restrictions, fermeture et reprise d'une organisation", () => {
  for (const path of [`/api/v1/accounts/organizations/${ORG}/restrictions/`, `/api/v1/accounts/organizations/${ORG}/restrictions/?history=true`, `/api/v1/accounts/organizations/${ORG}/closure/`, `/api/v1/accounts/organizations/${ORG}/resume/`]) {
    it(`${path} : jamais mis en cache, réseau seul`, () => {
      expect(cacheable(path)).toBe(false);
      expect(isSensitiveIdentityRequest({ url: url(path) } as never)).toBe(true);
    });
  }

  it("la règle NetworkOnly de vite.config.ts couvre toujours l'espace privé d'une organisation", () => {
    const config = readFileSync(resolve(process.cwd(), "vite.config.ts"), "utf-8");
    expect(config).toMatch(/isSensitiveIdentityRequest/);
    expect(config).toMatch(/NetworkOnly/);
  });
});
