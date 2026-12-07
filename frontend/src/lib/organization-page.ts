/** Droit de publier : la capacité `offer.edit` du profil de l'organisation. Le serveur reste juge (403 traité). */
export const canPostIn = (contexts: { type: string; id: string; capabilities: string[] }[], orgId: string) =>
  contexts.some((c) => c.type === "ORGANIZATION" && c.id === orgId && c.capabilities.includes("offer.edit"));
