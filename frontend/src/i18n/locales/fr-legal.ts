// Textes de la réacceptation des documents légaux et de la lecture des anciennes versions (ECA-04b).
// Rattaché à `fr.ts` sous les clés `legalUpdate` et `legalVersions` ; les titres des documents restent sous `legal`.

/** Invitation à accepter les versions en vigueur (bandeau commun et paramètres). */
export const legalUpdate = {
  changedTitle: "Nos textes ont changé",
  changedText: "Une nouvelle version de ces documents est en vigueur. Lisez-la, puis confirmez votre accord.",
  missingTitle: "Vous n'avez pas encore accepté nos conditions",
  missingText: "Lisez nos conditions générales d'utilisation et notre politique de confidentialité, puis confirmez votre accord.",
  open: "Lire et accepter",
  newTab: "(nouvel onglet)",
  checkbox: "J'accepte les conditions générales d'utilisation et la politique de confidentialité de Connecte+.",
  accept: "Accepter",
  accepted: "Votre accord est enregistré. Merci.",
  tooManyRequests: "Trop d'envois pour le moment. Vous pouvez continuer à utiliser Connecte+ et réessayer plus tard.",
  versionsChanged: "Ces documents viennent d'être mis à jour. Relisez-les, puis cochez de nouveau la case pour accepter la version en vigueur.",
};

/** Page d'un document : versions publiées et versions archivées. */
export const legalVersions = {
  title: "Versions de ce document",
  item: "Version {{version}}",
  itemCurrent: "Version {{version}} (en vigueur)",
  archivedTitle: "Version archivée",
  archivedText: "Vous lisez la version {{version}}, qui n'est plus en vigueur.",
  readCurrent: "Lire la version en vigueur",
  notFoundTitle: "Version introuvable",
  notFoundText: "La version demandée de ce document n'existe pas.",
  /** Document et sa version : liens de la demande d'accord, et « Lire : … » dans les paramètres. */
  named: "{{document}}, version {{version}}",
};
