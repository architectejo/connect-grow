"""Catalogue des types d'événements de domaine : documentation exécutable (ADR 0003, §2.4).

Chaque type est `<domaine>.<fait_au_passé>`, publié par un seul domaine (le préfixe). Un type
publié ou écouté doit figurer ici : le contrôle Django `platform_core.E001` l'exige.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class EventType:
    name: str
    version: int = 1
    # Vrai si l'événement n'a volontairement aucun abonné (simple trace).
    no_subscriber: bool = False
    # Vrai si le type est déclaré avant son émetteur (livraison en plusieurs tâches, ADR 0005) ;
    # à retirer dès que le service qui le publie existe.
    emitter_pending: bool = False

    @property
    def domain(self):
        return self.name.split('.', 1)[0]


_TYPES = (
    # DEMO-E : emploi et appels d'offres ; UUID et codes seulement (ni candidat, ni montant). Traces sans
    # abonné pour l'instant (notifications à brancher).
    EventType('jobs.offer_published'),  # abonné : `social.queue_job_post` (L2-10)
    # ECA-08-S4 : offre supprimée ; `offer_id` seul. Abonné : `payments.suspend_promotions_on_job_removal`.
    EventType('jobs.offer_removed'),
    EventType('jobs.application_received', no_subscriber=True),
    EventType('jobs.application_status_changed', no_subscriber=True),
    EventType('tenders.tender_published', no_subscriber=True),
    EventType('tenders.submissions_opened', no_subscriber=True),
    # ADR 0006, section 8. Charges utiles : UUID et valeurs simples, aucune donnée personnelle.
    # Abonnés : `notifications.notify_membership_change` (prévient la personne concernée) et
    # `notifications.purge_context_notifications` (révocation : supprime ses notifications de l'organisation) ;
    # `notifications.notify_primary_admin_demoted` (ADR 0010 D7 : rétrogradation d'un autre administrateur principal,
    # les administrateurs principaux restants sont informés).
    EventType('identity.membership_changed'),
    # Abonnés : `marketplace.sync_seller_visibility` (T5a) ; `notifications.notify_organization_status` (T6).
    # `reason` vaut aussi `creation_review_cleared` (L1-01-B8, ADR 0010 §7) : la synchronisation recalcule sans lire le
    # motif ; la notification de l'équipe passe par `identity.organization_governance_changed`.
    EventType('identity.seller_context_status_changed'),
    # T9-3 : un compte (contexte `USER`) ou un profil prestataire (`PROVIDER`) est supprimé ; jamais `ORGANIZATION`.
    # Charge utile : `context_type`, `context_id`, aucune donnée personnelle. Abonnés : `marketplace.purge_seller_context`,
    # `visibility.purge_seller_context`, `reviews.purge_seller_context`.
    EventType('identity.seller_context_removed'),
    # ADR 0008, section 6 : `organization_id`, `invitation_id`, `change` (created, accepted, declined, revoked), `role`,
    # `actor_id`, `inviter_id` ; UUID et codes seulement (ni nom, ni jeton, ni étiquette). Émetteur : services
    # d'invitation (L1-01-B2b) ; abonné `notifications.notify_invitation_outcome` (prévient l'inviteur seul).
    # ADR 0010 §7 (L1-01-B7), additif en v1 : `change` vaut aussi `awaiting_confirmation`, `confirmed`, `rejected`, avec
    # la clé `accepted_by_id` (UUID ; jamais nom, téléphone ni indice) ; l'abonné prévient alors les comptes qui
    # peuvent confirmer, ou la personne qui a accepté.
    # `identity.membership_changed` porte en plus la clé additive `via` (« invitation » ou absente) et, pour une
    # entrée après confirmation d'une invitation Administrateur, la clé additive `confirmed: true` (L1-01-B7).
    EventType('identity.organization_invitation_changed'),
    # ADR 0010 §7 : `organization_id`, `change`, `actor_id` ; UUID et codes seulement (jamais le nombre de créations ni
    # un seuil). L1-01-B8 : `change` vaut `creation_review` (création retenue en revue) ou `creation_review_cleared`
    # (revue levée par le personnel) ; L1-01-B10 : `primary_admin_missing`, `primary_admin_restored` (entrée et sortie de
    # l'état « administration à régulariser »). Abonné : `notifications.notify_governance_change`.
    EventType('identity.organization_governance_changed'),
    # ADR 0010 §7 (L1-01-B9) : nomination d'un administrateur principal. `organization_id`, `nomination_id`, `kind`
    # (PROMOTE, TRANSFER), `change` (requested, review_requested, completed, declined, cancelled, rejected, expired,
    # voided), `target_user_id`, `initiator_id`, `actor_id`, `requires_review` ; UUID et codes seulement. Abonné :
    # `notifications.notify_primary_admin_nomination` (cible, initiateur et administrateurs principaux, textes neutres).
    # Les changements de rôle appliqués par une nomination portent `via = "nomination"` dans
    # `identity.membership_changed` (la notification de la nomination les couvre).
    EventType('identity.primary_admin_nomination_changed'),
    # Identité d'une organisation modifiée (T8) : noms de champs seulement, aucune valeur.
    EventType('identity.organization_updated', no_subscriber=True),
    # ADR 0011 §7 (L1-19-B2) : restriction d'organisation posée, modifiée, levée ou échue. `organization_id`,
    # `restriction_id`, `measure`, `change` (imposed, updated, lifted, expired), `category_code`, `actor_id` (nul =
    # système) et la clé additive `suspension_event` ; UUID et codes seulement (jamais motif communiqué, note interne,
    # détail d'action, nom). Abonné : `notifications.notify_organization_restriction`.
    EventType('identity.organization_restriction_changed'),
    # ADR 0011 §7 (L1-17-B3) : transition du cycle de vie d'une organisation (fermeture, annulation, dormance, reprise,
    # archivage). `organization_id`, `from_status`, `to_status`, `reason` (code de transition), `actor_id` (nul = système),
    # `request_id`, `closure_effective_at` (ISO, `CLOSING` seulement) et la clé additive `finalized_immediately` ; UUID et
    # codes seulement (jamais nom, motif libre). Abonné : `notifications.notify_organization_lifecycle`.
    EventType('identity.organization_lifecycle_changed'),
    # ADR 0011 §7 (L1-17-B4) : demande de restauration d'une organisation archivée. `organization_id`, `request_id`,
    # `change` (`recorded`, `ready`, `completed`, `rejected`, `cancelled`, `voided`), `requester_id` (nul si le demandeur n'a
    # pas de compte), `actor_id` (nul = système) et la clé additive `reverification_required` (`completed`) ; UUID et codes
    # seulement (jamais note interne, référence de dossier, nom). Abonné : `notifications.notify_restoration_outcome`.
    EventType('identity.organization_restoration_changed'),
    # ADR 0011 §7 (L1-20-B5) : demande de changement de nom d'une organisation. `organization_id`, `request_id`, `change_type`,
    # `change` (`requested`, `documents_required`, `ready`, `completed`, `rejected`, `cancelled`, `voided`), `requester_id`
    # (nul si le compte a disparu), `actor_id` (nul = système) et la clé additive `verifications_reset` (`completed`) ; UUID
    # et codes seulement (jamais un nom, ancien ni nouveau, ni une note). Abonné : `notifications.notify_name_change`.
    EventType('identity.organization_name_change_changed'),
    # Émetteur : `decide_kyc_document` (T4) ; abonné `notifications.notify_kyb_decision` (T6).
    EventType('identity.organization_verification_changed'),
    # Version 2 (ADR 0006, section 8) : `seller_id` (compte) remplacé par `seller_context_type`/`seller_context_id` ;
    # les destinataires sont résolus à la livraison par `identity`.
    EventType('marketplace.contact_recorded', version=2),
    # ADR 0005 : sans aucun numéro dans la charge utile ; abonné : notifications (prévient le vendeur).
    EventType('marketplace.contact_revealed', version=2),
    EventType('marketplace.exchange_proposed', version=2),
    # Version 2 (ADR 0006, section 8) : `seller_context_type/id` à la place de `seller_id` ; un événement par offre,
    # destinataires (capacité `offer.edit`) résolus par l'abonné à la livraison.
    EventType('marketplace.offer_expiring_soon', version=2),
    # ADR 0005, C10 : abonné `marketplace` (pose `delivered_at`) ; ni texte ni numéro dans la charge utile.
    EventType('messaging.contact_message_delivered'),
    EventType('visibility.offer_viewed'),
    EventType('visibility.offer_shared'),
    EventType('visibility.ranking_settings_changed'),
    # `review_posted` v3 (ADR 0006, section 8) : plus de `recipient_id`, l'abonné résout les destinataires à la
    # livraison d'après le contexte vendeur (`seller_context_type/id`). `crossed_reviews_detected` v2 (ADR 0004) :
    # `reviews_count` est le nombre d'avis croisés.
    EventType('reviews.review_posted', version=3),
    EventType('reviews.review_replied'),
    EventType('reviews.crossed_reviews_detected', version=2),
    # L1-12 (ADR 0009 §10) : moteur de paiement générique. Charges utiles : UUID, codes et montants en chaîne décimale ;
    # jamais de numéro de téléphone, de nom ni de secret. `transition_id` = identifiant de l'entrée du journal (clé de
    # déduplication des abonnés). Abonnés : plans et promotions (`payments.events`), filtrés par `purpose_type`.
    EventType('payments.payment_pending', no_subscriber=True),
    EventType('payments.payment_succeeded'),
    EventType('payments.payment_closed'),
    EventType('payments.payment_flagged', no_subscriber=True),
    EventType('payments.refund_changed'),
    # DEMO-A : nouvelle publication dans le fil d'une organisation. `context_type`, `context_id`, `post_id` (UUID) ;
    # aucun texte, aucun nom, aucun identifiant de compte. Abonné : `notifications.notify_followers_of_post`
    # (une notification par abonné et par fenêtre, résolue à la livraison par `follows`).
    EventType('follows.post_published'),
    # DEMO-D : événements et billetterie. UUID et codes seulement. `ticket_refund_required` : abonné `payments` (ouvre
    # une demande de remboursement, sans rembourser) ; annulation et report : abonnés `events` (avis aux détenteurs).
    # L2-10 : publication d'un événement ou d'une campagne ; UUID et code de contexte seulement. Abonnés `social.*`.
    EventType('events.event_published'),
    EventType('campaigns.campaign_published'),
    # ECA-08-S5 : campagne clôturée (ONG, personnel, échéance). `campaign_id` et `ended_at` (ISO : clôture, ou date de
    # fin si elle est antérieure). Abonné : `payments.suspend_promotions_on_campaign_closure`.
    EventType('campaigns.campaign_closed'),
    EventType('events.event_cancelled'),
    # ECA-08-P : événement supprimé définitivement (purge de la corbeille ou suppression immédiate). `event_id` et
    # `trashed_at` (ISO, mise en corbeille : date de disparition de la cible).
    # Abonné : `payments.suspend_promotions_on_event_removal`.
    EventType('events.event_removed'),
    EventType('events.event_postponed'),
    # ECA-06-S7 (D2) : un événement cesse d'être public, ou son affiche publique change. `event_id` ; le retrait porte
    # aussi `reason` (`trashed`). Abonnés : `home.invalidate_on_event_unlisted` et `..._event_photo_changed`.
    EventType('events.event_unlisted'),
    EventType('events.event_photo_changed'),
    EventType('events.ticket_refund_required'),
    # DEMO-H : dons et abonnements. UUID seulement (ni nom, ni montant personnel). `renewal_reminder_due` : abonné
    # `subscriptions` (notification à l'abonné, jamais de prélèvement) ; les deux autres sont de simples traces.
    EventType('campaigns.donation_confirmed', no_subscriber=True),
    EventType('subscriptions.subscription_activated', no_subscriber=True),
    EventType('subscriptions.renewal_reminder_due'),
    # L1-21 : réponse du support ou changement de statut d'une demande ; UUID et codes seulement (jamais le texte).
    # Abonné : `support.notify_requester`.
    EventType('support.ticket_updated'),
)

EVENT_TYPES = {t.name: t for t in _TYPES}
