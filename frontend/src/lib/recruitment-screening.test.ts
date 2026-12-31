import { describe, expect, it } from "vitest";
import i18n from "@/i18n";
import {
  emptyScreeningQuestion,
  fieldMessages,
  moveItem,
  recruitmentErrorMessage,
  screeningDraftsFrom,
  screeningPayload,
  validateScreening,
  withScreeningKind,
  type ScreeningDraft,
} from "./recruitment";

const draft = (over: Partial<ScreeningDraft>): ScreeningDraft => ({ ...emptyScreeningQuestion(), text: "Permis B ?", ...over });

describe("questions de présélection", () => {
  it("donne une clé locale distincte à chaque question, jamais envoyée", () => {
    const a = draft({});
    const b = draft({});
    expect(a.key).not.toBe(b.key);
    expect(screeningPayload([a])[0]).toEqual({ kind: "YES_NO", text: "Permis B ?", required: false });
  });

  it("garde l'identifiant, normalise le texte et ignore les choix vides", () => {
    const [question] = screeningDraftsFrom([{ id: "u1", kind: "SINGLE_CHOICE", text: "Langue ?", required: true, options: ["Lingala", "Swahili"] }]);
    const edited = { ...question, text: "  Langue\n  parlée ? ", options: [...question.options, "  "] };
    expect(screeningPayload([edited])).toEqual([{ id: "u1", kind: "SINGLE_CHOICE", text: "Langue parlée ?", required: true, options: ["Lingala", "Swahili"] }]);
  });

  it("n'envoie aucun choix hors choix unique", () => {
    expect(screeningPayload([draft({ kind: "SHORT_TEXT", options: ["a", "b"] })])[0]).not.toHaveProperty("options");
  });

  it("contrôle la forme : texte, deux choix au moins, aucun doublon à la casse près", () => {
    const empty = draft({ text: "  " });
    const single = draft({ kind: "SINGLE_CHOICE", options: ["Oui", " "] });
    const duplicate = draft({ kind: "SINGLE_CHOICE", options: ["Oui", "OUI"] });
    const valid = draft({});
    expect(validateScreening([empty, single, duplicate, valid])).toEqual({
      [empty.key]: "text",
      [single.key]: "optionsMin",
      [duplicate.key]: "optionsDuplicate",
    });
  });

  it("un choix unique part avec deux choix ; les choix saisis sont conservés", () => {
    const choice = withScreeningKind(draft({}), "SINGLE_CHOICE");
    expect(choice.options).toEqual(["", ""]);
    const back = withScreeningKind(withScreeningKind({ ...choice, options: ["a", "b", "c"] }, "YES_NO"), "SINGLE_CHOICE");
    expect(back.options).toEqual(["a", "b", "c"]);
  });

  it("monte et descend sans sortir de la liste", () => {
    expect(moveItem([1, 2, 3], 1, -1)).toEqual([2, 1, 3]);
    expect(moveItem([1, 2, 3], 1, 1)).toEqual([1, 3, 2]);
    expect(moveItem([1, 2, 3], 0, -1)).toEqual([1, 2, 3]);
    expect(moveItem([1, 2, 3], 2, 1)).toEqual([1, 2, 3]);
  });

  it("rend tous les messages du serveur sur un champ", () => {
    const error = { response: { status: 400, data: { screening_questions: ["Question 1 : a", "Question 2 : b"] } } };
    expect(fieldMessages(error, "screening_questions")).toEqual(["Question 1 : a", "Question 2 : b"]);
    expect(fieldMessages(error, "title")).toEqual([]);
  });

  it.each(["screening_disabled", "screening_questions_locked"])("le code %s a son texte", (code) => {
    const t = i18n.t.bind(i18n);
    expect(recruitmentErrorMessage(t, { response: { status: 409, data: { code } } })).toBe(t(`recruitment.errors.${code}`));
    expect(i18n.exists(`recruitment.errors.${code}`)).toBe(true);
  });
});
