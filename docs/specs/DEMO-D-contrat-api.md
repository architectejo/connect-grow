# DEMO-D : contrat d'API Événements, calendrier et billetterie QR

Références : CDC v1.2 §3.10 (EVT-001, 004 à 007), §3.14 ; règles 6 à 10 et 12 de `CLAUDE.md` ; ADR 0003 et 0009.
Préfixe : `/api/v1/events/`. Dates ISO 8601 avec décalage. Montants en chaînes décimales (`"15.00"`), toujours avec leur devise (`USD` ou `CDF`). Identifiants : UUID.

## 1. Droits

| Action | Qui | Capacité |
| --- | --- | --- |
| Liste, calendrier, catégories, fiche, `.ics` | public (sans jeton) | |
| Acheter un billet, mes commandes, mes billets | compte connecté, à titre personnel (`X-Context` ignoré) | |
| Créer un événement | contexte actif `ORGANIZATION` (propriétaire, administrateur, éditeur) ou `PROVIDER` | `event.publish` |
| Publier | mêmes rôles, d'après le contexte détenteur de l'événement | `event.publish` |
| Modifier, reporter, types de billets | mêmes rôles | `event.edit` |
| Annuler | mêmes rôles ; s'il existe un billet valide ou utilisé : propriétaire, administrateur, prestataire | `event.cancel` |
| Mettre à la corbeille, restaurer, supprimer définitivement | mêmes rôles ; restaurer un événement publié ou reporté exige aussi `event.publish` | `event.delete` |
| Contrôler les entrées, vérifier un billet | mêmes rôles, ou membre désigné sur cet événement (§7.2) | `event.check_in` |
| Désigner, lister et révoquer les contrôleurs | propriétaire, administrateur (organisations seulement) | `event.manage_staff` |
| Lire mes événements, la corbeille, le bilan | membres sauf `MEMBER` ; recettes : propriétaire, administrateur, prestataire | `event.view_internal` |

Le front lit ces codes dans les listes `capabilities` et `restricted_capabilities` de `accounts/contexts/`, seule source des capacités exerçables. Dans `organizations/<id>/internal/`, `capabilities` est la liste brute du rôle : retirer `restricted_capabilities` avant d'afficher une action. Ils remplacent, pour les événements seulement, les codes `offer.*` empruntés jusqu'ici (ECA-06-S3) ; `offer.*` reste servi pour les annonces. Aucun plan payant n'ouvre ni ne ferme une capacité (règle 2).

État de l'organisation :
- changements d'équipe bloqués : seule la désignation d'un contrôleur est refusée ; liste et révocation restent permises ;
- publication bloquée : `event.publish` et `event.edit` sont retirées (`403 DENY_RESTRICTION`, avec `measure`) ; lire, annuler, mettre à la corbeille, contrôler et vérifier restent permis ;
- fermeture en cours : seules la fiche gérée et le bilan restent lisibles ; toute autre action, listes `GET manage/` et `GET manage/trash/` comprises, reçoit `403 DENY_OBJECT_STATE` ;
- archivée : `403 DENY_OBJECT_STATE` partout ; suspension totale : `403 DENY_SECURITY` partout.

Un tiers qui vise un événement par une route `manage/<id>/` reçoit `404` ; `GET` et `POST manage/` avec l'`X-Context` d'une organisation dont il n'est pas membre : `403 DENY_RELATION`. Un rôle insuffisant reçoit `403 DENY_PERMISSION`. Suspension, fermeture et archivage sont contrôlés avant le rôle ; la publication bloquée, après.

## 2. Statuts (indépendants, règle 8)

| Objet | Statuts |
| --- | --- |
| Événement | `DRAFT`, `PUBLISHED`, `POSTPONED` (reporté, toujours en vente), `CANCELLED` |
| Commande | `PENDING_PAYMENT`, `CONFIRMED`, `CANCELLED`, `EXPIRED` ; `status_reason` : `payment_closed`, `reservation_elapsed`, `event_cancelled`, `event_ended`, `sold_out`, `refunded` |
| Billet | `VALID`, `USED`, `CANCELLED` |
| Paiement, remboursement | ceux de `payments` (inchangés) |

Transitions de commande : `PENDING_PAYMENT` vers `CONFIRMED` (webhook signé), `CANCELLED` ou `EXPIRED` ; `CONFIRMED` vers `CANCELLED` ; `EXPIRED` ou `CANCELLED` vers `CONFIRMED` seulement si un paiement confirmé arrive tard et qu'il reste des places (sinon `refund_requested = true`).

## 3. Objets JSON

### 3.1 `EventCard`
```json
{
  "id": "uuid", "title": "Concert", "status": "PUBLISHED",
  "category": {"id": "uuid", "name": "Culture & divertissement", "slug": "culture-divertissement"},
  "starts_at": "2026-12-20T18:00:00+01:00", "ends_at": "2026-12-20T22:00:00+01:00",
  "city": {"id": "uuid", "name": "Kinshasa"},
  "commune": {"id": "uuid", "name": "Gombe"},
  "venue_name": "Salle Démo", "image": "https://.../x.webp",
  "organizer": {"type": "ORGANIZATION", "id": "uuid", "display_name": "Démo Scène Events", "photo": null},
  "is_free": false,
  "price_from": [{"currency": "USD", "amount": "10.00"}],
  "sold_out": false
}
```
`category`, `commune`, `image`, `organizer.photo` peuvent être `null` (`category` : brouillon, ou événement antérieur aux catégories). `price_from` est vide pour un événement gratuit.

### 3.2 `EventDetail` = `EventCard` plus
```json
{
  "description": "…", "address": "Avenue Exemple 1",
  "previous_starts_at": null, "cancellation_message": "",
  "ticketing_available": true,
  "ticket_types": [{
    "id": "uuid", "name": "Standard", "description": "", "price": "10.00", "currency": "USD", "is_free": false,
    "remaining": 97, "sold_out": false, "max_per_order": 5,
    "sales_start": null, "sales_end": null, "on_sale": true
  }]
}
```
`ticketing_available` : `true` si l'événement est publié ou reporté, non terminé, et si la billetterie est ouverte, c'est-à-dire le réglage `ticketing_enabled` et les interrupteurs « Billetterie » (`ticketing`) et « Événements » (`events`) du personnel. `false` : l'écran ne propose pas l'achat, et une commande envoyée quand même est refusée (§5). Même valeur dans `ManagedEvent` ; absent des cartes.

Un événement sans type de billet est en entrée libre (`ticket_types: []`, `is_free: true`). `max_per_order` est la quantité réellement acceptée : le plus petit du plafond du type et du réglage `max_tickets_per_order`. Dans `ManagedEvent`, c'est le plafond du type, tel que l'organisateur l'a réglé.

### 3.3 `Ticket` (visible du seul détenteur)
```json
{
  "id": "uuid", "code": "TKT-7KQ2M9XA", "status": "VALID",
  "event": {"id": "uuid", "title": "…", "status": "PUBLISHED", "starts_at": "…", "ends_at": "…", "venue_name": "…"},
  "ticket_type": {"id": "uuid", "name": "Standard"},
  "qr_token": "CPT1.<32 hex>.<signature>",
  "issued_at": "…", "checked_in_at": null
}
```
`qr_token` est la chaîne à encoder telle quelle dans le QR code (le front dessine l'image). Il ne contient aucune donnée personnelle. Il vaut `null` si le billet est `CANCELLED`.

### 3.4 `Order`
```json
{
  "id": "uuid", "status": "PENDING_PAYMENT", "status_reason": "", "refund_requested": false,
  "event": {"id": "uuid", "title": "…", "status": "PUBLISHED", "starts_at": "…", "ends_at": "…", "venue_name": "…"},
  "ticket_type": {"id": "uuid", "name": "Standard"},
  "quantity": 2, "unit_price": "10.00", "total_amount": "20.00", "currency": "USD",
  "reserved_until": "…", "created_at": "…",
  "payment": null,
  "tickets": []
}
```
`payment` : objet paiement de `payments` (`status`, `is_final`, `is_paid`, `receipt`, `msisdn_masked`…) ; `null` pour un billet gratuit. `tickets` : liste de `Ticket`, vide tant que la commande n'est pas `CONFIRMED` une première fois. Aucun frais ni commission plateforme.

## 4. Routes publiques

Toutes les listes paginées : `{count, next, previous, results}`, `?page=`, `?page_size=`.

| Route | Paramètres | Réponse |
| --- | --- | --- |
| `GET /events/` | `city` (UUID ou slug), `commune`, `month` (`AAAA-MM`), `when` (`upcoming` par défaut, `past`), `free` (`true`/`false`), `category` (UUID ou slug), `organizer_type` + `organizer_id` | page de `EventCard`, par date |
| `GET /events/calendar/` | `city` (obligatoire), `month` (mois courant par défaut), `commune`, `free`, `category` | voir ci-dessous (non paginé) |
| `GET /events/categories/` | | page de catégories proposées, voir §4.1 |
| `GET /events/<id>/` | | `EventDetail` ; `404` pour un brouillon ou un organisateur non public |
| `GET /events/<id>/ics/` | | fichier `text/calendar` (« Ajouter à mon agenda ») |

```json
{"city": {"id": "uuid", "name": "Kinshasa"}, "month": "2026-12", "timezone": "Africa/Kinshasa", "count": 3,
 "days": [{"date": "2026-12-20", "events": ["EventCard"]}]}
```
Seuls les jours avec au moins un événement figurent ; un événement de plusieurs jours apparaît sur chacun ; `count` compte les événements distincts (200 au plus). Les événements annulés sont absents des listes (leur fiche reste lisible).

### 4.1 Catégories (ECA-06-S1)

`GET /events/categories/` : catégories actives, dans l'ordre réglé au back-office puis par nom. Page standard ; l'écran appelle `?page_size=100`.
```json
{"count": 7, "next": null, "previous": null,
 "results": [{"id": "uuid", "name": "Formation & atelier", "slug": "formation-atelier", "description": "…"}]}
```
Filtre `?category=` de la liste et du calendrier : cumulable avec les autres. Une catégorie désactivée reste filtrable. Inconnue : `400 {"category": ["Catégorie inconnue."]}`.

## 5. Achat et billets (connecté)

### `POST /events/<id>/orders/`
En-tête `Idempotency-Key` obligatoire (8 à 100 caractères `A-Za-z0-9_:.-`) ; la réutiliser pour toute nouvelle tentative du même achat.
```json
{"ticket_type_id": "uuid", "quantity": 2, "payment": {"method": "MPESA", "msisdn": "+243XXXXXXXXX"}}
```
Billet gratuit : sans `payment`. Un montant envoyé par le client est refusé.
Réponse `201` (`200` avec `Idempotent-Replayed: true` au rejeu) : `Order`.
- gratuit : `CONFIRMED`, billets présents ;
- payant : `PENDING_PAYMENT` ; relire `GET /events/orders/<id>/` jusqu'à `CONFIRMED` ou `CANCELLED`. L'interface ne déclare jamais le succès (règle 7). Les places sont réservées jusqu'à `reserved_until` (15 min).

| Statut | `code` | Cas |
| --- | --- | --- |
| 400 | `idempotency_key_required`, `amount_not_accepted`, ou erreurs de champ | |
| 403 | `DENY_SECURITY` | compte restreint |
| 403 | `feature_disabled` | interrupteur « Billetterie » ou « Événements » coupé par le personnel |
| 404 | `not_found` | événement ou type de billet inconnu |
| 409 | `event_not_on_sale` | annulé ou terminé |
| 409 | `sales_closed` | hors période de vente ou type désactivé |
| 409 | `sold_out` | avec `remaining` |
| 409 | `ticket_limit_reached` | gratuit : plafond par compte |
| 409 | `too_many_pending_orders` | trop de commandes en attente |
| 409 | `idempotency_conflict` | clé réutilisée pour une autre demande |
| 503 | `ticketing_disabled`, `payments_disabled` | interrupteurs |

### Lecture
| Route | Réponse |
| --- | --- |
| `GET /events/orders/` | page de `Order` (les miennes) |
| `GET /events/orders/<id>/` | `Order` ; `404` si ce n'est pas la mienne |
| `GET /events/tickets/` (`?event=<id>`, `?status=`) | page de `Ticket` |
| `GET /events/tickets/<id>/` | `Ticket` ; `404` si ce n'est pas le mien |
| `GET /events/tickets/<id>/pdf/` | Le billet en PDF, `billet-TKT-XXXXXXXX.pdf` |
| `GET /events/orders/<id>/pdf/` | Tous les billets `VALID` de la commande, une page par billet, `billets-<8 premiers caractères de l'id>.pdf` |

**PDF (ECA-05a).** Réservé au détenteur : l'organisateur et son équipe reçoivent `404 not_found`, comme tout autre compte. Le fichier est produit à la demande et jamais conservé ; son QR porte le même `qr_token` que l'écran. Il ne contient ni nom, ni téléphone, ni e-mail, ni prix. Envoyer `Accept: application/pdf, application/json` : avec `application/pdf` seul, la réponse est `406`. En-têtes : `Content-Disposition: attachment`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`.

| Statut | `code` | Cas |
| --- | --- | --- |
| 401 | `not_authenticated` | sans jeton |
| 404 | `not_found` | billet ou commande absent, ou d'un autre compte |
| 409 | `no_valid_ticket` | billet utilisé ou annulé ; commande non confirmée ou sans billet valide |
| 429 | `throttled` | plus de 60 PDF par heure et par compte, les deux routes confondues |

## 6. Organisateur (`/events/manage/`)

### `ManagedEvent` = `EventDetail` plus
`published_at`, `cancelled_at`, `deleted_at`, `purge_at` (les deux derniers sont nuls hors corbeille, §6.1), `default_max_per_order` (entier : plafond par commande que recevra un type de billet créé sans `max_per_order`, déjà ramené à `max_tickets_per_order` ; à annoncer avant la création), et dans chaque type de billet : `quota`, `sold`, `held`, `is_active`.

| Route | Corps | Réponse |
| --- | --- | --- |
| `GET manage/` (`?status=`) | | page de `ManagedEvent` du contexte actif (`X-Context`) |
| `POST manage/` | JSON ou multipart : `title` (5 à 150), `description` (10 à 5000), `category_id?`, `city_id`, `commune_id?`, `venue_name`, `address?`, `starts_at`, `ends_at`, `image?` | `201`, `DRAFT` |
| `GET manage/<id>/` | | `ManagedEvent` |
| `PATCH manage/<id>/` | mêmes champs, partiels. Après publication, `starts_at`, `ends_at` et `city_id` sont refusés (utiliser le report) | `ManagedEvent` |
| `POST manage/<id>/publish/` | sans catégorie : `400 {"category_id": ["Choisissez une catégorie avant de publier."]}`, contrôlé après `event_not_publishable` et `organizer_not_public` ; une catégorie désactivée depuis suffit | `ManagedEvent` |
| `POST manage/<id>/postpone/` | `{"starts_at": "…", "ends_at": "…"}` | `ManagedEvent` `POSTPONED` ; détenteurs notifiés, billets conservés |
| `POST manage/<id>/cancel/` | `{"message": "…"}` (public, 500 au plus) | `ManagedEvent` `CANCELLED` ; billets invalidés, demandes de remboursement ouvertes (aucun argent remboursé automatiquement) |
| `POST manage/<id>/ticket-types/` | `name`, `description?`, `price`, `currency`, `quota`, `max_per_order?` (absent : réglage `default_max_per_order`, ramené à `max_tickets_per_order` s'il le dépasse), `sales_start?`, `sales_end?` | `201`, `ManagedEvent` |
| `PATCH manage/<id>/ticket-types/<type_id>/` | mêmes champs partiels, `is_active` ; `price` et `currency` figés dès la première commande ; `max_per_order` comparé à `max_tickets_per_order` seulement s'il change (l'achat applique toujours le plus petit des deux) | `ManagedEvent` |
| `POST manage/<id>/check-in/` | `{"token": "<contenu du QR>"}` | voir §7 |
| `POST manage/<id>/verify/` | `{"token": "<contenu du QR ou code court>"}` | voir §7.1 ; ne consomme pas le billet |
| `GET manage/<id>/summary/` | | voir ci-dessous |

```json
{"event_id": "uuid",
 "ticket_types": [{"id": "uuid", "name": "Standard", "quota": 100, "sold": 3, "held": 0, "remaining": 97, "checked_in": 1}],
 "totals": {"issued": 3, "checked_in": 1, "attendance_rate": 0.33},
 "revenue": [{"currency": "USD", "amount": "30.00"}]}
```
`revenue` : ventes brutes des commandes confirmées ; `null` pour un éditeur ou un analyste. Aucune liste nominative des participants.

Erreurs : `403 organizer_context_required` (contexte personnel) ; `409` `organizer_not_public`, `event_not_editable`, `event_not_publishable`, `event_not_postponable`, `event_not_cancellable`, `ticket_type_locked`, `quota_below_committed`, `ticket_type_limit_reached` ; `400` erreurs de champ.

Catégorie (`category_id`, UUID ou `null`) : contrôlée seulement si elle change. Inconnue ou désactivée : `400` sur `category_id` ; un événement garde sa catégorie désactivée depuis. La retirer (`null`) n'est possible que sur un brouillon. Elle est obligatoire à la publication (ECA-06-S1b).

Photo (`image`) : `400` sur `image` si elle est trop lourde, trop grande, illisible ou d'un format refusé. La remplacer ou la retirer (`image: null`) efface l'ancien fichier. Envoyé seul, ce retrait reste accepté pour un événement annulé ou terminé.

### 6.1 Corbeille (ECA-06-S7)

| Route | Réponse |
| --- | --- |
| `GET manage/trash/` (`X-Context`, `?status=`) | page de `ManagedEvent`, dernier arrivé d'abord |
| `POST manage/<id>/trash/` | `ManagedEvent` ; déjà en corbeille : `200`, sans effet |
| `POST manage/<id>/restore/` | `ManagedEvent`, dans son statut d'avant |
| `POST manage/<id>/delete/` corps `{"confirm": true}` | `204`. L'événement, ses types de billets et sa photo sont effacés ; le journal d'audit reste. Seulement si l'événement n'a jamais été publié (`published_at` nul) |

Un événement en corbeille garde son statut mais disparaît de toutes les sorties publiques et de `GET manage/` ; toute autre route répond `404`. `purge_at` est la date à partir de laquelle il est supprimé définitivement, la nuit suivante : `deleted_at` plus le réglage `trash_retention_days`, recalculé à chaque lecture.

| Statut | `code` | Cas |
| --- | --- | --- |
| 400 | `confirmation_required` | `confirm` absent ou différent de `true` (booléen JSON) |
| 403 | `DENY_RESTRICTION` | restauration d'un événement publié ou reporté, publication bloquée |
| 409 | `event_has_orders` | au moins une commande, quel que soit son état, billet gratuit compris : proposer l'annulation |
| 409 | `event_not_in_trash` | restauration ou suppression définitive d'un événement qui n'est pas en corbeille |
| 409 | `event_ended` | restauration d'un événement publié ou reporté déjà terminé |
| 409 | `event_was_published` | suppression définitive d'un événement déjà publié une fois, quel que soit son statut actuel : il reste en corbeille et la purge l'efface après le délai |

## 7. Contrôle des entrées

`200` :
```json
{"result": "accepted", "ticket": {"code": "TKT-7KQ2M9XA", "ticket_type": "Standard", "status": "USED", "checked_in_at": "…"}}
```
| Statut | `code` | Corps en plus |
| --- | --- | --- |
| 400 | `ticket_invalid` | QR falsifié, illisible ou d'un autre événement |
| 409 | `ticket_already_used` | `first_scanned_at`, `ticket_code`, `ticket_type` |
| 409 | `ticket_cancelled` | `ticket_code`, `ticket_type` |
| 409 | `check_in_not_open` | `opens_at` : ouverture du contrôle (réglage `check_in_opens_hours_before`, 12 h avant le début par défaut) |

Qui n'a ni le rôle ni une désignation reçoit `404` (un analyste, qui voit déjà l'événement : `403 DENY_PERMISSION`). Cela vaut aussi pour un `MEMBER`, auparavant `403`.

`check_in_not_open` ne concerne qu'un billet encore valide présenté trop tôt : il n'est pas consommé et passera à l'ouverture.

### 7.1 Vérifier un billet sans l'utiliser

`POST manage/<id>/verify/` accepte le contenu du QR ou le code court imprimé (`TKT-XXXXXXXX`, casse et espaces de bord ignorés). Lecture seule : le billet garde son statut, et l'appel est possible avant l'ouverture du contrôle.

`200` :
```json
{"status": "authentic", "ticket_type": "Standard", "event": "Concert", "event_status": "PUBLISHED"}
```
| `status` | Sens |
| --- | --- |
| `authentic` | billet valide ; regarder aussi `event_status` |
| `used` | déjà entré, avec `checked_in_at` |
| `cancelled` | billet annulé |
| `not_recognized` | falsifié, illisible, inconnu ou d'un autre événement ; aucun autre champ, réponse unique |

Aucune donnée sur le détenteur. `429` (code `throttled`) avec `Retry-After`, arrondi à la minute supérieure, au-delà du réglage `verify_per_hour_per_account` (600 par compte et par heure par défaut).

### 7.2 Contrôleurs désignés (ECA-06-S4)

| Route | Droit | Réponse |
| --- | --- | --- |
| `GET manage/<id>/staff/` | `event.manage_staff`, même si les changements d'équipe sont bloqués | page de `StaffAssignment` valables, plus anciennes d'abord |
| `POST manage/<id>/staff/` `{"membership_id": "uuid"}` | `event.manage_staff` | `201 StaffAssignment` ; déjà désigné : `200` |
| `DELETE manage/<id>/staff/<assignment_id>/` | comme la liste | `204`, y compris déjà révoquée |
| `GET manage/<id>/check-in/` | contrôle (rôle ou désignation) | `CheckInInfo` |
| `GET my-check-ins/` | compte connecté, `X-Context` ignoré | page de `MyCheckIn`, par date de début |

```text
StaffAssignment: {"id", "membership_id", "display_name": "Marie K.", "role", "joined_at", "assigned_at"}
CheckInInfo:     {"event": EventBrief, "check_in_opens_at", "checked_in": 12}
MyCheckIn:       {"event": EventBrief, "organizer": {"id", "display_name"}, "check_in_opens_at"}
EventBrief:      {"id", "title", "status", "starts_at", "ends_at", "venue_name"}
```

`membership_id` vient de `GET accounts/organizations/<id>/members/`. Une désignation vaut tant que la personne est membre actif et a été désignée depuis son arrivée en cours ; le droit est recalculé à chaque requête.

| Statut | `code` ou champ | Cas |
| --- | --- | --- |
| 400 | `membership_id` | « Ce membre ne peut pas être désigné. » : inconnu, autre organisation, ancien membre ou compte inactif (même réponse) |
| 403 | `DENY_PERMISSION`, `DENY_SECURITY`, `DENY_OBJECT_STATE` | rôle insuffisant ; suspension ou sanction ; fermeture ou archivage |
| 403 | `DENY_RESTRICTION` (`measure`) | désignation seulement, changements d'équipe bloqués |
| 404 | `not_found` | étranger, événement en corbeille, désignation d'un autre événement |
| 409 | `event_staff_not_supported` | événement d'un prestataire, après l'autorisation |
| 409 | `event_not_editable` | désignation sur un événement annulé ou terminé |
| 409 | `event_staff_limit_reached` (`limit`) | plafond `max_staff_per_event` atteint |

`my-check-ins/` : événements publiés ou reportés, terminés depuis moins de `check_in_listed_hours_after` heures. Le même délai limite le contrôle **par désignation** (`check-in/`, `verify/`) : au-delà, réponse d'une personne non désignée (`404`, ou `403` pour un analyste). Le contrôle permis par un rôle reste sans limite. Fonction « Événements » coupée : lectures ouvertes, désignation et révocation refusées (`403 feature_disabled`) ; « Billetterie » coupée : seul `POST check-in/` est refusé.

## 8. Réglages (back-office)

`EventsSettings` : `ticketing_enabled`, `reservation_minutes` (15), `max_tickets_per_order` (10), `default_max_per_order` (5), `max_pending_orders` (3), `max_ticket_types` (10), `check_in_opens_hours_before` (12, de 1 à 72), `verify_per_hour_per_account` (600), `trash_retention_days` (30, de 1 à 365), `max_staff_per_event` (20, de 1 à 100), `check_in_listed_hours_after` (12, de 1 à 72). Audit des désignations : `EVENT_STAFF_ASSIGNED`, `EVENT_STAFF_REVOKED` (cible : l'événement) ; chaque scan et vérification porte `via=role` ou `via=staff`. La vente payante exige aussi l'interrupteur `ticket` de `payments` (éteint par défaut, allumé par `seed_demo`) et un fournisseur capable de reverser directement au bénéficiaire (seul le faux fournisseur le simule aujourd'hui).

`EventCategory` (nom, ordre, description, proposée ou non) : le nom est unique sans tenir compte de la casse, le slug ne change plus après la création, une catégorie utilisée ne se supprime pas mais se désactive. Audit : `EVENT_CATEGORY_CREATED`, `EVENT_CATEGORY_UPDATED`, `EVENT_CATEGORY_DELETED`. Départ : `seed_event_categories`.

Purge de la corbeille : commande `purge_event_trash`, chaque nuit à 2 h 12 ; `--dry-run` liste sans supprimer. Audit : `EVENT_TRASHED`, `EVENT_RESTORED`, `EVENT_DELETED`, `EVENT_PURGED` (sans acteur) ; les deux derniers gardent le titre, les dates et `published_at`.

## 9. Hors périmètre de cette démo

Sous-catégories d'événements, lien en ligne, événement privé, vues semaine, image QR / PDF / e-mail côté serveur, contrôle hors ligne, contrôleurs extérieurs à l'organisation.
