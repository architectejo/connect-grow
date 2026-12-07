# Contrat d'API — L1-11 (plans et droits) et L1-12 (paiements)

- **Date :** 07/12/2026 · **Statut :** conforme au code livré par DEMO-C (en attente de relecture et d'audit)
- **Référence :** `docs/adr/0009-plans-entitlements-paiements.md` (dont la section 17 : écarts de la version démo). Promotions : `docs/specs/DEMO-C-promotions-contrat-api.md`.
- **Préfixes :** `PAY = /api/v1/payments/`, `ENT = /api/v1/entitlements/`.

## 0. Conventions communes

- **Authentification** : `Authorization: Bearer <jwt>` sauf mention. **Contexte** : `X-Context: <TYPE>:<uuid>` (`USER`, `PROVIDER`, `ORGANIZATION`), absent = personnel. Les routes « par objet » autorisent d'après le contexte propriétaire de l'objet.
- **Idempotence** : en-tête `Idempotency-Key` (8 à 100 caractères `[A-Za-z0-9_:.-]`) **obligatoire** sur tout `POST` qui crée un paiement ou un remboursement. Une clé par intention de l'utilisateur, **renvoyée à l'identique** (même corps) après une coupure réseau. Première exécution : `201` ; rejeu : `200` (en-tête `Idempotent-Replayed: true`, non exposé en CORS : se fier au statut 200). Un rejeu retransmet au fournisseur un paiement resté `INITIATED`, avec la même référence : jamais de double débit.
- **Montants** : chaînes décimales (`"10.00"`) ; devises `USD`, `CDF`. Le montant n'est **jamais** accepté du client (`amount`, `total_amount` ou `price` dans le corps : `400 amount_not_accepted`).
- **Dates** : ISO 8601 UTC. **Pagination** : `{count, next, previous, results}`, `?page=`, `?page_size=` (≤ 100).
- **Erreurs** : `{"detail": "<français>", "code": "<code>"}` ; erreurs de champ : `{"<champ>": ["<message>"]}` (imbriqué pour le paiement : `{"payment": {"method": ["..."]}}`) sans `code` ; refus d'autorisation : `403` avec `DENY_CONTEXT | DENY_RELATION | DENY_PERMISSION | DENY_SECURITY | DENY_OBJECT_STATE`.
- **Cache** : réponses privées `Cache-Control: private, no-store` (catalogue public : `public, max-age=60`).
- **Ressource tierce** : `404`, jamais `403`.
- **Ne jamais afficher « payé » tant que `payment.is_paid` est faux.** Texte neutre : « Paiement en cours de confirmation ».

### Objet `Payment`

```json
{"id": "<uuid>", "reference": "PAY-9779KPYJ", "status": "PENDING", "status_reason": "submitted",
 "is_final": false, "is_paid": false,
 "purpose": {"type": "plan", "id": "<uuid achat ou promotion>"},
 "payer_context": {"type": "ORGANIZATION", "id": "<uuid>"},
 "item_amount": "10.00", "provider_fee": "0.00", "total_amount": "10.00", "currency": "USD",
 "method": "MPESA", "msisdn_masked": "****0001",
 "expires_at": "2026-12-07T10:57:35Z", "confirmed_at": null, "created_at": "2026-12-07T10:27:35Z",
 "receipt": null}
```

| `status` | `is_final` | Affichage |
|---|---|---|
| `INITIATED` | non | en cours (si `status_reason = "provider_timeout"` : « Vérification en cours, ne payez pas de nouveau ») |
| `PENDING` | non | « Paiement en cours de confirmation » |
| `SUCCESSFUL` | oui | payé |
| `FAILED` (`provider_failed`, `provider_rejected`) | oui | échec |
| `EXPIRED` (`window_elapsed`) | oui | expiré |
| `CANCELLED` | oui | annulé |
| `RECONCILIATION_REQUIRED` | non | « Vérification en cours, ne payez pas de nouveau » |

`receipt` (seulement si `SUCCESSFUL`) : `{"title": "RECEIPT", "number", "paid_at", "item_amount", "provider_fee", "total_amount", "currency", "method", "msisdn_masked"}`. Afficher « Reçu de paiement », jamais « Facture ». Aucune ligne « commission ».

## 1. Catalogue

### `GET ENT plans/` (public)

Paramètres facultatifs : `holder_type`, `currency`. Liste paginée des plans actifs publiés. Le gratuit (`FREE`) n'est pas listé (voir `summary`). Les plans de démonstration (`is_demo: true`) sont masqués en production.

```json
{"count": 2, "next": null, "previous": null, "results": [
 {"code": "PLAN_PRO_DEMO", "family": "PLAN", "name": "Pro (démo)", "description": "…", "version": 1, "period_days": 30,
  "eligible_holder_types": ["USER", "PROVIDER", "ORGANIZATION"], "is_demo": true,
  "prices": [{"currency": "CDF", "amount": "28000.00"}, {"currency": "USD", "amount": "10.00"}],
  "purchasable_currencies": ["CDF", "USD"],
  "capabilities": [{"code": "CAP-PUB-LISTING", "label": "Offres actives", "limit_type": "COUNT", "limit": 50,
                    "unlimited": false, "level": null, "provisional": true}]}]}
```

Semis de démonstration (modifiable dans le back-office) : `PLAN_PRO_DEMO` 10.00 USD / 28000.00 CDF, `PLAN_PREMIUM_DEMO` 25.00 USD / 70000.00 CDF, 30 jours. Capacités : `CAP-PUB-LISTING`, `CAP-TEAM-MEMBER`, `CAP-PROMO-CREDIT`, `CAP-ANALYTICS` (niveaux `BASIC`, `STANDARD`, `ADVANCED`). **Les quotas sont affichés, pas encore appliqués** (aucun refus `DENY_ENTITLEMENT` dans cette version).

## 2. Droits

### `GET ENT summary/` (contexte ; tout membre actif)

```json
{"holder": {"type": "ORGANIZATION", "id": "<uuid>"}, "scope": "full",
 "capabilities": [
  {"code": "CAP-PUB-LISTING", "label": "Offres actives", "limit_type": "COUNT", "limit": 50, "unlimited": false,
   "level": null, "used": 3, "remaining": 47, "over_limit": false, "ui_state": "INCLUDED", "provisional": true,
   "upgrade_available": true,
   "source": {"product_code": "PLAN_PRO_DEMO", "product_name": "Pro (démo)", "version": 1, "expires_at": "…"}}],
 "current_entitlements": [{"id": "<uuid>", "product_code": "PLAN_PRO_DEMO", "status": "ACTIVE", "starts_at": "…", "expires_at": "…"}]}
```

`ui_state` : `FREE`, `INCLUDED`, `LIMIT_REACHED`. `used`/`remaining` renseignés seulement pour `CAP-PUB-LISTING` (sinon `null`). `CAP-TEAM-MEMBER` absent hors organisation. Sans droit de facturation : `scope: "limited"`, sans `source` ni `current_entitlements`.

### `GET ENT rights/` (contexte ; propriétaire ou administrateur) ; filtre `status`

`results[]` : `{"id", "status", "status_reason", "source": "PURCHASE", "product": {"code", "name", "version"}, "starts_at", "expires_at", "purchase_id", "history": [{"from_status", "to_status", "reason", "at"}]}`. `status` : `PENDING`, `ACTIVE`, `SUSPENDED`, `EXPIRED`, `REVOKED`.

## 3. Achats

Droits : **acheter** = propriétaire de l'organisation (ou titulaire du contexte personnel/prestataire) ; **voir** = propriétaire et administrateur.

### `POST ENT purchases/` (`Idempotency-Key`, 30/h)

```json
{"product_code": "PLAN_PRO_DEMO", "currency": "USD", "payment": {"method": "MPESA", "msisdn": "+243810000001"}}
```

`method` : `MPESA`, `ORANGE_MONEY`, `AIRTEL_MONEY` (le faux fournisseur n'accepte pas `CARD`). `msisdn` : `+243` suivi de 9 chiffres ; jamais stocké ni renvoyé.

Réponse `201` (ou `200` en rejeu) : `Purchase`.

```json
{"id": "<uuid>", "status": "OPEN", "close_reason": "",
 "product": {"code": "PLAN_PRO_DEMO", "name": "Pro (démo)", "version": 1, "period_days": 30},
 "holder": {"type": "ORGANIZATION", "id": "<uuid>"}, "currency": "USD", "price_paid": "10.00",
 "created_at": "…", "paid_at": null,
 "entitlement": {"id": "<uuid>", "status": "PENDING", "starts_at": null, "expires_at": null},
 "payment": {"…": "objet Payment"}}
```

`status` : `OPEN`, `COMPLETED`, `CLOSED` (`close_reason` : `payment_closed`, `no_payment`, `cancelled`). Un refus définitif du fournisseur donne `201` avec `payment.status = "FAILED"` ; `purchase.status` passe à `CLOSED` dès la diffusion de l'événement : recommencer avec une **nouvelle** clé.

| HTTP | `code` | Cas |
|---|---|---|
| 400 | `idempotency_key_required`, `amount_not_accepted`, erreurs de champ | |
| 403 | `DENY_*` | rôle insuffisant, organisation suspendue ou archivée, compte restreint |
| 404 | `product_not_found` | |
| 409 | `product_not_purchasable`, `holder_not_eligible`, `idempotency_conflict` | aucun paiement créé |
| 409 | `purchase_already_open` | corps avec `purchase_id` |
| 429 | | débit |
| 503 | `payments_disabled` | interrupteur éteint ou fournisseur non configuré |

### `GET ENT purchases/` (contexte ; voir) ; filtre `status`

### `GET ENT purchases/<uuid>/` (voir) : endpoint de lecture de l'état

Interroger toutes les 3 s tant que `payment.is_final` est faux (arrêt après 10 minutes : « Nous vérifions votre paiement »), puis jusqu'à `entitlement.status = "ACTIVE"` si payé.

### `POST ENT purchases/<uuid>/cancel/` (acheter)

Seulement si le paiement n'a **jamais** été transmis. Sinon `409 payment_not_cancellable` (cas normal d'un paiement `PENDING`, ou après un délai fournisseur). Administrateur : `403 DENY_PERMISSION` ; tiers : `404`. En pratique le front n'a pas à proposer ce bouton.

## 4. Paiements (lecture seule)

- `GET PAY payments/` (contexte ; voir) : liste paginée ; filtres `status`, `purpose_type` (`plan`, `promotion`).
- `GET PAY payments/<uuid>/` : le payeur, ou un propriétaire/administrateur du contexte payeur ; sinon `404`.
- **Aucune route ne marque un paiement réussi, échoué ou remboursé.**

## 5. Webhook (fournisseur vers plateforme)

`POST PAY webhooks/<provider>/` : public, sans JWT, 600/min par IP, corps ≤ 64 Ko. Signature du faux fournisseur :

```
X-Connecte-Signature: t=<epoch s>,v1=<hex HMAC-SHA256(secret, "<t>.<corps brut>")>
```

Corps : `{"event_id", "type": "payment.succeeded|payment.failed|refund.succeeded|refund.failed", "merchant_reference", "provider_reference", "amount", "currency", "occurred_at"}`.

| Réponse | Cas |
|---|---|
| `200 {"status": "applied"}` | appliqué |
| `200 {"status": "duplicate"}` | `event_id` déjà traité ; aucun second effet |
| `200 {"status": "flagged"}` | authentique mais incohérent (montant ou devise absents ou différents, succès après échec/expiration, échec après succès) |
| `200 {"status": "unknown_reference"}` | référence inconnue, enregistrée et signalée |
| `400 invalid_payload` | signé mais illisible |
| `401 invalid_signature` | signature absente, fausse ou hors tolérance (300 s) ; journalisé, rien n'est stocké |
| `404 not_found` | fournisseur inconnu ou non configuré |

## 6. Personnel (finance)

Permission Django `payments.change_refund` **et** seconde authentification. Tant que L1-15 n'existe pas : `403 second_factor_required`, sauf en démonstration (`PAYMENTS_DEMO_STAFF_BYPASS`, faux fournisseur hors production). Sans la permission : `403 DENY_PERMISSION`.

| Route | Corps / réponse |
|---|---|
| `POST PAY staff/refunds/` (`Idempotency-Key`) | `{"payment_id", "amount", "reason_code", "notes"}` → `201 Refund` |
| `POST PAY staff/refunds/<uuid>/approve/` | → `200 Refund` (`SUBMITTED`) ; autre personne que le demandeur |
| `POST PAY staff/refunds/<uuid>/reject/` | → `200 Refund` (`REJECTED`) |
| `GET PAY staff/cases/?status=OPEN` | liste des écarts |
| `POST PAY staff/cases/<uuid>/resolve/` | `{"resolution_code", "notes"}` |

`Refund` : `{"id", "reference": "RFD-…", "status": "REQUESTED|APPROVED|SUBMITTED|REFUNDED|FAILED|REJECTED|CANCELLED", "payment_id", "amount", "currency", "reason_code", "source": "STAFF|SYSTEM", "created_at", "refunded_at"}`. Erreurs : `409 payment_not_refundable`, `refund_exceeds_payment`, `refund_not_rejectable`, `case_not_open`, `idempotency_conflict` ; `403 four_eyes_required`.

`Case` : `{"id", "case_type", "status": "OPEN|RESOLVED", "detail_code", "payment_id", "created_at", "resolution_code", "resolved_at"}`.

Non livrés : exports CSV, totaux de revenus, détail d'un paiement pour le personnel (admin Django en lecture seule à la place).

## 7. Services Python

- `apps.payments.services` : `precheck_payment`, `create_payment`, `cancel_payment`, `get_payment`, `has_open_payments`, `request_refund`, `approve_refund`, `reject_refund`, `resolve_case`, `reconcile`, `expire_due_payments`, `poll_refunds`.
- `apps.payments.plans_services` : `get_effective_limits(holder_type, holder_id)` (lecture ; **aucun** `consume`/`release` encore).
- Commandes : `expire_payments` (5 min), `poll_refunds` (10 min), `reconcile_payments` (quotidienne, la veille ; `--date`), `expire_entitlements` et `expire_promotions` (horaires), `fake_provider_deliver --all | --payment <ref>` (démonstration).

## 8. Gestion des codes côté front

| `code` | Comportement |
|---|---|
| `DENY_PERMISSION` | « Seul le propriétaire peut acheter » |
| `product_not_purchasable` | « Ce plan n'est pas encore en vente » |
| `purchase_already_open` | rediriger vers `purchases/<purchase_id>/` |
| `idempotency_conflict` | erreur interne : relire l'état, puis nouvelle clé |
| `payments_disabled` | « Paiements momentanément indisponibles » |
| `429` | conserver la clé, réessayer plus tard |
| réseau coupé après envoi | **ne pas régénérer la clé** ; rejouer la même requête |

## 9. Scénarios de démonstration (4 derniers chiffres du numéro)

`0001` succès · `0002` échec · `0003` expiration · `0004` succès différé (`fake_provider_deliver`) · `0005` webhook en double · `0006` webhook perdu (rattrapé par le rapprochement ou l'expiration) · `0007` montant différent · `0008` délai dépassé à la création · `0009` webhook avant la réponse (la réponse `201` porte alors `SUCCESSFUL`) · `0010` remboursement réussi · `0011` remboursement en échec. Autre fin : succès.

Avec `PAYMENTS_FAKE_AUTO_DELIVER=True`, le webhook des scénarios 0001, 0002, 0005, 0007 part environ 4 s après la réponse ; sinon lancer `python manage.py fake_provider_deliver --all`.
