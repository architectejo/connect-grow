import { describe, expect, it } from "vitest";
import { isCacheableApiContent, isSensitiveIdentityRequest } from "./cache-rules";

const ORG = "11111111-1111-4111-8111-111111111111";
const url = (path: string) => new URL(path, "http://localhost");

/** Noms proposés et justificatifs d'une demande de changement de nom : privés, réseau seul (règle 10). */
describe("règles de cache : demandes de modification du nom", () => {
  for (const path of [`/api/v1/accounts/organizations/${ORG}/name-change-requests/`, `/api/v1/accounts/organizations/${ORG}/name-change-requests/?page_size=5`, `/api/v1/accounts/organizations/${ORG}/name-change-requests/abc/cancel/`]) {
    it(`${path} : jamais en cache`, () => {
      expect(isCacheableApiContent({ url: url(path), request: new Request("http://localhost" + path) })).toBe(false);
      expect(isSensitiveIdentityRequest({ url: url(path) } as never)).toBe(true);
    });
  }
});
