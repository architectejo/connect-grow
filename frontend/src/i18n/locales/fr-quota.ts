/**
 * Quotas des plans (ECA-03 F1, plan `docs/suivi/plans/ECA-03.md` §8). Ton neutre : aucune urgence, aucune menace.
 * Le texte d'un refus est fabriqué ici depuis la capacité, la limite et l'usage, jamais depuis le `detail` du serveur.
 */
const quota = {
  generic: "La limite incluse dans votre formule est atteinte pour cette action.",
  loading: "Chargement de l'utilisation de votre formule",
  loadError: "L'utilisation de votre formule ne peut pas être affichée pour le moment.",
  seePlans: "Consulter les formules",
  selectProfile: "Sélectionnez le profil de l'organisation pour consulter les formules.",
  contactOwner: "Contactez l'Administrateur principal de l'organisation.",
  listing: {
    usage_one: "{{used}} sur {{count}} offre active",
    usage_other: "{{used}} sur {{count}} offres actives",
    unlimited_one: "{{count}} offre active, sans limite dans votre formule.",
    unlimited_other: "{{count}} offres actives, sans limite dans votre formule.",
    full_one: "Votre formule inclut {{count}} offre active. Placez une offre dans la corbeille pour en publier une nouvelle.",
    full_other: "Votre formule inclut {{count}} offres actives. Placez une offre dans la corbeille pour en publier une nouvelle.",
    over_one: "Vous avez {{used}} offres actives pour {{count}} incluse. Vos offres restent en ligne ; il n'est simplement pas possible d'en ajouter.",
    over_other: "Vous avez {{used}} offres actives pour {{count}} incluses. Vos offres restent en ligne ; il n'est simplement pas possible d'en ajouter.",
    restoreNote: "Tant que cette limite est atteinte, une offre qui était en ligne ne peut pas être restaurée.",
  },
  team: {
    usage_one: "{{used}} sur {{count}} membre d'équipe",
    usage_other: "{{used}} sur {{count}} membres d'équipe",
    unlimited_one: "{{count}} membre d'équipe, sans limite dans votre formule.",
    unlimited_other: "{{count}} membres d'équipe, sans limite dans votre formule.",
    full: "Votre équipe a atteint le nombre de membres de sa formule ({{used}} sur {{count}}).",
    over: "Votre équipe compte {{used}} membres pour {{count}} inclus. Les membres actuels gardent leur accès ; il n'est simplement pas possible d'en ajouter.",
  },
  teamFull: {
    title: "Invitation non acceptée pour le moment",
    body: "Cette équipe ne peut pas accueillir de nouveau membre pour le moment. Contactez l'organisation.",
    stillValid: "Votre invitation reste valable jusqu'à sa date d'expiration.",
  },
  credit: {
    balance_one: "{{count}} crédit de promotion disponible.",
    balance_other: "{{count}} crédits de promotion disponibles.",
    balanceUntil_one: "{{count}} crédit de promotion, valable jusqu'au {{date}}.",
    balanceUntil_other: "{{count}} crédits de promotion, valables jusqu'au {{date}}.",
    balanceNextExpiry_one: "{{count}} crédit de promotion. Première échéance : {{date}}.",
    balanceNextExpiry_other: "{{count}} crédits de promotion. Première échéance : {{date}}.",
    unlimited: "Votre formule inclut des crédits de promotion sans limite.",
    none: "Votre formule n'inclut pas de crédit de promotion.",
    plansMention: "Certaines formules incluent des crédits de promotion.",
    full: "Vous avez utilisé tous les crédits de promotion de votre formule.",
    notEnough: "Vos crédits de promotion restants ne suffisent pas pour cette formule.",
    funding: "Financement",
    pay: "Payer",
    payHint: "Mobile Money",
    use_one: "Utiliser {{count}} crédit",
    use_other: "Utiliser {{count}} crédits",
    note: "Aucun paiement Mobile Money n'est demandé. La promotion reste libellée « Sponsorisé ».",
    sending: "Envoi de la demande…",
    network: "La réponse n'est pas arrivée. Vérifiez votre connexion puis réessayez sans changer vos choix : la même demande sera reprise, sans consommer d'autre crédit.",
    description: "Choisissez une durée et un ciblage, puis payez par Mobile Money ou utilisez un crédit de promotion.",
    funded: "Financée avec un crédit de promotion.",
    planCredit: "Crédit du plan",
  },
};

export default quota;
