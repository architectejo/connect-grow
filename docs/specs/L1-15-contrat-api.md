# L1-15 — Contrat d'API : back-office (interrupteurs, finance, seconde authentification)

Préfixe : `/api/v1/backoffice/`. Toutes les routes exigent un JWT et un droit Django (groupes `setup_roles`) ; aucune n'est publique.
Erreurs : `{detail, code}` ; refus de droit : 403 `DENY_PERMISSION` (ou `detail` DRF) ; 401 sans jeton.

## Seconde authentification (« step-up »)
Droit : tout compte portant un droit du back-office (interrupteurs, finance, remboursements). Durée de la fenêtre :
`IdentitySettings.staff_step_up_minutes` (défaut 10, 1 à 60, modifiable au back-office).

| Route | Corps | Réponse |
|---|---|---|
| `GET step-up/` | - | `{active, valid_until, validity_minutes}` |
| `POST step-up/request/` | - | 204 ; envoie un OTP SMS (10 min, 3 essais) au numéro du compte. 409 `no_phone`, 429 `otp_too_soon` (renvoi < 60 s) |
| `POST step-up/confirm/` | `{code}` | `{active: true, valid_until}` ; 400 `otp_invalid` / `otp_expired`, 429 `otp_attempts_exceeded` |

Journal : `STAFF_STEP_UP_OK`, `STAFF_STEP_UP_FAILED`. Les actions sensibles répondent 403 `second_factor_required` hors fenêtre.
Le même contrôle protège `POST /payments/staff/refunds/`, `approve`, `reject` et la résolution d'écarts (`staff_guard`).

## Interrupteurs de fonctionnalités
Droit : `platform_core.change_featureflag` (groupe Administrateur).

- `GET features/` : `{results: [{key, label, enabled}]}`. Clés : `events`, `ticketing`, `jobs`, `tenders`, `campaigns`, `subscriptions`, `messaging`, `geolocation`, `push`.
- `PATCH features/<key>/` `{enabled: bool}` : droit + step-up. 400 si non booléen, 404 `unknown_feature`. Journal `FEATURE_SWITCH_CHANGED` (`clé : enabled ancienne -> nouvelle`).
- `GET /api/v1/config/features/` (public) expose en plus `<clé>_enabled` pour chaque clé.
- Effet : middleware central `FeatureSwitchMiddleware` ; une écriture (POST/PUT/PATCH/DELETE) sur une fonction coupée répond 403 `{detail, code: 'feature_disabled'}`. Lectures inchangées ; routes `staff/` jamais bloquées ; retrait d'un consentement de géolocalisation ou d'un appareil push (DELETE) toujours permis. Se cumule avec les interrupteurs propres aux modules (`ticketing_enabled`, `donations_enabled`, `subscriptions_enabled`, `promotions_enabled`, `exchange_enabled`).

### Amendement QA-4 — chemins gouvernés par clé (écritures POST/PUT/PATCH/DELETE)
- `events` : `events/` hors `events/staff/` ; `ticketing` : `events/<slug>/orders/`, `events/manage/<id>/ticket-types|check-in/` ; `jobs` : `jobs/` ; `tenders` : `tenders/` ; `campaigns` : `campaigns/` hors `staff/` ; `subscriptions` : `subscriptions/` hors `staff/`.
- `messaging` : `interactions/conversations/…` (dont `read/`), `interactions/messages/…` et **`interactions/contacts/`** (POST « Envoyer un message » depuis une fiche d'offre : il ouvre une conversation). La révélation du numéro (`contacts/reveal/`) n'ouvre pas de conversation : non gouvernée. Lectures inchangées.
- `geolocation` : `geo/` (DELETE permis) ; `push` : `interactions/push/` (DELETE permis).

## Finance (lecture seule)
Droits : `payments.view_finance_dashboard` (tableau) et `payments.export_finance` (CSV, + step-up) ; groupe `Finance` (`setup_roles`). Aucune donnée personnelle (ni payeur, ni numéro, ni contexte).

- `GET finance/dashboard/?from=AAAA-MM-JJ&to=AAAA-MM-JJ&group_by=day|month` (défaut : 30 jours, max 366) :
  `period`, `receipts_by_purpose[{purpose_type, currency, count, item_amount, provider_fee, total_amount}]` (paiements `SUCCESSFUL` par date de confirmation ; tous les types dont ticket, subscription, donation, même à zéro), `receipts_series[{period, currency, count, total_amount}]`, `payment_statuses{statut: n}`, `refund_statuses{statut: {count, by_currency}}` (statuts indépendants, règle 8), `reconciliation{payments_to_reconcile, open_cases_by_type, open_cases_total, webhook_outcomes, last_runs}`. 400 `invalid` sur période ou regroupement invalide.
- `GET finance/export/?kind=payments|refunds|cases&from=&to=` : CSV (UTF-8, plafonné à 50 000 lignes) ; droit + step-up ; journal `FINANCE_EXPORT` (type, période, nombre de lignes).

## Amendement DEMO-5 — droits du personnel exposés au front
`GET /api/v1/accounts/me/` (et les réponses du même sérialiseur) contient en lecture seule :
`staff: {is_staff: bool, backoffice: {features: bool, finance: bool, finance_export: bool}}`.
Calcul côté serveur à partir des droits Django réels : `features` = `platform_core.change_featureflag`, `finance` = `payments.view_finance_dashboard`, `finance_export` = `payments.export_finance`. Tout est `false` pour un compte non staff ou inactif, même s'il détient le droit. Aucun nom de rôle ni de groupe. Sert uniquement à afficher ou masquer des liens ; l'autorisation (droit + step-up) reste vérifiée par chaque endpoint. Anonyme : 401.
