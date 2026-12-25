# ADR 0012 — Application des quotas des plans (ECA-03)

- **Statut :** proposé
- **Date :** 23/12/2026
- **Décideurs :** architecte-technique (proposition) ; validation utilisateur pour D5 et D6
- **Complète :** ADR 0009 §7-8 (amende le mécanisme `consume` / `release` / `QuotaCounter`, jamais livré, voir §17 E2)

## Contexte

Les limites des plans (`CAP-PUB-LISTING`, `CAP-TEAM-MEMBER`, `CAP-PROMO-CREDIT`) sont lues et affichées (`payments/plans_services.get_effective_limits`) mais aucun service ne les applique : le plan ne change rien. Contraintes :

- `payments` importe déjà `marketplace.services` et `identity.services` (il lit l'occupation). `marketplace` et `identity` ne peuvent donc pas importer `payments` sans cycle, et ne doivent pas le faire (règle de frontières) ;
- règle 2 : un plan n'ouvre jamais une permission, et un refus de quota n'est jamais déguisé en refus de permission ;
- règle 11 : aucune limite en dur ; règle 12 : refus journalisé ;
- SQLite seul, pas de contrainte d'unicité conditionnelle, verrous via `lock_row` (ADR 0009 D9), pas de Celery.

## Options étudiées

1. **Compteur persistant (`QuotaCounter`, `QuotaConsumption`) avec `consume` / `release`** (ADR 0009 §7). Idempotent par référence, mais l'état dérive dès qu'un module oublie `release` (expiration cron, purge de corbeille, sanction, suppression en cascade) ; exige une commande de réconciliation et une table de plus.
2. **Comptage à la source sous verrou** : le module propriétaire de l'objet compte lui-même ce qui existe (`count_active_offers`, membres actifs) dans la transaction qui écrit, sous un verrou de son domaine, et interroge seulement la *limite* via une passerelle neutre. Aucune dérive possible : la vérité est la table métier.
3. **Appel direct `payments.services` depuis `marketplace` / `identity`** (import local). Fonctionne, mais crée un cycle logique et une dépendance du cœur vers la facturation.

## Décision

**Option 2**, avec les décisions suivantes.

- **D1 — Passerelle `platform_core/quotas.py`** (domaine neutre, déjà importé par tous pour `publish_event`) : `register_limit_resolver(fn)`, `ensure_room(holder_type, holder_id, capability, *, used, adding=1)` et l'exception `EntitlementDenied` (`CodedAPIException`, 403, code `DENY_ENTITLEMENT`). `payments` enregistre le résolveur dans `AppConfig.ready()` ; sans résolveur ou sans ligne de limite pour la capacité, `ensure_room` laisse passer (échec ouvert : une configuration vide ne bloque jamais la plateforme ; un contrôle Django signale l'absence des lignes Free).
- **D2 — Modes** : `STOCK` (offres actives, membres) = comptage à la source, aucune table de compteur, donc ni `release` ni `reconcile_quota_usage`. `FLOW` (crédits de promotion) = grand livre d'usage dans `payments` (`PromotionCreditUse`), car le crédit se consomme et expire avec le droit.
- **D3 — Verrous** : offres = nouveau `marketplace.SellerQuotaLock(seller_context_type, seller_context_id, lock_seq)` ; équipe = verrou de l'organisation déjà posé par `_lock_organization` ; crédits = `HolderLock` de `payments`. Le contrôle et l'écriture sont dans la même transaction, `lock_row` en première instruction.
- **D4 — Baisse de plan et expiration** : rien n'est supprimé, masqué ni archivé. Seuls les *accroissements* du compteur sont refusés (création, reprise, réactivation, restauration, nouvelle appartenance). `used > limit` est affiché (`over_limit`). Les décroissements (pause, vente, expiration, suppression, départ) ne sont jamais bloqués.
- **D5 — Exemptions** : la levée d'un masquage de modération et toute action du personnel de la plateforme ne sont pas soumises au quota (le vendeur n'y est pour rien). Validé le 25/12/2026 par le chef de projet, sur délégation de l'utilisateur.
- **D6 — Interrupteur** : `EntitlementsSettings.enforce_quotas` (singleton, back-office, règle 11), vrai par défaut. Les limites `is_provisional` (démonstration) restent appliquées tant que l'interrupteur est actif ; la mise en production exige la validation du client (Q-CLI10) et un contrôle Django d'avertissement en `DJANGO_ENV=production` si une limite appliquée est encore provisoire.
- **D7 — Contrat d'erreur unique** : 403, `code = "DENY_ENTITLEMENT"`, bloc `entitlement` avec `capability`, `reason` (`limit_reached`), `limit`, `used`, `upgrade_available`. C'est une donnée : le front fabrique le texte. Un tiers qui n'a pas le droit de voir le plan (invité qui accepte une invitation) reçoit un refus neutre sans chiffres.

## Conséquences

- Nouveaux fichiers : `platform_core/quotas.py` ; migrations `marketplace` (verrou), `payments` (crédits, réglages) ; aucun changement de frontière de dépendance. `payments` -> `marketplace`/`identity` reste à sens unique ; test de frontières à étendre : « `marketplace` et `identity` n'importent pas `payments` ».
- ADR 0009 §7 : `consume`, `release`, `QuotaCounter`, `register_usage_source` et `reconcile_quota_usage` sont **abandonnés** pour le mode `STOCK` ; la signature `get_effective_limits` et le corps d'erreur `DENY_ENTITLEMENT` sont conservés.
- Risque accepté : un compteur calculé par `COUNT` à chaque création coûte une requête indexée ; négligeable aux volumes V1.
- La limite s'applique **par contexte vendeur** (personnel, prestataire, organisation), pas par compte : un plan acheté par une organisation ne profite pas au contexte personnel de son propriétaire.
