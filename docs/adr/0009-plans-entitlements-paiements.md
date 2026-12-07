# ADR 0009 — Plans, droits commerciaux (entitlements) et module `payments` générique (L1-11, L1-12)

- **Statut :** proposé (à valider par le chef de projet ; les points de la section 14 sont à faire valider par l'utilisateur)
- **Date :** 12/11/2026
- **Décideurs :** chef de projet (hypothèses C1 à C4, Q-CP1 à Q-CP3, marquées « à confirmer ») ; rédaction : architecte-technique
- **Tâches :** L1-11, L1-12 (analyse : `docs/specs/L1-11-L1-12-plans-paiements.md` ; contrat : `docs/specs/L1-11-L1-12-contrat-api.md`)
- **Références :** CLAUDE.md §4 (règles 2, 3, 5, 6, 7, 8, 9, 11, 12) et §5 ; CDC v1.2 §3.5, §3.14, §3.17, §5.4, §11 ; dossier client ENT-001 à 003, COM-001, 002, 006, doc 05, doc 08 ; ADR 0001, 0002, 0003, 0006 (amendé ici, section 9), 0007, 0008.

## 1. Contexte

Deux chantiers liés mais de nature différente :

- **L1-11 — droits commerciaux.** Un plan payant ouvre des capacités mesurables (offres actives, membres d'équipe, crédits de promotion, niveau d'analytics), jamais un rôle, une permission ni une vérification (règles 2 et 3). Prix, durées et quotas sont en base (règle 11). Le client n'a pas encore donné les prix ni les quotas (doc 05 §19 « TBD »).
- **L1-12 — socle financier.** Intention de paiement idempotente, confirmation signée du fournisseur seule source de vérité (règle 7), remboursement distinct (règle 8), journal immuable, rapprochement. Le module doit être **neutre** : il ne connaît ni plan, ni promotion, ni billet, ni modèle de reversement.

Existant pertinent :

- `payments.Transaction` (achat d'annonce, statut `HELD` « séquestre ») : contraire à la règle 9 et hors V1 ; module inerte (aucune route, aucune commande, aucune donnée de production).
- Aucun quota commercial dans le code ; `marketplace.services.count_active_offers` porte le commentaire « les quotas relèvent de L1-11 ». Plafonds anti-abus existants : section 6.
- Outbox (ADR 0003) en place ; `AuditLog` avec contexte (ADR 0006 A10) ; capacités d'organisation en constantes (`identity/capabilities.py`), `billing.*` renvoyé à L1-11 (ADR 0006 §5 et §7.2).

Contraintes : SQLite seul, code portable MySQL, ORM sans SQL brut, aucune unicité conditionnelle, pas de Celery/Redis, un module n'importe pas les modèles d'un autre, aucune transaction métier sur deux domaines (hors outbox), UUID partout.

## 2. Décisions

| # | Décision | Écartées |
|---|---|---|
| D1 | **Deux apps** : `payments` (refonte complète, générique) et `entitlements` (nouvelle : catalogue, prix, achats, droits, quotas). Dépendance **à sens unique** : `entitlements` appelle `payments.services` ; `payments` n'importe jamais `entitlements` (test de frontières). Le retour passe par événements. | Une seule app « billing » : mélange le sens de l'objet payé et le moteur de paiement ; empêche de brancher billets et promotions sans traîner les plans. |
| D2 | **Le lien paiement ↔ droit se fait par UUID et par événement.** `Payment.purpose_type='plan'`, `Payment.purpose_id=<Purchase.id>` ; `Purchase.payment_id` (UUID, sans clé étrangère). L'activation se fait dans un abonné `entitlements.activate_purchase_on_payment` de l'événement `payments.payment_succeeded`. Jamais d'activation sur retour d'écran ni sur réponse de création (règle 7). | Transaction commune achat + paiement : interdite (deux domaines). Appel direct de `entitlements` par `payments` : cycle. |
| D3 | **Catalogue versionné et immuable une fois publié** : `Product` (code stable) → `ProductVersion` (période, capacités, prix) ; toute modification crée une nouvelle version ; un droit reste lié à la version achetée. Un seul état `PUBLISHED` par produit, garanti en service (pas d'unicité conditionnelle). | Version modifiable en place : un changement de prix ou de quota réécrit les droits déjà payés. |
| D4 | **Pas de type de limite « montant »** (écart volontaire avec doc 05 §11, hypothèse C1). Types : `BOOLEAN`, `COUNT`, `STORAGE`, `DURATION`, `LEVEL`. Un crédit de promotion est un **nombre** de promotions, flux consommé et expirant avec le droit (non transférable, non remboursable). Le modèle refuse un type `AMOUNT` (validation + test). | Crédit en monnaie : portefeuille déguisé (règle 9). |
| D5 | **Journal financier = journal d'événements append-only**, sans compte, sans sens débit/crédit, sans solde (hypothèse C2). Aucun champ nommé solde/balance/wallet (test de schéma). Les totaux d'exploitation (revenus par type d'objet, par devise et par jour) sont calculés à la lecture. | `LedgerEntry` en partie double (doc 13) : dérive vers un solde. |
| D6 | **Plan = période prépayée** (hypothèse C3). Le renouvellement est un **nouvel achat payé explicitement**, avec rappel avant échéance. Aucun mandat, aucun moyen de paiement conservé, aucun prélèvement automatique. | Prélèvement récurrent : conserve un moyen de paiement (règle 9, SUB-001). |
| D7 | **V1 = Free + 4 plans du CDC** (hypothèse C4). Le moteur gère les passes (famille `PASS`, empilement additif), aucun passe n'est livré. Enterprise reste hors plateforme. Les 4 plans sont semés **inactifs, sans prix, sans capacité** : non achetables tant que le client n'a pas répondu (Q-CLI9, Q-CLI10). | Inventer des prix ou des quotas. |
| D8 | **Pas de réinitialisation de `payments`.** Migration `0002` additive qui supprime `Transaction` après une garde « la table doit être vide » (sinon la migration échoue sans rien supprimer) et crée les nouveaux modèles ; retour arrière = recréation de la table vide. Écarte la réinitialisation proposée en Q-CP1 : le module étant inerte, supprimer par migration est équivalent, réversible et ne casse aucune base locale. **Demande l'accord de l'utilisateur** (suppression d'un modèle). | Régénérer `0001` (ADR 0002) : force tous les développeurs à recréer leur base pour un gain nul. |
| D9 | **Verrou de service portable** (section 8) : première instruction de la transaction = `UPDATE` d'un compteur de verrou sur la ligne protégée (`lock_seq = lock_seq + 1`), puis lecture, contrôle, écriture. Sous SQLite l'UPDATE prend le verrou d'écriture (le suivant attend `timeout`, pas d'erreur de promotion de lecture, cf. ADR 0003 §8) ; sous MySQL il prend le verrou de ligne InnoDB. Aucune contrainte conditionnelle, aucun `SKIP LOCKED`. Helper unique `apps/common/locking.py`. | `select_for_update` seul : sans effet sous SQLite. Contrainte d'unicité conditionnelle : interdite. |
| D10 | **Transitions d'état par compare-and-set** : `Model.objects.filter(pk=…, status__in=<états sources>).update(status=<cible>)` ; 0 ligne = quelqu'un a déjà transitionné, on relit et on décide. Utilisé pour paiement, remboursement, achat, droit. | Lecture puis écriture : course entre webhook et rapprochement. |
| D11 | **Capacité `billing.*`** (amende ADR 0006 §5, hypothèse Q-CP2) : `billing.purchase` = OWNER ; `billing.view` = OWNER et ADMIN. Contextes personnel et prestataire : le titulaire a les deux (elles ne commencent pas par `org.`). Aucun plan ne modifie la matrice. | Laisser tout membre acheter : un éditeur engagerait l'organisation. |
| D12 | **Actions financières du personnel refusées tant que L1-15 n'existe pas** (Q-CP3) : le service appelle un crochet `payments/staff_guard.py` (`second_factor_ok(actor) -> bool`) qui renvoie faux ; refus 403 `second_factor_required`. L1-15 remplace le crochet. | Autoriser sans seconde authentification « temporairement » : jamais retiré. |
| D13 | **Fournisseur choisi par configuration** : variable d'environnement `PAYMENTS_PROVIDER` ; secrets en environnement seulement. Le faux fournisseur exige `PAYMENTS_ALLOW_FAKE_PROVIDER=True` **et** `DJANGO_ENV` différent de `production` ; sinon contrôle Django bloquant au démarrage (`payments.E001`). Aucun repli silencieux. | Test `if` dans les consommateurs. |
| D14 | **Événements webhooks rejetés non stockés** dans `ProviderEvent` (écart avec la spec L1-12e, « signature vérifiée oui/non ») : un événement non signé ne mérite pas de réserver un identifiant fournisseur (un attaquant bloquerait l'identifiant légitime par l'unicité). Il est tracé par `AuditLog('WEBHOOK_REJECTED')` avec un code de motif, sans corps. | Stocker les rejets : pollution et déni d'idempotence. |
| D15 | **Un nouvel essai après échec = nouvel achat** (et donc nouveau paiement, nouveau droit `PENDING`). L'ancien achat est clos, son droit révoqué (jamais actif). Tant qu'un achat est ouvert pour le même titulaire et produit, un second achat est refusé (`purchase_already_open`). | Plusieurs paiements par achat : états croisés, prix périmé. |
| D16 | **Pas de demande de remboursement par l'utilisateur dans l'API V1.** Un remboursement est créé par le système (`payments.services.request_refund`, par un consommateur) ou par le personnel (services prêts, HTTP avec L1-15). Le parcours utilisateur de réclamation relève du support (COM-007, hors périmètre). | Remboursement créé par l'utilisateur : bloque le plafond cumulé par de simples demandes. |

## 3. Frontières et dépendances

```
identity  <──(authorize_on, can, get_context_recipients)──  payments, entitlements
moderation <──(record_audit, record_settings_change)──────  payments, entitlements
platform_core <──(publish_event, subscribe)───────────────  payments, entitlements, notifications
payments  <──(create_payment, precheck, cancel, get_payment)  entitlements        (sens unique)
entitlements <──(consume, release, check_access, register_usage_source)  marketplace, identity, L1-13, L1-14
notifications  s'abonne aux événements de payments et d'entitlements
```

Règles : `entitlements` n'importe jamais `payments.models` ; `payments` n'importe rien d'`entitlements` ; `marketplace` et `identity` n'importent jamais `entitlements.models`. Ajouter `entitlements` à `ALL_DOMAINS` (`common/tests.py`). Ces tests de frontières existent déjà ; ajouter : « `payments` n'importe pas `entitlements` ».

## 4. Modèle de données — `payments`

Tous les modèles héritent de `BaseModel`. Montants : `DecimalField(max_digits=12, decimal_places=2)`, jamais de flottant. Devises : `CharField(3)` parmi `USD`, `CDF`. Aucune clé étrangère hors du domaine ; l'utilisateur est référencé par `UUIDField` (`payer_id`, `requested_by_id`…), sans clé étrangère : les écritures financières survivent à un compte supprimé (durée à fixer, Q-CLI15) et aucune cascade ne les détruit. Dette signalée : la suppression de compte doit consulter `payments.services.has_open_payments(user_id)` (à brancher sur `account_blockers`, tâche P2).

**`PaymentsSettings(SingletonSettingsModel)`** : `payments_enabled` Boolean (défaut vrai) ; `payment_window_minutes` PositiveSmallInteger (défaut 30, 5 à 1440) ; `webhook_tolerance_seconds` PositiveSmallInteger (défaut 300) ; `four_eyes_threshold_usd`, `four_eyes_threshold_cdf` Decimal(12,2) **nuls** (nul = toujours deux personnes, Q-CLI19) ; `fee_passthrough` Boolean (défaut faux : frais affichés à 0, Q-CLI21) ; `reconciliation_hour` PositiveSmallInteger (défaut 2) ; `reconciliation_timezone` CharField(40) (défaut `Africa/Kinshasa`). Modifs par `moderation.record_settings_change` (`PAYMENTS_SWITCH_CHANGED`). **Aucun champ de taux** (règle 6 ; test de schéma sur les noms `percent`, `rate`, `commission`, `taux`).

**`PurposeSwitch`** : `purpose_type` CharField(30) unique, `enabled` Boolean, `requires_direct_payout` Boolean (vrai pour `ticket`, `subscription`, `donation`). Semé par migration : `plan`, `promotion` (enabled = vrai, mais la création reste refusée tant que `PAYMENTS_PROVIDER` n'est pas valide : « actif une fois le fournisseur configuré ») ; `ticket`, `subscription`, `donation` (enabled = faux, `requires_direct_payout` = vrai). L'activation d'un type à `requires_direct_payout` est refusée par le service tant que l'adaptateur actif ne déclare pas `supports_merchant_payout = True` (L1-12m). Les types sont des chaînes déclarées dans `payments/purposes.py` (constantes) ; `payments` n'en connaît pas le sens.

**`Payment`**

| Champ | Type | Remarque |
|---|---|---|
| `public_reference` | CharField(20), unique | `PAY-` + 8 caractères base32 aléatoires ; **référence marchand envoyée au fournisseur** et titre du reçu |
| `idempotency_key` | CharField(100) | unique avec `payer_id` : `uniq (payer_id, idempotency_key)` (inconditionnelle) |
| `request_fingerprint` | CharField(64) | SHA-256 des paramètres canoniques (objet, montant, devise, contexte, moyen) ; détecte `idempotency_conflict` |
| `payer_id` | UUID, indexé | utilisateur payeur |
| `payer_context_type` / `payer_context_id` | CharField(20) / UUID | contexte pour lequel on paie |
| `purpose_type` / `purpose_id` | CharField(30) / UUID | objet payé, opaque ; index `(purpose_type, purpose_id)` |
| `beneficiary_type` / `beneficiary_id` | CharField(20) défaut `platform` / UUID nul | neutralité L1-12m ; toujours `platform` pour `plan`, `promotion` |
| `item_amount`, `provider_fee`, `total_amount` | Decimal(12,2) | prix de l'objet ; frais du fournisseur (0 si `fee_passthrough` faux) ; total débité. Invariant : `total = item + fee` (validation) |
| `currency` | CharField(3) | |
| `method` | CharField(20) | `MPESA`, `ORANGE_MONEY`, `AIRTEL_MONEY`, `CARD` ; sous-ensemble déclaré par l'adaptateur |
| `msisdn_last4` | CharField(4), blank | seul reste du numéro (règle 10) ; le numéro complet n'est jamais stocké ni journalisé |
| `provider` | CharField(30) | |
| `provider_reference` | CharField(100), nul, unique | NULL tant que non connue (plusieurs NULL permis, portable) |
| `status` | CharField(24) | `INITIATED`, `PENDING`, `SUCCESSFUL`, `FAILED`, `EXPIRED`, `CANCELLED`, `RECONCILIATION_REQUIRED` |
| `status_reason` | CharField(40), blank | code normalisé (`provider_rejected`, `window_elapsed`, `amount_mismatch`…) |
| `expires_at`, `confirmed_at` | DateTime, nul pour le second | |
| `lock_seq` | PositiveInteger défaut 0 | verrou D9 |

Index : `(status, expires_at)` (cron), `(payer_id, created_at)`, `(provider, created_at)`. **`UNKNOWN` n'est pas un statut** : un état indéterminé est `RECONCILIATION_REQUIRED` (écart assumé avec doc 08 §4, un état de moins sans perte d'information).

Transitions autorisées (toute autre = erreur de programmation, test exhaustif) :

| De | Vers |
|---|---|
| `INITIATED` | `PENDING`, `SUCCESSFUL` (webhook avant la fin de la création), `FAILED`, `CANCELLED`, `EXPIRED`, `RECONCILIATION_REQUIRED` |
| `PENDING` | `SUCCESSFUL`, `FAILED`, `EXPIRED`, `RECONCILIATION_REQUIRED` |
| `RECONCILIATION_REQUIRED` | `SUCCESSFUL`, `FAILED`, `EXPIRED` (seulement par confirmation fournisseur vérifiée ou résolution de cas du personnel) |
| `SUCCESSFUL`, `FAILED`, `EXPIRED`, `CANCELLED` | aucune. Un événement contraire ouvre un cas et, hors `SUCCESSFUL`, passe à `RECONCILIATION_REQUIRED` (succès tardif après `FAILED`, `EXPIRED`, `CANCELLED`) |

**`ProviderEvent`** : `provider` CharField(30), `provider_event_id` CharField(100), unique `(provider, provider_event_id)` ; `kind` CharField(12) (`PAYMENT`, `REFUND`) ; `merchant_reference` CharField(20), blank ; `provider_reference` CharField(100), blank ; `payload` JSONField **filtré par liste blanche** (identifiant, type, références, montant, devise, statut, date ; jamais de numéro, de secret ni d'en-tête) ; `outcome` CharField(24) (`APPLIED`, `DUPLICATE_STATE`, `UNKNOWN_REFERENCE`, `MISMATCH`, `INCOHERENT`) ; `payment` FK `Payment` nul, `refund` FK `Refund` nul (même domaine). Insertion d'abord (l'unicité fait l'idempotence : `IntegrityError` = doublon, réponse 200).

**`Refund`** : `payment` FK (PROTECT) ; `amount` Decimal(12,2) ; `currency` CharField(3) (= celle du paiement) ; `status` CharField(16) : `REQUESTED`, `UNDER_REVIEW`, `APPROVED`, `SUBMITTED`, `PROCESSING`, `REFUNDED`, `FAILED`, `CANCELLED`, `REJECTED` ; `reason_code` CharField(30) ; `notes` TextField (1 000 caractères max, validé, pas de donnée personnelle) ; `source` CharField(8) (`SYSTEM`, `STAFF`) ; `requested_by_id`, `approved_by_id` UUID nuls ; `approved_at`, `submitted_at`, `refunded_at` ; `idempotency_key` CharField(100), unique ; `provider_refund_reference` CharField(100), nul, unique ; `failure_reason` CharField(40), blank ; `retry_of` FK `Refund` nul ; `lock_seq` (non utilisé : le verrou est pris sur la ligne `Payment`). **Plafond** : à la création **et** à l'approbation, sous verrou D9 de la ligne `Payment`, la somme des remboursements en statuts `REQUESTED`, `UNDER_REVIEW`, `APPROVED`, `SUBMITTED`, `PROCESSING`, `REFUNDED` plus le nouveau montant ne dépasse pas `payment.total_amount` (hypothèse : les frais du fournisseur sont remboursables ; à valider, Q-CLI21). Le `Payment` d'origine n'est **jamais** modifié par un remboursement (règle 8 ; test d'égalité avant/après). Approbation : `approved_by_id != requested_by_id` si `amount > seuil` (nul = toujours). `APPROVED` ≠ `REFUNDED` : le passage à `REFUNDED` n'a lieu que sur confirmation signée (webhook ou interrogation fournisseur vérifiée).

**`LedgerEntry`** (append-only) : `occurred_at` DateTime ; `entity_type` CharField(12) (`PAYMENT`, `REFUND`, `CASE`) ; `payment` FK `Payment` ; `refund` FK nul ; `from_status`, `to_status` CharField(24) ; `amount` Decimal(12,2), `currency` ; `source` CharField(16) (`WEBHOOK`, `RECONCILIATION`, `EXPIRATION`, `USER`, `SYSTEM`, `STAFF`) ; `reason_code` CharField(40), blank ; `provider_reference` CharField(100), blank ; `provider_event` FK nul ; `compensates` FK `LedgerEntry` nul ; `case_reference` CharField(40), blank. Immuabilité : `save()` lève si l'objet existe déjà ; `delete()` lève ; un `QuerySet` personnalisé lève sur `update()` et `delete()` ; admin en lecture seule ; test dédié. **L'`id` d'une entrée est l'identifiant de transition** (`transition_id`) : clé de déduplication des notifications et des abonnés. Une correction est une nouvelle entrée `compensates=<id>`, jamais une modification.

**`ReconciliationRun`** : `provider`, `run_date` Date, `status` (`RUNNING`, `COMPLETED`, `FAILED`), `started_at`, `finished_at`, `local_count`, `provider_count`, `cases_opened` (PositiveInteger), `error_code` CharField(40), unique `(provider, run_date)` (rejouer le même jour reprend la même ligne : idempotent). **`ReconciliationCase`** : `run` FK nul, `payment` FK nul, `refund` FK nul, `case_type` CharField(32) (`AMOUNT_MISMATCH`, `LOCAL_SUCCESS_PROVIDER_FAILED`, `PROVIDER_DUPLICATE`, `UNKNOWN_PROVIDER_PAYMENT`, `MISSING_WEBHOOK`, `REFUND_STALE`, `INCOHERENT_EVENT`), `status` (`OPEN`, `RESOLVED`), `dedup_key` CharField(120), unique (ex. `AMOUNT_MISMATCH:<payment_id>:<date>`), `detail_code` CharField(40), `resolved_by_id` UUID nul, `resolved_at`, `resolution_code` CharField(30), `notes` (1 000 max). Index `(status, created_at)`.

**`FakeProviderEntry`** (utilisé seulement par le faux fournisseur) : `merchant_reference`, `provider_reference`, `kind` (`PAYMENT`, `REFUND`), `amount`, `currency`, `status`, `scenario` CharField(20), `event_sent` Boolean. Sert d'« état distant » (interrogation de statut et relevé journalier) ; migration présente dans tous les environnements, table vide hors développement.

## 5. Modèle de données — `entitlements`

**`EntitlementsSettings(SingletonSettingsModel)`** : `grace_days` PositiveSmallInteger (défaut **0**, Q-CLI12) ; `renewal_reminder_days` PositiveSmallInteger (défaut 7, provisoire) ; `refund_full_policy` CharField(10) (`SUSPEND` défaut, `REVOKE`, `KEEP`) ; `refund_partial_policy` CharField(10) (`KEEP` défaut, `SUSPEND`) ; `orphan_purchase_minutes` PositiveSmallInteger (défaut 30). Valeurs marquées provisoires dans l'aide du champ.

**`Capability`** : `code` CharField(40) unique (`CAP-PUB-LISTING`, `CAP-PROMO-CREDIT`, `CAP-ANALYTICS`, `CAP-TEAM-MEMBER` actives ; autres codes de doc 05 §12 déclarés **inactifs**) ; `label` CharField(120) ; `limit_type` CharField(10) (`BOOLEAN`, `COUNT`, `STORAGE`, `DURATION`, `LEVEL`) ; `consumption_mode` CharField(6) (`NONE` : lecture seule, `STOCK` : occupation courante libérable, `FLOW` : unités consommées dans la fenêtre d'un droit) ; `applicable_holder_types` JSONField (liste) ; `is_active`. Les constantes de code des quatre capacités V1 vivent dans `entitlements/capabilities.py` ; un code inconnu ou inactif demandé par le code applicatif lève `UnknownEntitlementCapability` (erreur de programmation) ; contrôle Django `entitlements.E001` : les constantes existent en base.

**`Product`** : `code` CharField(50) unique ; `family` CharField(8) (`PLAN`, `PASS`) ; `is_free` Boolean ; `is_active` Boolean ; `sort_order`. **`ProductVersion`** : `product` FK, `version` PositiveSmallInteger, unique `(product, version)` ; `status` CharField(10) (`DRAFT`, `PUBLISHED`, `RETIRED`) ; `name` CharField(120), `description` TextField ; `eligible_holder_types` JSONField ; `period_days` PositiveSmallInteger nul (nul pour Free) ; `published_at`. **`ProductVersionCapability`** : `version` FK, `capability` FK, unique `(version, capability)` ; `limit_int` BigInteger nul (compte, octets, jours, rang de niveau) ; `unlimited` Boolean ; `level_code` CharField(20), blank ; `stacking` CharField(3) (`MAX` pour les plans, `ADD` pour les passes) ; `is_provisional` Boolean. **`ProductPrice`** : `version` FK, `currency`, `amount` Decimal(12,2), unique `(version, currency)`. Une version `PUBLISHED` ou `RETIRED` est en lecture seule (le service lève ; l'admin la rend en lecture seule). Un produit est **achetable** dans une devise si : `Product.is_active`, version `PUBLISHED`, prix dans cette devise, `period_days` non nul, `eligible_holder_types` contient le type du titulaire, et `payments` autorise le type `plan`. Sinon `product_not_purchasable` (aucun paiement créé).

**`Purchase`** (acte commercial ; instantané du prix) : `holder_type`, `holder_id`, `buyer_id` (UUID), `product_version` FK, `product_code` CharField(50), `currency`, `price_paid` Decimal(12,2), `status` CharField(12) (`OPEN`, `COMPLETED`, `CLOSED`), `close_reason` CharField(30), `payment_id` UUID nul **unique** (NULL multiples permis), `idempotency_key` CharField(100) unique avec `buyer_id`, `renews_entitlement_id` UUID nul, `paid_at`. Index `(holder_type, holder_id, status)`.

**`Entitlement`** : `holder_type`, `holder_id`, `product_version` FK, `purchase` FK nul (nul = octroi, L1-11j non planifié), `source` (`PURCHASE`, `GRANT`), `status` CharField(10) (`PENDING`, `ACTIVE`, `SUSPENDED`, `EXPIRED`, `REVOKED`), `starts_at`, `expires_at`, `grace_until` (nuls), `status_reason` CharField(30), `reminded_at` nul. **Droit effectif** = `status=ACTIVE` et `starts_at <= now < grace_until` (le futur permet un renouvellement mis en file). Index `(holder_type, holder_id, status)`, `(status, expires_at)`. **`EntitlementHistory`** (append-only, même immuabilité que le journal) : `entitlement` FK, `from_status`, `to_status`, `reason`, `source_ref` UUID (ex. identifiant de transition de paiement), `actor_id` nul ; unique `(entitlement, source_ref, to_status)` : idempotence des transitions provoquées par événement.

**`HolderLock`** : `holder_type`, `holder_id`, unique `(holder_type, holder_id)`, `lock_seq`. Créée à la demande (`get_or_create`, `IntegrityError` rattrapée) ; sert de verrou D9 pour achats, activations et consommations d'un titulaire. **`QuotaCounter`** : `holder_type`, `holder_id`, `capability` FK, `window_key` CharField(40) (`STOCK`, ou l'UUID hexadécimal du droit pour un flux), `used` PositiveInteger ; unique `(holder_type, holder_id, capability, window_key)`. **`QuotaConsumption`** : `counter` FK, `reference_type` CharField(30), `reference_id` UUID, `amount` PositiveInteger, `status` (`ACTIVE`, `RELEASED`), `released_at`, `entitlement_id` UUID nul ; unique `(counter, reference_type, reference_id)` (inconditionnelle : la même référence rejouée ne compte pas deux fois ; une libération puis une reconsommation réactive la même ligne). `QuotaCounter.used` est un cache de la somme des lignes `ACTIVE` ; la table `QuotaConsumption` est la vérité (recalculée par `reconcile_quota_usage`).

## 6. Inventaire des quotas existants

| Limite actuelle | Où (au 12/11/2026) | Nature | Décision |
|---|---|---|---|
| Offres actives par contexte vendeur | **Aucun plafond** (`marketplace.services.count_active_offers`) | **Commerciale** | `CAP-PUB-LISTING`, mode `STOCK`. Free semé « illimité, provisoire » pour **ne rien changer** tant que Q-CLI10 est ouverte. Branchement : L1-11-W. |
| Membres d'équipe d'une organisation | **Aucun plafond** (`add_member`, acceptation d'invitation) | **Commerciale** | `CAP-TEAM-MEMBER`, mode `STOCK`, titulaire `ORGANIZATION` seulement ; Free « illimité, provisoire ». Compte les `Membership` actives. Branchement : L1-11-W. |
| Crédits de promotion | n'existe pas | Commerciale (nombre) | `CAP-PROMO-CREDIT`, mode `FLOW`, Free = 0 explicite. Consommé par L1-13. |
| Niveau d'analytics, export CSV | n'existe pas | Commerciale (niveau) | `CAP-ANALYTICS`, mode `NONE`, Free = niveau de base. Lu par L1-14. |
| 10 organisations par compte (`IdentitySettings.max_organizations_per_account`) | identity | **Anti-abus** | Reste dans `IdentitySettings`. Aucun plan ne la relève (test). |
| 5 catégories par contexte (`max_categories_per_context`) | identity | Anti-abus / qualité du profil | Reste. |
| 20 invitations en attente par organisation (`max_pending_invitations`) | identity | Anti-abus | Reste ; distinct du quota de membres. |
| 8 photos par offre (`OfferImage.MAX_IMAGES_PER_OFFER`, CDC §3.2) | marketplace (constante) | **Règle de fiche**, pas un droit vendu | Reste. **Dette** (règle 11) : devrait devenir un réglage `MarketplaceSettings` ; hors L1-11. Si le client vend « plus de photos », ce sera une capacité inactive de doc 05 §12 activée à ce moment. |
| Quotas de révélation de numéro 24 h (`reveal_daily_limit_*`) | marketplace (déjà réglages) | Anti-abus | Reste. |
| Limitations de débit DRF (`DEFAULT_THROTTLE_RATES`) | settings | Anti-abus technique | Reste. |

**Critère** : une limite est commerciale si le client la vend dans le doc 05 §12 ; elle est anti-abus si elle protège la plateforme et s'applique à tous de la même façon. Une limite n'est jamais les deux. Test : les valeurs `IdentitySettings` et `MarketplaceSettings` sont identiques avec et sans plan.

## 7. Quotas : API de service (`entitlements/services.py`, seule porte d'entrée)

Signatures (les consommateurs n'importent que ce module) :

- `get_effective_limits(holder_type, holder_id, capability_codes=None) -> dict[code, EffectiveLimit]` — `EffectiveLimit(limit, unlimited, level, used, remaining, ui_state, upgrade_available, pass_available, sources)`. Calcul : limite du produit **Free** (baseline, `stacking=MAX`) ; plus, parmi les droits **effectifs** du titulaire, la plus haute limite `MAX` et la somme des limites `ADD`. Capacité absente de Free et sans droit : **non accordée** (jamais zéro implicite : un zéro est une ligne Free explicite). `ui_state` : `FREE`, `INCLUDED`, `LIMIT_REACHED`.
- `check_access(holder_type, holder_id, capability, *, amount=1) -> None` — lève `EntitlementDenied` (403, code `DENY_ENTITLEMENT`) si le droit ou la place manque ; sans effet de bord. Pour les capacités `BOOLEAN` et `LEVEL` (lecture).
- `consume(holder_type, holder_id, capability, *, reference_type, reference_id, amount=1) -> Consumption` — atomique et idempotent par référence (section 8). Lève `EntitlementDenied`.
- `release(holder_type, holder_id, capability, *, reference_type, reference_id) -> None` — idempotent (libérer deux fois ne décompte qu'une fois) ; appelé **explicitement** par le module propriétaire quand l'objet est supprimé, archivé ou expire.
- `register_usage_source(capability_code, fn(holder_type, holder_id) -> int)` — chaque module propriétaire déclare comment il compte l'occupation réelle (`marketplace.count_active_offers`, nombre de membres actifs). Appelée au démarrage (`AppConfig.ready`). Sert **uniquement** à la commande `reconcile_quota_usage` (cron quotidien) : elle compare `QuotaCounter.used` à la source et corrige les écarts (`QUOTA_USAGE_CORRECTED` dans l'`AuditLog`). C'est le filet contre la dérive quand un module oublie `release`.

Corps d'erreur `DENY_ENTITLEMENT` : `{"detail": "...", "code": "DENY_ENTITLEMENT", "entitlement": {"capability": "CAP-PUB-LISTING", "reason": "limit_reached", "limit": 3, "used": 3, "upgrade_available": true, "pass_available": false}}` ; `reason` ∈ `not_granted`, `limit_reached`, `not_applicable` (type de titulaire non concerné). Ce sont des données : le front fabrique le texte. `CodedAPIException` reçoit un paramètre optionnel `extra` (petit changement dans `common/exception_handler.py`, tâche E2).

**Ordre d'évaluation imposé aux appelants** (ADR 0006 §7.2 conservé) : garde du compte → permission de rôle (`authorize_on`) → éligibilité de l'objet → **`consume` / `check_access`** → écriture. Un refus de permission ne révèle jamais l'état du plan (test d'ordre). Les fonctions de `identity` ne reçoivent toujours ni plan, ni prix, ni droit (test d'introspection étendu à `entitlements`).

**Ce qui ne dépend d'aucun droit** (liste fermée, test par capacité) : recherche, fiches publiques, favoris, contact, avis, signalement, changement de contexte, lecture et modification de ses propres offres existantes. **Downgrade** : seule la création/réactivation est refusée ; rien n'est supprimé, archivé ni masqué (`used > limit` est affiché, pas corrigé).

## 8. Concurrence : verrou de service portable

Helper `apps/common/locking.py` :

```python
def lock_row(model, pk):            # première instruction du bloc atomic
    n = model.objects.filter(pk=pk).update(lock_seq=F('lock_seq') + 1)
    if n == 0: raise LockTargetMissing
```

Règles : (1) appelé **en premier** dans `transaction.atomic()` (sinon, sous MySQL REPEATABLE READ, une lecture antérieure fige un instantané périmé) ; (2) le contrôle et l'écriture suivent dans la même transaction ; (3) pas d'appel réseau ni d'événement externe sous verrou ; (4) un seul verrou par transaction (pas d'interblocage ordonné). Cas :

- **`consume`** : `lock_row(HolderLock)` → `get_or_create(QuotaCounter)` → lire la ligne `QuotaConsumption` de la référence (si `ACTIVE`, renvoyer sans rien changer ; si `RELEASED`, réactiver) → calculer la limite effective → comparer `used + amount` → insérer et incrémenter. Test de concurrence : N threads sur la dernière unité, une seule réussit (SQLite sur fichier ; script manuel `scripts/check_quota_concurrency.py` à refaire sous MySQL, ajouté au registre de recette MySQL).
- **Plafond de remboursements** : `lock_row(Payment)` → somme des remboursements non négatifs → comparaison → insertion. Même test.
- **Création de paiement idempotente** : `INSERT` direct avec unicité `(payer_id, idempotency_key)` ; `IntegrityError` → relire, comparer l'empreinte (égale : rejouer la réponse ; différente : `idempotency_conflict`). Pas de verrou nécessaire.
- **Application d'un événement fournisseur** : `lock_row(Payment)` puis compare-and-set (D10).
- **Achat** : `lock_row(HolderLock)` ; garde « un seul achat ouvert par (titulaire, produit) ».

## 9. Amendement à l'ADR 0006 (matrice de capacités)

Ajouter à `identity/capabilities.py` (la matrice reste testée case par case, rôle × capacité × résultat) :

| Capacité | O | A | E | An | Remarque |
|---|---|---|---|---|---|
| `billing.purchase` | O | N | N | N | acheter ou renouveler un plan |
| `billing.view` | O | O | N | N | achats, paiements, échéances, montants |

Contextes `USER` et `PROVIDER` : le titulaire a les deux (`PERSONAL_CAPABILITIES`, elles ne commencent pas par `org.`). Un membre sans `billing.view` voit seulement, par l'endpoint `summary`, les limites et l'usage (« 3 membres sur 5 »), jamais les prix, produits, paiements ou échéances. `billing.*` n'est ouverte par **aucun plan** (règle 2).

## 10. Événements de domaine (outbox, ADR 0003)

À déclarer dans `platform_core/catalog.py`. Charges utiles : UUID, codes et montants en **chaîne décimale** ; **aucun numéro de téléphone, aucun nom, aucun secret** ; le montant ne sert qu'à la vérification croisée du consommateur.

| Type | Émetteur | Abonnés | Charge utile |
|---|---|---|---|
| `payments.payment_pending` (v1) | `payments.create_payment`, à la bascule en `PENDING` | `notifications.notify_payment_pending` (L1-12k) | `payment_id, transition_id, purpose_type, purpose_id, payer_id, payer_context_type, payer_context_id` |
| **`payments.payment_succeeded` (v1)** | passage à `SUCCESSFUL` : webhook, interrogation fournisseur ou rapprochement, **une seule fois** (garanti par le compare-and-set) | `entitlements.activate_purchase_on_payment` ; `notifications.notify_payment_succeeded` ; plus tard L1-13 (promotions) et L2-02 (billets) | `payment_id, transition_id, purpose_type, purpose_id, payer_id, payer_context_type, payer_context_id, item_amount, total_amount, currency, confirmed_at, source` (`WEBHOOK`, `RECONCILIATION`, `STAFF`) |
| `payments.payment_closed` (v1) | `FAILED`, `EXPIRED`, `CANCELLED` | `entitlements.close_purchase_on_payment_end` ; `notifications.notify_payment_closed` | idem + `final_status`, `reason_code` |
| `payments.payment_flagged` (v1) | `RECONCILIATION_REQUIRED` ou cas ouvert | aucun abonné (`no_subscriber=True` jusqu'à L1-15 : alerte finance) | `payment_id, transition_id, case_type` |
| `payments.refund_changed` (v1) | `SUBMITTED`, `REFUNDED`, `FAILED` | `entitlements.reevaluate_on_refund` (sur `REFUNDED` seulement) ; `notifications.notify_refund_changed` | `refund_id, transition_id, payment_id, purpose_type, purpose_id, payer_id, payer_context_type, payer_context_id, amount, currency, refund_status, payment_total, cumulative_refunded, is_full` |
| `entitlements.entitlement_changed` (v1) | toute transition de droit | `notifications.notify_entitlement_changed` (destinataires : `identity.get_context_recipients(type, id, 'billing.view')`) | `entitlement_id, holder_type, holder_id, product_code, from_status, to_status, reason, expires_at` |
| `entitlements.entitlement_expiring_soon` (v1) | commande `remind_entitlement_renewals` | `notifications.notify_entitlement_expiring` | `entitlement_id, holder_type, holder_id, product_code, expires_at` |

**Contrat d'idempotence côté consommateur** (obligatoire pour tout abonné de `payments.*`, rappelé en test) : (1) l'événement peut être livré plus d'une fois (relance admin, reprise après plantage) ; (2) la déduplication s'appuie sur une **clé naturelle** : la transition `OPEN → COMPLETED` de `Purchase` par compare-and-set sous `HolderLock` (le second passage voit `COMPLETED` et sort sans rien écrire), et `EntitlementHistory` unique `(entitlement, source_ref=transition_id, to_status)` ; (3) l'abonné filtre `purpose_type` (il ignore sans erreur un événement qui ne concerne pas les plans, la livraison passe `done`) ; (4) il **vérifie** `purpose_id → Purchase`, `total_amount`/`currency` du paiement contre `price_paid`/`currency` de l'achat ; un écart lève `PermanentEventError` (livraison `dead`, alerte opérateur) : jamais d'activation sur un montant discordant ; (5) **confirmation tardive** (le personnel résout un cas en succès après que l'achat a été clos) : si l'achat est `CLOSED` pour `payment_closed` et le droit `REVOKED` avec `status_reason='payment_closed'`, l'abonné les rouvre (`AuditLog('PAYMENT_LATE_CONFIRMATION_APPLIED')`) : un paiement valide ne reste jamais sans droit ; (6) aucun e-mail, SMS ni appel externe dans l'abonné.

## 11. Flux principaux

**Achat d'un plan** (aucune transaction ne couvre deux domaines) :

1. Vue : `X-Context` résolu, `authorize(ctx, 'billing.purchase')`, `Idempotency-Key` obligatoire.
2. `payments.services.precheck_payment(...)` : interrupteurs, fournisseur configuré, moyen accepté. Aucun effet. Évite les achats orphelins pour les refus prévisibles.
3. **T1 (`entitlements`, sous `HolderLock`)** : rejouer si `(buyer_id, clé)` existe ; garde `purchase_already_open` ; vérifier achetabilité et prix ; insérer `Purchase(OPEN, price_paid)` et `Entitlement(PENDING)` ; `AuditLog('PURCHASE_CREATED')`. Commit.
4. **T2 (`payments`)** : `create_payment(idempotency_key='purchase:<purchase_id>', purpose_type='plan', purpose_id=<purchase_id>, item_amount=price_paid, …)` : insère `Payment(INITIATED)` et commit ; **appel fournisseur sans transaction ouverte** ; puis CAS `INITIATED → PENDING` (enregistre `provider_reference`), `payment_pending`. Délai ou erreur fournisseur : le paiement reste `INITIATED`/`PENDING` ou passe `RECONCILIATION_REQUIRED`, jamais `FAILED` ni `SUCCESSFUL` supposé.
5. **T3 (`entitlements`)** : CAS `Purchase.payment_id` (NULL → UUID). Un plantage entre 4 et 5 laisse un achat sans `payment_id` : le rejeu de la même clé refait 4 (idempotent) puis 5 ; `expire_entitlements` clôt les achats ouverts sans paiement après `orphan_purchase_minutes` (droit `REVOKED`).
6. Réponse : 201, paiement `PENDING`, droit `PENDING`. Le webhook signé fait le reste (sections 10 et 12) ; le client **lit** l'état (`GET purchases/<id>/`), il ne le déclare jamais.
7. Activation (`entitlements.activate_purchase_on_payment`) : sous `HolderLock`, CAS `OPEN → COMPLETED`, droit `PENDING → ACTIVE`, `starts_at = max(now, expires_at du droit effectif du même produit)` (renouvellement sans trou ni chevauchement), `expires_at = starts_at + period_days`, `grace_until = expires_at + grace_days`, historique, audit, événement `entitlement_changed`. **Upgrade** : produit différent, plein tarif, démarre immédiatement ; l'ancien droit court jusqu'à son terme (limite effective = max) ; pas de prorata (Q-CLI12).
8. Échec (`payment_closed`) : achat `CLOSED`, droit `PENDING → REVOKED` (`payment_closed`). L'utilisateur recommence : nouvel achat (D15).

**Webhook** (`POST /api/v1/payments/webhooks/<provider>/`) : lire le corps brut (≤ 64 Ko) → `adapter.verify_signature` (HMAC, fenêtre `webhook_tolerance_seconds`, comparaison à temps constant) ; échec : 401, `AuditLog('WEBHOOK_REJECTED', motif)`, aucun état modifié → `adapter.parse_event` → insérer `ProviderEvent` (unicité : doublon = 200 `duplicate`) → retrouver le `Payment` par `merchant_reference` (notre `public_reference`) puis `provider_reference` (réponse arrivée **avant** la fin de la création : il n'a pas encore de `provider_reference`, d'où la référence marchand) → `lock_row(Payment)` → vérifier montant, devise, référence → CAS selon le tableau de transitions → `LedgerEntry` + `AuditLog` + `publish_event` dans la même transaction. Référence inconnue : `ProviderEvent(UNKNOWN_REFERENCE)` + cas ; 200 (pas de nouvelle tentative infinie). Montant discordant : `RECONCILIATION_REQUIRED` + cas, aucun événement de succès. Réponse en 200 pour tout événement authentique traité, y compris signalé.

**Interrogation et expiration** (`expire_payments`, cron 5 min) : pour chaque paiement `INITIATED/PENDING` dont la fenêtre est échue, interroger `adapter.fetch_status` ; succès confirmé = même chemin que le webhook ; échec/inconnu = `EXPIRED` ; fournisseur injoignable = `RECONCILIATION_REQUIRED`. Aucun `EXPIRED` sans interrogation réussie.

**Frais** : `provider_fee` vient de `adapter.quote_fee()` seulement si `fee_passthrough` ; sinon 0. Jamais de pourcentage plateforme (règle 6).

## 12. Faux fournisseur

`payments/providers/fake.py`, activable selon D13. **Même route, même vérification de signature** que le réel : HMAC-SHA256 de `"<t>.<corps>"` avec `PAYMENTS_FAKE_WEBHOOK_SECRET`, en-tête `X-Connecte-Signature: t=<epoch>,v1=<hex>`. La commande `fake_provider_deliver [--payment <ref>] [--all]` (refuse de s'exécuter si le faux fournisseur n'est pas autorisé) calcule la signature et appelle **la vue du webhook** : aucun raccourci de service, aucune route « marquer payé ». Scénario déduit des 4 derniers chiffres du numéro de test :

| Fin du numéro | Scénario |
|---|---|
| 0001 | succès |
| 0002 | échec |
| 0003 | expiration (aucun webhook, relevé « échec ») |
| 0004 | succès différé (livré par `fake_provider_deliver`) |
| 0005 | succès livré **deux fois** |
| 0006 | webhook jamais reçu (relevé « succès », rattrapé par le rapprochement) |
| 0007 | montant différent (webhook avec un autre montant) |
| 0008 | délai dépassé à la création (l'adaptateur lève `ProviderTimeout`) |
| 0009 | webhook livré **avant** la réponse de création |
| 0010 | remboursement réussi ; 0011 : remboursement en échec |

`fetch_statement(date)` lit `FakeProviderEntry` et permet d'injecter des écarts. Le faux fournisseur ne déclare pas `supports_merchant_payout` ; il porte un champ simulé « compte marchand du bénéficiaire » sans l'implémenter.

## 13. Migrations, commandes planifiées, retour arrière

**`payments`** : `0002_replace_transaction` : (a) `RunPython` de garde (échoue si `Transaction` contient des lignes, message explicite) ; (b) `DeleteModel(Transaction)` ; (c) création des nouveaux modèles ; (d) migration de données `0003_seed_purpose_switches` (cinq lignes `PurposeSwitch`, une ligne `PaymentsSettings`). Retour arrière : `migrate payments 0001` recrée la table vide et supprime les nouvelles. **`entitlements`** : `0001_initial` (modèles) ; `0002_seed_catalog` (capacités, produit `FREE` version 1 publiée avec ses capacités « illimité, provisoire » pour offres et membres, `CAP-PROMO-CREDIT` à 0, `CAP-ANALYTICS` niveau de base ; 4 produits plans `is_active=False`, version 1 `DRAFT`, **sans prix ni capacité** ; `EntitlementsSettings`) ; retour arrière : suppression des lignes semées (idempotent). `makemigrations --check` vert, base vierge OK, `migrate entitlements zero` OK.

Commandes (ajoutées à `backend/cron/crontab` et à son test) : `expire_payments` (*/5 min), `poll_refunds` (*/10 min : interroge les remboursements `SUBMITTED`/`PROCESSING`), `reconcile_payments` (quotidienne, heure de `PaymentsSettings`, relançable sans doublon), `expire_entitlements` (horaire : droits échus, achats orphelins), `remind_entitlement_renewals` (quotidienne), `reconcile_quota_usage` (quotidienne). **Aucune commande de purge** (Q-CLI15 : durées non fixées).

Réglages d'environnement (jamais en base) : `PAYMENTS_PROVIDER`, `PAYMENTS_ALLOW_FAKE_PROVIDER`, `PAYMENTS_FAKE_WEBHOOK_SECRET`, `DJANGO_ENV`, secrets du fournisseur réel (ajoutés à `.env.example` sans valeur). Limitations de débit à ajouter : `purchase_create` 10/h par utilisateur, `payment_read` 600/h, `plans_list` 600/h par IP, `entitlements_read` 600/h, `webhook` 600/min par IP.

## 14. Découpage en tâches, ordre et parallélisation

| ID | Agent | Contenu | Dépend de |
|---|---|---|---|
| **P0** | chef de projet | Valider les décisions de la section 15 ; lignes de backlog L1-11-F, L1-12-F, L1-11-W | — |
| **E0** | dev-backend | `billing.purchase`, `billing.view` dans `identity/capabilities.py` + test matrice case par case + test d'introspection étendu (aucun `plan`, `price`, `entitlement`) | — |
| **C0** | dev-backend | `common/locking.py` (+ tests de concurrence), `CodedAPIException(extra=)`, `Idempotency-Key` dans `CORS_ALLOW_HEADERS` et OpenAPI, `DJANGO_ENV` dans `settings.py` | — |
| **P1** | dev-paiements | Retrait de `Transaction` (D8), `PaymentsSettings`, `PurposeSwitch`, modèles `Payment`, `LedgerEntry`, interface et registre de fournisseurs, faux fournisseur (+ `FakeProviderEntry`), `precheck_payment`, `create_payment` idempotent, `cancel_payment`, lecture `GET payments/…`, événements `payment_pending`, contrôle `payments.E001`, tests (idempotence parallèle, conflit, interrupteurs, montant client ignoré, scans « séquestre/commission/solde ») | C0 |
| **E1** | dev-backend | App `entitlements` : catalogue versionné, prix, settings, `HolderLock`, migrations et semis, services de catalogue (brouillon, publication, retrait, audits `PRODUCT_*`, `PRICE_CHANGED`, `QUOTA_CHANGED`), admin Django (versions publiées en lecture seule), `GET plans/`, tests | C0 |
| **P2** | dev-paiements | `ProviderEvent`, webhook signé, application des transitions (CAS + verrou), événements `payment_succeeded`, `payment_closed`, `payment_flagged`, `expire_payments`, `fake_provider_deliver`, `has_open_payments`, tests des 10 scénarios (webhook en double, avant la réponse, montant différent, succès après `Expired`, `Failed` après `Successful`, route inconnue, tous les verbes sur toutes les routes) | P1 |
| **E2** | dev-backend | Droits (cycle de vie, historique), limites effectives, `check_access`, `consume`, `release`, `register_usage_source`, `reconcile_quota_usage`, `expire_entitlements` (sans achats), `GET summary/`, `GET rights/`, tests de concurrence et d'idempotence, test de downgrade sans suppression | E1, E0 |
| **P3** | dev-paiements | `Refund` : création, plafond sous verrou, quatre yeux, approbation, soumission idempotente, `poll_refunds`, confirmation, `refund_changed`, services staff derrière `staff_guard`, tests | P2 |
| **E3** | dev-backend | `Purchase`, `POST/GET purchases/…`, abonnés `activate_purchase_on_payment`, `close_purchase_on_payment_end`, `reevaluate_on_refund`, renouvellement, rappels, tests d'étanchéité règles 2 et 3 (L1-11g), tests du contrat d'idempotence, bout en bout avec le faux fournisseur | P1, P2, E2 (P3 pour la partie remboursement) |
| **P4** | dev-paiements | Rapprochement quotidien, cas, export CSV (services), journal : API de totaux d'exploitation | P2, P3 |
| **N1** | dev-backend (domaine `notifications`) | Abonnés `notify_payment_*`, `notify_refund_changed`, `notify_entitlement_*` (dédupliqués par `transition_id`, sans montant ni numéro dans le texte) | P2 (types), E3 |
| **W1** | dev-backend | Branchement : `marketplace` (`CAP-PUB-LISTING` : publication, réactivation, restauration depuis la corbeille ; `release` à la suppression, l'expiration, le masquage) et `identity` (`CAP-TEAM-MEMBER` : ajout, acceptation d'invitation, réactivation ; `release` à la révocation et à la sortie) ; usage sources | E2 |
| **D1** | designer-ux | Specs UF-27 (choix de plan, achat, droits et usage), suivi de paiement (« en cours de confirmation »), reçu technique | contrat figé |
| **F1** | dev-frontend | Plans, achat, suivi de paiement par lecture périodique, droits et usage, états `FREE/INCLUDED/LIMIT_REACHED`, gestion des codes d'erreur | D1, E3, P2 (contre le faux fournisseur) |
| **R** | relecteur-code, auditeur-securite, qa-testeur | Relecture après chaque tâche ; **audit sécurité obligatoire** après P2 (signature, rejeu, journaux), P3 (remboursements, quatre yeux) et E3 (étanchéité) ; QA bout en bout et registre MySQL (verrous) en fin | — |

Ordre et parallélisation : **E0 ∥ C0** puis **P1 ∥ E1** ; puis **P2 ∥ E2** ; puis **P3 ∥ E3** (E3 démarre sur P1 + P2 ; sa partie remboursement attend P3) ; **P4 ∥ N1 ∥ W1** ; **D1** peut démarrer dès le contrat figé, **F1** en parallèle de E3 contre des réponses simulées puis recette contre le faux fournisseur. Deux développeurs écrivent dans `payments` (P1→P4 séquentiels) et dans `entitlements` (E1→E3 séquentiels) : jamais deux tâches sur le même module en même temps.

## 15. Décisions qui exigent l'accord de l'utilisateur

1. **Suppression du modèle `payments.Transaction`** par migration gardée (D8), plutôt que réinitialisation ADR 0002 (Q-CP1). Irréversible côté données seulement si la table n'est pas vide ; la garde l'empêche.
2. **Hypothèses C1, C2, C3, C4** (crédit en nombre, journal sans solde, renouvellement explicite, V1 = Free + 4 plans). Le modèle ne contient ni type « montant », ni solde, ni mandat : revenir sur l'une des trois premières demandera un nouvel ADR. À faire confirmer par le client (Q-CLI23, Q-CLI17, Q-CLI9).
3. **Matrice `billing.*`** (Q-CP2) : OWNER achète, OWNER et ADMIN voient. Amende l'ADR 0006.
4. **Actions financières du personnel refusées** jusqu'à L1-15 (Q-CP3).
5. **Free semé « illimité, provisoire »** pour offres et membres afin de ne rien changer à l'existant ; sinon il faut des chiffres du client. Aucun plan payant n'est vendable avant les réponses Q-CLI9, 10, 13, 14, 16, 21.
6. **Plafond de remboursement = montant total débité, frais compris** ; **nouvel essai = nouvel achat** ; **upgrade = plein tarif, sans prorata** ; **rejets de webhook non stockés** ; **pas de demande de remboursement par l'utilisateur en V1**.
7. **Front** : L1-11-F et L1-12-F (UF-27, suivi de paiement) créés au backlog (Q-CP4).

## 16. Conséquences

Positif : règles 2, 3, 6, 7, 8, 9 traduites en contraintes de modèle et en tests (pas de type montant, pas de solde, pas de taux, pas de route de succès, transitions fermées) ; `payments` réutilisable pour promotions, billets et abonnements sans connaître leur sens ; catalogue, prix et quotas entièrement en base ; chemin direct vers des services séparés (une dépendance, des événements). Négatif : cohérence à terme entre paiement et droit (quelques secondes, diffusion immédiate sur commit, cron en filet) ; dérive possible des compteurs de quota entre `consume` et `release`, bornée par `reconcile_quota_usage` ; verrou par mise à jour à vérifier sous MySQL (registre de recette). Dettes signalées : 8 photos en constante dans `marketplace` ; durées de conservation absentes (aucune purge) ; seconde authentification absente (crochet) ; `account_blockers` à relier à `has_open_payments` ; le front de L1-11/L1-12 n'est assigné qu'avec ce plan.

## 17. Version livrée pour la démonstration (DEMO-C, 07/12/2026) : écarts avec les sections 2 à 16

Les règles verrouillées sont tenues ; la forme est simplifiée. Statut de l'ADR inchangé (« proposé »). À reprendre avant la production.

| # | Écart | Raison / reprise |
|---|---|---|
| E1 | **Une seule app `payments`** (D1 prévoyait `payments` + `entitlements`) : modules `models_plans`, `models_promotions`, `plans_services`, `promotions_services`, dépendance à sens unique vers `services` (testée). Tables `payments_*`. | `settings.py` (INSTALLED_APPS) appartenait à une autre session. Séparer avant la production demandera une migration. |
| E2 | Quotas **affichés, non appliqués** : ni `consume`, `release`, `QuotaCounter`, `DENY_ENTITLEMENT`, ni tâche W1. | Appliquer des quotas fictifs bloquerait la démonstration. |
| E3 | Gratuit semé avec des **limites de démonstration** (10 offres, 3 membres) au lieu de « illimité, provisoire » (D7, §15.5) ; plans Pro et Premium actifs avec des prix fictifs marqués `is_demo`, non vendables en production. | Demande du chef de projet (démo). |
| E4 | `billing.*` non ajoutées à `identity/capabilities.py` (D11) : même matrice appliquée par repli dans `plans_services.ensure_billing`, qui bascule seul sur la matrice officielle dès qu'elle existe. | `identity` était en cours de modification. |
| E5 | Remboursement : statuts `UNDER_REVIEW` et `PROCESSING` retirés ; quatre yeux par booléen (`refund_four_eyes`) sans seuils par devise ; frais fournisseur toujours 0. | Simplification. |
| E6 | Routes du personnel **livrées** (§6 du contrat les renvoyait à L1-15), derrière le droit Django et `staff_guard` ; contournement `PAYMENTS_DEMO_STAFF_BYPASS` (faux fournisseur hors production seulement). | Démonstration. À retirer avec L1-15. |
| E7 | Pas de période de grâce, de rappel de renouvellement, de réglages `EntitlementsSettings`, de notifications de paiement ; remboursement total = droit suspendu, partiel = conservé (en dur). | Hors démonstration. |
| E8 | Un paiement confirmé rouvre un achat ou une promotion clos **quel que soit le motif** (§10.5 se limitait à `payment_closed`) ; un paiement après délai fournisseur n'est pas annulable ; billets, abonnements et dons refusés tant que le fournisseur ne reverse pas directement. | Aucun paiement valide sans effet ; pas de double débit ; règle 9. |
| E9 | Limite d'achat 30/h par utilisateur (§13 : 10/h). | Rejeux et scénarios de démonstration. |
