# DEMO-H : contrat d'API Campagnes ONG et dons ; abonnements aux services

Références : CDC v1.2 §3.11 (SUB-001), §3.12 (NPO-001, NPO-002), §3.14 ; règles 6 à 12 de `CLAUDE.md` ; ADR 0003 et 0009 ; modèle d'achat de `DEMO-D-contrat-api.md`.
Préfixes : `/api/v1/campaigns/` et `/api/v1/subscriptions/`. Dates ISO 8601 avec décalage. Montants en chaînes décimales (`"25.00"`), toujours avec leur devise (`USD` ou `CDF`). Identifiants : UUID. Listes paginées : `{count, next, previous, results}` (`?page=`, `?page_size=`).

Principes communs :
- Un paiement n'est réussi que sur la notification signée du fournisseur (règle 7). Aucune route de ces deux modules ne marque un don ou une période « payé » : le front relit l'objet jusqu'à `CONFIRMED` / `ACTIVE`.
- Aucune commission, aucun pourcentage, aucun portefeuille (règles 6 et 9) : le montant payé est celui du don ou du prix de la formule ; le fournisseur reverse directement au bénéficiaire (l'organisation ou le prestataire). Le faux fournisseur le simule.
- États indépendants (règle 8) : campagne, don, paiement, remboursement ; formule, abonnement, période payée, paiement, remboursement. Aucune transition n'en réécrit une autre.
- Achat : en-tête `Idempotency-Key` obligatoire (8 à 100 caractères `A-Za-z0-9_:.-`), à réutiliser pour toute nouvelle tentative du même geste ; rejeu = `200` avec `Idempotent-Replayed: true`, jamais de second paiement.
- Bloc `payment` du corps : `{"method": "MPESA" | "ORANGE_MONEY" | "AIRTEL_MONEY", "msisdn": "+243XXXXXXXXX"}`. Seuls les 4 derniers chiffres du numéro sont conservés.
- Interrupteurs : `payments` (global et par objet payé `donation`, `subscription`, éteints par défaut, allumés par `seed_demo`), et ceux de chaque module (`CampaignsSettings.donations_enabled`, `SubscriptionsSettings.subscriptions_enabled`, interrupteur « dons » de chaque campagne), modifiables dans le back-office.
- Objet `payment` : celui de `payments` (`status`, `is_final`, `is_paid`, `receipt`, `msisdn_masked`…), `null` tant qu'il n'existe pas.

---

# Partie A : campagnes ONG et dons (`/api/v1/campaigns/`)

## A1. Droits

| Action | Qui |
| --- | --- |
| Liste et fiche des campagnes, jauge | public (sans jeton) |
| Faire un don, mes dons | compte connecté, à titre personnel (`X-Context` ignoré) |
| Créer, modifier, publier, clore, lire ses campagnes | contexte actif `ORGANIZATION` de type ONG ; lecture (`campaign.view_internal`) : tous sauf `MEMBER` ; créer et publier (`campaign.publish`), modifier (`campaign.edit`), clore, mettre les dons en pause et retirer la photo (`campaign.withdraw`) : propriétaire et administrateur |
| Lire les dons reçus (avec nom des donateurs non anonymes) | `campaign.view_donors` : propriétaire et administrateur |
| Suspendre, reprendre, clore (personnel) | droit Django `campaigns.change_campaign` (superuser inclus) |

Un tiers qui vise une campagne par une route `manage/` reçoit `404`. Un rôle insuffisant reçoit `403 DENY_PERMISSION`. Une organisation qui n'est pas de type ONG reçoit `403 ngo_required`.

## A2. Statuts (indépendants)

| Objet | Statuts |
| --- | --- |
| Campagne | `DRAFT`, `ACTIVE`, `CLOSED`, `SUSPENDED` ; `status_reason` : `closed_by_organization`, `ended`, `closed_by_staff`, code court de suspension |
| Don | `PENDING_PAYMENT`, `CONFIRMED`, `CANCELLED`, `REFUNDED` ; `status_reason` : `payment_closed`, `no_payment`, `refunded` |
| Paiement, remboursement | ceux de `payments` (inchangés) |

Transitions de campagne : `DRAFT` vers `ACTIVE` (publication par l'ONG) ; `ACTIVE` vers `CLOSED` (ONG, personnel, ou échéance par la commande `close_ended_campaigns`) ; `ACTIVE` vers `SUSPENDED` (personnel) ; `SUSPENDED` vers `ACTIVE` (reprise par le personnel, si la date de fin n'est pas passée) ou vers `CLOSED` (personnel). `CLOSED` est final.
Transitions de don : `PENDING_PAYMENT` vers `CONFIRMED` (webhook signé) ou `CANCELLED` (paiement échoué, expiré ou annulé) ; `CANCELLED` vers `CONFIRMED` seulement si le fournisseur confirme tardivement (le donateur a bien payé) ; `CONFIRMED` vers `REFUNDED` (remboursement TOTAL confirmé par le fournisseur). Un don confirmé alors que la campagne vient d'être close ou suspendue reste `CONFIRMED` (l'argent est parti).

## A3. Objets JSON

### A3.1 `CampaignCard`
```json
{
  "id": "uuid", "title": "Des livres pour Makala", "status": "ACTIVE",
  "image": "https://.../x.webp",
  "organization": {"id": "uuid", "display_name": "ONG Exemple Avenir", "photo": null},
  "goal_amount": "2000.00", "currency": "USD",
  "collected_amount": "355.00", "donations_count": 14, "progress_percent": 17,
  "starts_at": null, "ends_at": "2027-02-28T23:59:00+01:00",
  "donations_open": true
}
```
`collected_amount` et `donations_count` ne comptent que les dons `CONFIRMED`. `progress_percent` est un entier non plafonné (le front plafonne la jauge). `image` et `starts_at` peuvent être `null`.

### A3.2 `CampaignDetail` = `CampaignCard` plus
```json
{
  "description": "…", "funds_use": "Achat de livres, de rayonnages et rémunération de deux animateurs.",
  "closed_at": null,
  "donation": {
    "open": true, "closed_reason": null,
    "min_amount": "1.00", "max_amount": "5000.00", "suggested_amounts": ["5.00", "10.00", "25.00", "50.00"]
  }
}
```
`donation.closed_reason` (quand `open` vaut `false`) : `campaign_not_active`, `not_started`, `ended`, `campaign_paused` (interrupteur de la campagne), `donations_disabled` (interrupteur global). Aucune liste de donateurs n'est publique : ni nom, ni message, ni montant individuel. Seuls le total et le nombre de dons le sont (règle 10).

### A3.3 `ManagedCampaign` = `CampaignDetail` plus
`donations_enabled` (interrupteur de la campagne), `status_reason`, `published_at`, `suspended_at`, `pending_donations` (dons en attente de paiement), `anonymous_donations_count`. Un brouillon a `collected_amount = "0.00"`.

### A3.4 `Donation` (visible du seul donateur)
```json
{
  "id": "uuid", "status": "PENDING_PAYMENT", "status_reason": "",
  "campaign": {"id": "uuid", "title": "…", "status": "ACTIVE", "organization": {"id": "uuid", "display_name": "…"}},
  "amount": "25.00", "currency": "USD", "anonymous": false, "message": "Bon courage !",
  "created_at": "…", "confirmed_at": null,
  "payment": null
}
```
`payment.receipt` est présent quand le paiement est réussi : c'est le reçu de don (CDC §3.12). Aucun reçu fiscal (LEG-NPO-06 en attente).

### A3.5 `ManagedDonation` (propriétaire et administrateur de l'ONG)
```json
{
  "id": "uuid", "status": "CONFIRMED", "amount": "25.00", "currency": "USD", "anonymous": false,
  "donor": {"display_name": "Alice D."}, "message": "Bon courage !", "confirmed_at": "…"
}
```
`donor` vaut `null` pour un don anonyme (l'identité reste connue de la plateforme seule). Pour un don non anonyme, seul le nom d'affichage public (prénom et initiale) est donné : ni e-mail, ni téléphone, ni identifiant de compte.

## A4. Routes publiques

| Route | Paramètres | Réponse |
| --- | --- | --- |
| `GET /campaigns/` | `status` (`active` par défaut, `closed`), `organization` (UUID) | page de `CampaignCard`, les plus proches de l'échéance d'abord (`closed` : les plus récentes) |
| `GET /campaigns/<id>/` | | `CampaignDetail` ; `404` pour un brouillon, une campagne suspendue ou une organisation non publique |

## A5. Don (connecté)

### `POST /campaigns/<id>/donations/`
En-tête `Idempotency-Key` obligatoire.
```json
{"amount": "25.00", "currency": "USD", "anonymous": false, "message": "Bon courage !",
 "payment": {"method": "MPESA", "msisdn": "+243XXXXXXXXX"}}
```
`amount` : montant libre choisi par le donateur (le seul montant jamais accepté du client), entre `min_amount` et `max_amount` de la campagne, au plus 2 décimales. `currency` : facultative ; si présente, elle doit être celle de la campagne. `anonymous` : faux par défaut. `message` : facultatif, 300 caractères au plus, jamais public.
Réponse `201` (`200` avec `Idempotent-Replayed: true` au rejeu) : `Donation` en `PENDING_PAYMENT`. Relire `GET /campaigns/donations/<id>/` jusqu'à `CONFIRMED` ou `CANCELLED` ; l'interface ne déclare jamais le succès (règle 7).

| Statut | `code` | Cas |
| --- | --- | --- |
| 400 | `idempotency_key_required`, `invalid` (erreurs de champ, bloc `payment`) | |
| 400 | `amount_below_minimum` (`minimum`), `amount_above_maximum` (`maximum`), `currency_mismatch` | montant ou devise |
| 403 | `DENY_SECURITY` | compte restreint |
| 404 | `not_found` | campagne inconnue, brouillon, suspendue ou organisation non publique |
| 409 | `campaign_not_open` | campagne non active, non commencée ou échue |
| 409 | `donations_paused` | interrupteur « dons » de la campagne éteint |
| 409 | `too_many_pending_donations` | trop de dons en attente sur cette campagne |
| 409 | `idempotency_conflict` | clé réutilisée pour une autre demande |
| 503 | `donations_disabled`, `payments_disabled` | interrupteurs |

### Lecture
| Route | Réponse |
| --- | --- |
| `GET /campaigns/donations/` (`?status=`) | page de `Donation` (les miens) |
| `GET /campaigns/donations/<id>/` | `Donation` ; `404` si ce n'est pas le mien |

## A6. ONG (`/campaigns/manage/`)

| Route | Corps | Réponse |
| --- | --- | --- |
| `GET manage/` (`?status=`) | | page de `ManagedCampaign` du contexte actif (`X-Context: ORGANIZATION:<id>`) |
| `POST manage/` | JSON ou multipart : `title` (5 à 150), `description` (20 à 5000), `funds_use` (10 à 1000), `goal_amount` (> 0), `currency`, `starts_at?`, `ends_at`, `image?`, `donations_enabled?` (vrai par défaut) | `201`, `DRAFT` |
| `GET manage/<id>/` | | `ManagedCampaign` |
| `PATCH manage/<id>/` | champs partiels. Brouillon : tous. Après publication : `description`, `funds_use`, `image`, `donations_enabled` et `ends_at` (prolongation seulement) ; `goal_amount`, `currency`, `title`, `starts_at` refusés (`400`) | `ManagedCampaign` |
| `POST manage/<id>/publish/` | | `ManagedCampaign` `ACTIVE` |
| `POST manage/<id>/close/` | | `ManagedCampaign` `CLOSED` ; les dons en cours de paiement restent confirmables |
| `GET manage/<id>/donations/` (`?status=`, `CONFIRMED` par défaut) | | page de `ManagedDonation` |

Erreurs : `403 organizer_context_required` (contexte non organisation), `403 ngo_required` ; `409` `campaign_not_editable`, `campaign_not_publishable`, `organization_not_public`, `campaign_not_closable` ; `400` erreurs de champ (`ends_at` passé, terme interdit…).

Photo (`image`) : `400` sur `image` si elle est trop lourde, trop grande, illisible ou d'un format refusé. La remplacer ou la retirer (`image: null`) efface l'ancien fichier. Envoyé seul, ce retrait reste accepté pour une campagne clôturée par l'ONG ou arrivée à échéance. Il est refusé (`409 campaign_not_editable`) si le personnel a suspendu ou clôturé la campagne : la photo peut servir de preuve.

## A7. Personnel (`/campaigns/staff/`, droit `campaigns.change_campaign`)

| Route | Corps | Réponse |
| --- | --- | --- |
| `GET staff/` (`?status=`) | | page de `ManagedCampaign`, toutes organisations |
| `POST staff/<id>/suspend/` | `{"reason_code": "…"}` (code court, sans donnée personnelle) | `ManagedCampaign` `SUSPENDED` ; `409 campaign_not_suspendable` |
| `POST staff/<id>/reinstate/` | | `ACTIVE` ; `409 campaign_not_reinstatable` |
| `POST staff/<id>/close/` | | `CLOSED` ; `409 campaign_not_closable` |

Chaque action est journalisée (`AuditLog` : `CAMPAIGN_SUSPENDED`, `CAMPAIGN_REINSTATED`, `CAMPAIGN_CLOSED`). Un refus de droit renvoie `403 DENY_PERMISSION`.

## A8. Réglages (back-office) et commande

`CampaignsSettings` : `donations_enabled`, `min_donation_usd` (1.00), `min_donation_cdf` (2500.00), `max_donation_usd` (5000.00), `max_donation_cdf` (10000000.00), `suggested_usd`, `suggested_cdf` (listes JSON), `max_pending_donations` (3). Commande cron `close_ended_campaigns` (toutes les 5 minutes) : clôt les campagnes échues et annule les dons restés sans paiement.

---

# Partie B : abonnements aux services (`/api/v1/subscriptions/`)

## B1. Droits

| Action | Qui |
| --- | --- |
| Liste et fiche des formules actives | public (sans jeton) |
| Souscrire, renouveler, résilier, mes abonnements | compte connecté, à titre personnel (`X-Context` ignoré) |
| Créer et modifier des formules, lire les abonnés | contexte actif `ORGANIZATION` ou `PROVIDER` ; écriture : propriétaire, administrateur, éditeur ; lecture : tous sauf `MEMBER` |

Un tiers qui vise une formule par une route `manage/` reçoit `404`.

## B2. Statuts (indépendants)

| Objet | Statuts |
| --- | --- |
| Formule | `is_active` (booléen) |
| Abonnement | `PENDING_PAYMENT`, `ACTIVE`, `PAST_DUE` (en retard), `EXPIRED`, `CANCELLED` (résilié) ; `status_reason` : `payment_closed`, `no_payment`, `cancelled_by_subscriber`, `period_elapsed`, `grace_elapsed`, `refunded` |
| Période payée (`charge`) | `PENDING_PAYMENT`, `PAID`, `CANCELLED`, `REFUNDED` |
| Paiement, remboursement | ceux de `payments` (inchangés) |

Transitions d'abonnement : `PENDING_PAYMENT` vers `ACTIVE` (première période confirmée par webhook signé) ou `CANCELLED` ; `ACTIVE` vers `PAST_DUE` (échéance dépassée, commande cron) ou `CANCELLED` (résiliation) ; `PAST_DUE` vers `ACTIVE` (renouvellement confirmé), `EXPIRED` (fin du délai de grâce, 7 jours) ou `CANCELLED` ; `EXPIRED` vers `ACTIVE` seulement si une période déjà payée est confirmée tardivement. Une résiliation n'annule pas la période déjà payée : `has_access` reste vrai jusqu'à `current_period_end`. Un abonnement `CANCELLED` pour `payment_closed` dont le paiement est confirmé tardivement redevient `ACTIVE` ; un abonnement résilié par l'abonné reste `CANCELLED`.

**Aucun prélèvement automatique** : un renouvellement est un nouveau paiement demandé par l'abonné. La commande `renew_subscriptions` envoie des rappels (notification) 7 jours et 1 jour avant l'échéance, sans jamais débiter.

## B3. Objets JSON

### B3.1 `Plan` (formule)
```json
{
  "id": "uuid", "name": "Maintenance mensuelle", "description": "…",
  "price": "30.00", "currency": "USD", "period": "MONTHLY", "is_active": true,
  "owner": {"type": "ORGANIZATION", "id": "uuid", "display_name": "Démo Fleuve Informatique", "photo": null}
}
```
`period` : `MONTHLY`, `QUARTERLY`, `ANNUAL`. Aucun frais ni commission plateforme.

### B3.2 `Subscription` (visible du seul abonné)
```json
{
  "id": "uuid", "status": "ACTIVE", "status_reason": "",
  "plan": {"id": "uuid", "name": "…", "owner": {"type": "ORGANIZATION", "id": "uuid", "display_name": "…", "photo": null}},
  "price": "30.00", "currency": "USD", "period": "MONTHLY",
  "current_period_start": "…", "current_period_end": "…", "has_access": true,
  "renewal_open_from": "…", "can_renew": false, "can_cancel": true,
  "cancelled_at": null, "created_at": "…",
  "charges": [{"id": "uuid", "sequence": 1, "status": "PAID", "amount": "30.00", "currency": "USD",
               "period_start": "…", "period_end": "…", "paid_at": "…", "payment": {"...": "objet payment"}}]
}
```
`price`, `currency` et `period` sont ceux du jour de la souscription (figés). `current_period_*` valent `null` tant que la première période n'est pas payée. `renewal_open_from` : début de la fenêtre de renouvellement (échéance moins 7 jours). `can_renew` : le renouvellement est ouvert maintenant. `charges` : les 12 dernières périodes, de la plus récente à la plus ancienne ; le reçu est `charges[].payment.receipt`. Notification de rappel : `link` = `/subscriptions/<id>`.

### B3.3 `ManagedPlan` = `Plan` plus
`created_at`, `locked` (une souscription existe : prix, devise et périodicité ne changent plus), `active_subscribers`, `subscribers_count`.

### B3.4 `ManagedSubscriber`
```json
{"id": "uuid", "status": "ACTIVE", "subscriber": {"display_name": "Chantal F."},
 "current_period_end": "…", "since": "…"}
```
Aucun e-mail, téléphone ni identifiant de compte (règle 10).

## B4. Routes publiques

| Route | Paramètres | Réponse |
| --- | --- | --- |
| `GET /subscriptions/plans/` | `owner_type` + `owner_id` | page de `Plan` actifs d'un propriétaire public, du moins cher au plus cher |
| `GET /subscriptions/plans/<id>/` | | `Plan` ; `404` si inactive ou propriétaire non public |

## B5. Abonné (connecté)

### `POST /subscriptions/plans/<id>/subscribe/`
En-tête `Idempotency-Key` obligatoire. Corps : `{"payment": {"method": "MPESA", "msisdn": "+243XXXXXXXXX"}}`. Un montant envoyé est refusé (`400 amount_not_accepted`) : le prix vient de la formule.
Réponse `201` (`200` au rejeu) : `Subscription` en `PENDING_PAYMENT`. Relire `GET /subscriptions/mine/<id>/` jusqu'à `ACTIVE` ou `CANCELLED`.

### `POST /subscriptions/mine/<id>/renew/`
Même en-tête et même corps. Autorisé quand l'abonnement est `ACTIVE` et que la fenêtre est ouverte (7 jours avant l'échéance), ou `PAST_DUE`. Réponse `200`/`201` : `Subscription` avec une période `PENDING_PAYMENT` en tête de `charges`. La nouvelle période court à partir de l'échéance précédente (ou de la confirmation si elle est dépassée).

### `POST /subscriptions/mine/<id>/cancel/`
Sans corps. Réponse `200` : `Subscription` `CANCELLED` (accès conservé jusqu'à `current_period_end`).

### Lecture
| Route | Réponse |
| --- | --- |
| `GET /subscriptions/mine/` (`?status=`) | page de `Subscription` (les miens) |
| `GET /subscriptions/mine/<id>/` | `Subscription` ; `404` si ce n'est pas le mien |

| Statut | `code` | Cas |
| --- | --- | --- |
| 400 | `idempotency_key_required`, `amount_not_accepted`, `invalid` | |
| 403 | `DENY_SECURITY` | compte restreint |
| 404 | `not_found` | formule ou abonnement inconnu |
| 409 | `plan_inactive` | formule désactivée ou propriétaire non public |
| 409 | `already_subscribed` | abonnement déjà en attente, actif ou en retard sur cette formule |
| 409 | `subscription_not_renewable` | abonnement `PENDING_PAYMENT`, `EXPIRED` ou `CANCELLED` |
| 409 | `renewal_not_open` | échéance trop lointaine (`renewal_open_from` dans le corps) |
| 409 | `renewal_pending` | une période est déjà en attente de paiement |
| 409 | `subscription_not_cancellable` | abonnement non `ACTIVE` ni `PAST_DUE` |
| 409 | `idempotency_conflict` | clé réutilisée pour une autre demande |
| 503 | `subscriptions_disabled`, `payments_disabled` | interrupteurs |

## B6. Prestataire ou organisation (`/subscriptions/manage/`)

| Route | Corps | Réponse |
| --- | --- | --- |
| `GET manage/plans/` | | page de `ManagedPlan` du contexte actif (`X-Context`) |
| `POST manage/plans/` | `name` (3 à 80), `description?` (1000), `price` (> 0), `currency`, `period` | `201`, `ManagedPlan` |
| `GET manage/plans/<id>/` | | `ManagedPlan` |
| `PATCH manage/plans/<id>/` | `name`, `description`, `is_active` ; `price`, `currency`, `period` tant qu'aucune souscription n'existe | `ManagedPlan` ; `409 plan_locked` |
| `GET manage/plans/<id>/subscribers/` (`?status=`) | | page de `ManagedSubscriber` |

Erreurs : `403 organizer_context_required` (contexte personnel) ; `409` `owner_not_public`, `plan_locked`, `plan_limit_reached` ; `400` erreurs de champ. Désactiver une formule n'interrompt pas les abonnements en cours (leurs renouvellements sont bloqués : `plan_inactive`).

## B7. Réglages (back-office) et commande

`SubscriptionsSettings` : `subscriptions_enabled`, `reminder_first_days` (7), `reminder_second_days` (1), `grace_days` (7), `max_plans_per_owner` (10). La souscription exige aussi l'interrupteur `subscription` de `payments` et un fournisseur capable de reverser directement.
Commande cron `renew_subscriptions` (toutes les heures) : `ACTIVE` échu vers `PAST_DUE`, `PAST_DUE` hors délai de grâce vers `EXPIRED`, rappels 7 jours et 1 jour avant l'échéance (événement `subscriptions.renewal_reminder_due`, abonné : notification à l'abonné), annulation des périodes restées sans paiement. Rejouable sans double effet (chaque rappel est horodaté une seule fois par période).

## B8. Hors périmètre de cette démo

Prélèvement automatique, changement de formule en cours de période, prorata, essai gratuit, remise, facture (le reçu de paiement existe), reversement différé, liste publique de donateurs ou d'abonnés, mises à jour publiées d'une campagne, photos multiples ou vidéo, validation de la campagne par la modération avant publication (la suspension par le personnel la remplace pour la démo : point juridique et CDC §3.12 à trancher), exigence de vérification de l'ONG.
