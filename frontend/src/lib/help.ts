/**
 * Liens d'aide de l'interface. Tant que l'Aide et le Support (L1-21) n'existent pas, aucun lien n'est défini : un texte qui renverrait
 * vers un canal inexistant n'est jamais affiché (spec L1-17 : pas de « contactez » sans lien). Chaque entrée est facultative.
 */
export interface HelpLinks {
  /** Aide générale sur les restrictions (action requise `CONTACT_SUPPORT`). */
  restrictions?: string;
  /** Demande de réexamen d'une restriction (recours `SUPPORT_REQUEST`). */
  appeal?: string;
  /** Régularisation de l'administration d'une organisation. */
  governance?: string;
  /** Demande de restauration exceptionnelle d'une organisation archivée. */
  restoration?: string;
}

export const HELP_LINKS: HelpLinks = {};
