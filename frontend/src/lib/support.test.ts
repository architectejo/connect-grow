import { describe, expect, it } from "vitest";
import "@/i18n";
import { supportErrorMessage, validateTicketForm } from "./support";

const axiosError = (status: number, data: unknown) => ({ isAxiosError: true, response: { status, data, headers: {} } });

describe("supportErrorMessage", () => {
  it("traduit les codes du support", () => {
    expect(supportErrorMessage(axiosError(429, { code: "support_too_many_open", detail: "x" }))).toMatch(/plusieurs demandes ouvertes/);
    expect(supportErrorMessage(axiosError(409, { code: "support_ticket_closed" }))).toMatch(/fermée/);
    expect(supportErrorMessage(axiosError(409, { code: "support_too_many_messages" }))).toMatch(/trop de messages/);
    expect(supportErrorMessage(axiosError(404, { detail: "Not found." }))).toMatch(/introuvable/);
  });
});

describe("validateTicketForm", () => {
  const ok = { email: "a@b.cd", category: "OTHER", subject: "Sujet", body: "Texte" };
  it("accepte un formulaire complet", () => {
    expect(validateTicketForm(ok, { guest: true, maxLength: 100 })).toEqual({});
  });
  it("exige l'e-mail d'un visiteur seulement", () => {
    expect(validateTicketForm({ ...ok, email: "" }, { guest: true, maxLength: 100 }).email).toBeDefined();
    expect(validateTicketForm({ ...ok, email: "" }, { guest: false, maxLength: 100 }).email).toBeUndefined();
  });
  it("refuse champs vides et message trop long", () => {
    const e = validateTicketForm({ ...ok, category: "", subject: " ", body: "x".repeat(11) }, { guest: false, maxLength: 10 });
    expect(Object.keys(e).sort()).toEqual(["body", "category", "subject"]);
  });
});
