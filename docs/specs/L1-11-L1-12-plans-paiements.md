# L1-11 / L1-12 — Plans et droits commerciaux ; module `payments` générique (analyse fonctionnelle)

- **Date :** 12/11/2026
- **Auteur :** analyste-fonctionnel
- **Statut :** proposition, à valider par le chef de projet (CP), puis à planifier par `architecte-technique` (ADR « entitlements » et ADR « payments »)
- **Réf. :** CDC v1.2 §3.5, §3.6 (export CSV), §3.14, §3.17 (finance, promotions et plans, interrupteurs), §5.4 ; règles verrouillées 2, 3, 5, 6, 7, 8, 9, 10, 11, 12 ; dossier client ENT-001, ENT-002, ENT-003, PRM-001, COM-001, COM-002, COM-006, ADM-003, SUB-001, UF-27, UF-28 (doc 01, 02) ; doc 05 (§2, §3, §11 à §15, §18, §19, §22) ; doc 08 (§3 à §5, §16, §17, §21, §22, §24 à §28, §29 : COM-AC-01 à 20) ; doc 12 (LEG-PAY-01 à 10, LEG-TAX-06) ; doc 13 §10.
- **Sources lues :** `docs/adr/0006` (billing.* renvoyé à L1-11 ; quotas avant l'appel, `DENY_ENTITLEMENT`), `docs/adr/0008`, `docs/specs/L1-01-organisations.md` (format), `docs/suivi/BACKLOG.md`, code `backend/apps/payments/models.py` (gelé).
- **Hors périmètre de ce document :** code, architecture, choix de l'agrégateur réel, promotions elles-mêmes (L1-13), écrans (spécifiés par `designer-ux`).

---

## 0. Résumé

L1-11 construit le **moteur de droits commerciaux** : un catalogue de produits (plans, passes) et de capacités, des prix et quotas **en base**, des droits (entitlements) accordés à un titulaire (personne, prestataire, organisation), et une **vérification d'accès** qui refuse avec `DENY_ENTITLEMENT`, jamais en changeant un rôle ou une vérification.

L1-12 construit le **socle financier** : interface fournisseur, faux fournisseur, intention de paiement idempotente, webhook signé, remboursement distinct, journal append-only, rapprochement quotidien. Il est **générique** : il ne connaît ni plan, ni promotion, ni billet. Les modules consommateurs (L1-11, L1-13, L2-02, L2-05, L2-06) lui parlent par `services.py` et par événements de domaine.

Points saillants :

1. **Prix et quotas du client sont « TBD »** (doc 05 §19). Aucune valeur ne doit être inventée : le catalogue est livré **sans prix** ; un produit sans prix n'est pas achetable.
2. **L'ancien module `payments` viole la règle 9** (statut `HELD` « Fonds bloqués (Séquestre) »). Il doit être retiré, pas étendu (L1-12a).
3. **Trois tensions avec les règles verrouillées**, à ne pas trancher seuls (§4) : crédits de promotion vs « aucun solde stocké » (C1) ; journal financier vs règle 9 (C2) ; renouvellement d'un plan « abonnement » sans prélèvement automatique (C3).
4. **Le reversement des fonds** (billets, abonnements aux services, dons) reste une décision juridique ouverte (LEG-PAY-01, 02, 08). L1-12 doit être **neutre** : il enregistre un bénéficiaire sans choisir le modèle. L1-11 et L1-13 n'en dépendent pas (la plateforme y encaisse pour elle-même).
5. **Le front d'achat de plan (UF-27) n'est assigné à personne** dans le backlog (L1-11 = architecte + backend seulement). Lignes proposées en §7.1.

**Stories :** L1-11a à L1-11j (10), L1-12a à L1-12m (13).

---

## 1. Analyse de conformité

| Règle / source | Verdict | Remarque |
|---|---|---|
| Règle 2 (plan ≠ permission) | À protéger | Test d'introspection déjà prévu (ADR 0006) à étendre ; ordre d'évaluation doc 05 §13 : permission, éligibilité, puis entitlement. L1-11g. |
| Règle 3 (vérification non achetable) | À protéger | Aucun produit ne porte de capacité « vérification » ; achat d'un plan ne touche ni `verified`, ni badge, ni KYC. L1-11g. |
| Règle 4 | Non concernée | Aucun plan n'entre dans `score_organique` (CDC §3.5). |
| Règle 5 (« Sponsorisé ») | Hors L1-11/12 | L1-13. L1-11 fournit seulement les crédits (voir C1). |
| Règle 6 (aucune commission en %) | À protéger | Frais fournisseur affichés tels quels (valeur absolue ou reflet du fournisseur), jamais un taux plateforme. L1-12j. |
| Règle 7 (confirmation signée) | Cœur de L1-12 | L1-12e. Le faux fournisseur **signe** ses webhooks : il ne contourne pas la vérification. |
| Règle 8 (états indépendants) | Cœur de L1-12 | Paiement, remboursement, entitlement : trois machines d'état distinctes. Un remboursement ne modifie pas le statut du paiement d'origine (COM-AC-08). |
| Règle 9 (aucun portefeuille) | **Tension** | C1, C2 ; et retrait de l'ancien `HELD`. |
| Règle 10 (données par finalité) | À appliquer | Numéro Mobile Money masqué ; aucun numéro dans l'audit ni dans les journaux (L1-12l). |
| Règle 11 (configurable) | Cœur de L1-11 | Prix, durées, quotas, crédits, grâce, marchés, textes : en base (doc 05 §18). |
| Règle 12 (AuditLog) | À appliquer | Liste des actions en §4.1 et §5.1. |
| Périmètre V1 | Conforme avec réserve | Doc 08 décrit aussi commandes Marketplace, cash, restauration, livraison : **hors V1** (CLAUDE.md §3.2). L1-12 n'en implémente rien. Dons (L2-06) : bloqués juridiquement. |
| CDC §3.5 / doc 05 | **Écart** | Le CDC cite 4 plans payants ; doc 05 ajoute Free et Enterprise et des passes (ENT-003). C4. |
| ADR 0001 / CLAUDE.md §5 | Contraintes | SQLite ; pas d'unicité conditionnelle (garantie en service) ; pas de Celery (expirations, rapprochement par commande cron) ; pas de transaction sur deux domaines (L1-12 ↔ L1-11 par événement, pas par transaction). |

---

## 2. Glossaire fonctionnel (à reprendre dans les ADR)

| Terme | Sens |
|---|---|
| Produit commercial | Ce qui se vend : plan, pass, crédit de promotion (doc 05 §4). Versionné. |
| Capacité (capability) | Droit technique mesurable, ex. `CAP-TEAM-MEMBER` (doc 05 §12). |
| Entitlement | Capacité accordée à un titulaire pour une fenêtre, avec limite et consommation (doc 05 §11). |
| Titulaire (holder) | Personne (contexte personnel), prestataire, ou organisation. Le droit ne passe pas d'un contexte à l'autre. |
| Intention de paiement | Enregistrement `Payment` créé localement avant tout appel fournisseur. |
| Objet payé (`purpose`) | Référence opaque (type + UUID) vers ce qui est payé. `payments` n'en connaît pas le sens. |

---

# PARTIE A — L1-11 : plans et droits commerciaux

### 4.1. Actions journalisées (`AuditLog`) pour L1-11

`PRODUCT_CREATED/UPDATED/ACTIVATED/DEACTIVATED`, `PRICE_CHANGED`, `QUOTA_CHANGED`, `ENTITLEMENT_GRANTED/EXPIRED/SUSPENDED/REVOKED/RESTORED`, `ENTITLEMENT_MANUAL_GRANT`. Aucune donnée personnelle de tiers dans l'audit.

---

### L1-11a — Catalogue de produits et de capacités, versionné
En tant que **personnel (administrateur)**,
je veux définir des produits commerciaux et les capacités qu'ils accordent, sans modifier le code,
afin de faire évoluer le catalogue sans migration de rôles.
Réf. : CDC §3.5 ; ENT-001, ENT-002 ; doc 05 §4, §11, §12, §18, §22 ; lot 1

Critères d'acceptation (testables) :
- [ ] Étant donné une base vierge, quand les données de référence sont chargées, alors le catalogue contient les capacités de départ citées en règle métier 1 et le produit « Free » (socle gratuit), et **aucun prix**.
- [ ] Quand le personnel crée ou modifie un produit (code, nom, famille, titulaire éligible, période, capacités avec type et valeur de limite, marché), alors l'écriture est refusée sans la capacité de staff dédiée (test paramétré par rôle) et une ligne `AuditLog` est écrite avec l'avant et l'après.
- [ ] Quand un produit est modifié, alors une **nouvelle version** est créée ; les entitlements déjà accordés restent liés à l'ancienne version et ne changent pas.
- [ ] Quand un produit est désactivé, alors il n'est plus proposé à l'achat, et les entitlements existants restent actifs jusqu'à leur échéance.
- [ ] Quand un code de capacité inconnu est demandé par le code applicatif, alors une erreur de programmation est levée (pas un refus silencieux).
- [ ] La recherche dans le code des seuils « 3 », « 10 », « 5 » de quotas ne trouve aucune valeur de quota codée en dur hors données de référence initiales (revue + test de lecture depuis la base).
Règles métier :
1. Capacités V1 actives (CDC §3.5, §3.6) : `CAP-PUB-LISTING` (offres actives), `CAP-PROMO-CREDIT`, `CAP-ANALYTICS` (niveau, dont export CSV), `CAP-TEAM-MEMBER`. Les autres codes du doc 05 §12 sont déclarés mais **inactifs** tant que leur module n'existe pas (événements, emplois…, lot 2).
2. Une capacité du catalogue n'est **jamais** une permission de rôle (doc 05 §18 : « Permission organisationnelle : non via catalogue commercial »).
3. `limit_type` : booléen, nombre, montant, stockage, durée, niveau (doc 05 §11).
Hors périmètre : écran d'administration (L1-15) ; produits des domaines hors V1 (formation, restauration).
Questions ouvertes : Q-CLI9 (plans exacts), Q-CLI10 (quotas).

---

### L1-11b — Prix, périodes et marchés configurables
En tant que **personnel**,
je veux fixer prix, devise, période et disponibilité de chaque produit,
afin de commercialiser seulement ce que le client a approuvé.
Réf. : règle 11 ; doc 05 §3, §18, §19 ; ENT-002 (« Prix TBD ») ; lot 1

Critères d'acceptation :
- [ ] Étant donné un produit sans prix actif, quand un utilisateur tente de l'acheter, alors l'API refuse avec un code explicite `PRODUCT_NOT_PURCHASABLE` et aucune intention de paiement n'est créée.
- [ ] Quand le personnel enregistre un prix (montant décimal, devise USD ou CDF, période), alors le montant est stocké en décimal exact (jamais en flottant) et le changement est audité.
- [ ] Quand un prix change, alors les achats **déjà payés** conservent le prix payé (instantané dans l'enregistrement d'achat) ; les achats en cours (intention créée) conservent le montant de l'intention.
- [ ] Le montant envoyé au fournisseur est toujours celui calculé par le serveur ; un montant fourni par le client est ignoré ou refusé (test : requête avec montant falsifié).
- [ ] Un produit peut avoir un prix par devise ; l'absence de prix dans une devise rend le produit non achetable dans cette devise.
Règles métier : aucun taux de change codé ; aucune taxe calculée tant que Q-CLI14 n'est pas tranchée.
Hors périmètre : prorata (voir L1-11f).
Questions ouvertes : Q-CLI9, Q-CLI13 (devise), Q-CLI14 (taxes).

---

### L1-11c — Entitlements : accord, statuts, expiration
En tant que **système**,
je veux accorder un droit à un titulaire pour une fenêtre donnée, et le retirer à l'échéance,
afin qu'une capacité commerciale expirée disparaisse sans supprimer les données.
Réf. : ENT-001 (« Un entitlement expiré retire la capacité commerciale sans supprimer les données ») ; doc 05 §11, §14 ; lot 1

Critères d'acceptation :
- [ ] Étant donné un entitlement créé à l'initiation d'un achat, alors son statut est `Pending` et **aucune capacité n'est active** (test : vérification d'accès refusée).
- [ ] Quand l'événement « paiement confirmé » (L1-12e) est reçu pour cet achat, alors l'entitlement passe à `Active`, avec `starts_at` et `expires_at` calculés depuis la période du produit.
- [ ] Quand le même événement est reçu deux fois, alors un seul entitlement est actif et `used_value` n'est pas modifié (idempotence).
- [ ] Quand une commande cron d'expiration s'exécute après `expires_at`, alors le statut passe à `Expired`, la capacité n'est plus accordée, et les offres, équipes et profils créés restent en base et visibles du titulaire.
- [ ] Un entitlement `Pending` dont le paiement échoue, expire ou est annulé passe à `Revoked` avec motif ; aucune capacité n'a jamais été active.
- [ ] Le statut d'un entitlement est indépendant de celui du paiement et du remboursement : changer l'un ne réécrit pas l'autre (règle 8 ; test de non-écrasement).
- [ ] Un titulaire ne peut avoir que les entitlements de **son** contexte : un droit acheté pour l'organisation A n'est pas utilisable dans le contexte personnel ni dans l'organisation B (test).
- [ ] Chaque transition est auditée.
Règles métier : statuts `Pending, Active, Suspended, Expired, Revoked` (doc 05 §11). Aucune capacité sensible n'est activée « sur simple retour écran » (doc 05 §14).
Hors périmètre : renouvellement (L1-11f) ; remboursement (L1-11i).
Questions ouvertes : Q-CLI15 (durée de conservation de l'historique).

---

### L1-11d — Vérification d'accès et consommation de quota
En tant que **module consommateur** (offres, équipe, statistiques),
je veux demander « ce titulaire peut-il agir ? » et consommer un quota de façon atomique,
afin d'appliquer les limites payantes sans jamais confondre quota et permission.
Réf. : doc 05 §13, §22 (« consommations atomiques et auditables ») ; ADR 0006 §17 ; ENT-001 ; lot 1

Critères d'acceptation :
- [ ] Étant donné un titulaire sans entitlement actif pour une capacité, quand le module demande l'accès, alors la limite du produit **Free** s'applique (jamais « zéro » par défaut sauf si configuré).
- [ ] Étant donné un utilisateur qui n'a pas la **permission** (rôle) mais dont l'organisation a un plan actif, alors la réponse est `DENY_PERMISSION` (et non une autorisation) ; l'ordre d'évaluation est permission, éligibilité, entitlement (test d'ordre : un refus de permission ne révèle pas l'état du plan).
- [ ] Quand le quota est atteint, alors la réponse est `DENY_ENTITLEMENT` avec un motif exploitable : capacité, limite, usage, et si un upgrade ou un pass existe (données, pas du texte codé).
- [ ] Étant donné deux requêtes simultanées consommant la dernière unité, alors une seule réussit (test de concurrence sur SQLite avec verrou ; l'autre reçoit `DENY_ENTITLEMENT`).
- [ ] Étant donné une consommation identifiée par une référence (ex. UUID d'offre), quand elle est rejouée, alors `used_value` n'augmente pas (idempotence par référence).
- [ ] Quand l'objet consommateur est supprimé ou archivé, alors l'usage est libéré par un appel explicite du module propriétaire (pas de calcul implicite sur les tables d'un autre module).
- [ ] Les signatures des fonctions de rôle (`identity`) ne reçoivent toujours aucun paramètre `plan`, `price`, `entitlement` ni `subscription` (test d'introspection existant, étendu).
- [ ] Un compte suspendu ou sanctionné est refusé même avec entitlement payé (doc 05 §14 « Suspension sécurité »).
Règles métier : le module `entitlements` expose une seule API de lecture/consommation ; les modules consommateurs **ne lisent pas ses tables** (CLAUDE.md §5). Le plafond de 10 organisations par compte et le plafond de membres actuels (L0-09/L1-01) sont des **règles anti-abus**, pas des quotas commerciaux : l'architecte dit lesquels migrent vers `CAP-TEAM-MEMBER`.
Hors périmètre : branchement de chaque module (une tâche par consommateur : offres, équipe, statistiques).
Questions ouvertes : Q-CLI10.

---

### L1-11e — Le gratuit reste utile ; downgrade sans suppression
En tant que **titulaire d'un compte gratuit**,
je veux conserver la découverte, la publication de base et l'accès essentiel,
afin que le gratuit ne soit pas dégradé pour forcer le paiement.
Réf. : doc 05 §3 (invariant 1), §5, §14 (downgrade, expiration), §22 ; lot 1

Critères d'acceptation :
- [ ] Étant donné un titulaire sans plan, quand il publie dans la limite Free, alors l'action réussit.
- [ ] Étant donné un titulaire au-dessus de la limite Free après expiration de son plan, quand il consulte ses offres existantes, alors elles restent toutes visibles et modifiables par lui ; **seules les créations nouvelles** sont refusées avec `DENY_ENTITLEMENT`.
- [ ] Après un downgrade, aucune offre, aucun membre ni aucune donnée n'est supprimé, archivé ou masqué automatiquement (test de comptage avant/après).
- [ ] Les fonctions suivantes ne dépendent d'**aucun** entitlement (test par capacité) : recherche, fiches publiques, favoris, contact, avis, signalement, changement de contexte.
- [ ] L'interface (donnée d'API) distingue : gratuit, inclus, limite atteinte, pass disponible, upgrade possible (doc 05 §22).
Règles métier : toute restriction d'un droit déjà exercé nécessite un préavis (voir Q-CLI16 pour la durée).
Questions ouvertes : Q-CLI10, Q-CLI16 (que faire d'un dépassement durable : offres excédentaires visibles ou non ?).

---

### L1-11f — Souscription, renouvellement, upgrade et période de grâce
En tant que **titulaire autorisé** (personne, prestataire, ou propriétaire d'organisation),
je veux acheter, renouveler ou changer de plan,
afin d'obtenir les capacités correspondantes.
Réf. : UF-27 ; ENT-002 ; doc 05 §14, §16, §19 ; CDC §3.5 ; lot 1 ; dépend de L1-12

Critères d'acceptation :
- [ ] Quand un titulaire autorisé choisit un produit achetable, alors le service crée un achat, un entitlement `Pending`, et une intention de paiement (L1-12d) avec une clé d'idempotence ; un double clic ne crée ni deux achats ni deux intentions.
- [ ] Étant donné un membre d'organisation sans la capacité `billing.purchase` (nom provisoire), quand il tente d'acheter, alors la réponse est `DENY_PERMISSION`. La capacité est ajoutée à la matrice de l'ADR 0006 ; **aucun plan ne change la matrice**.
- [ ] Un produit pour organisation ne peut pas être acheté depuis le contexte personnel, et inversement (éligibilité par type de titulaire).
- [ ] Quand le paiement est confirmé (événement), alors l'entitlement est activé (L1-11c). Quand il échoue, alors l'utilisateur peut recommencer : nouvelle intention, même achat ou nouvel achat selon le motif (à fixer par l'architecte), jamais de double entitlement.
- [ ] Renouvellement : une notification de rappel est envoyée avant l'échéance (délai configurable) ; le renouvellement est un **nouvel achat payé explicitement** (voir C3). Un renouvellement réussi prolonge la période sans trou ni chevauchement ; l'historique est conservé.
- [ ] Période de grâce : si configurée (valeur 0 par défaut tant que le client n'a pas répondu), les capacités restent actives pendant la grâce, puis passent à `Expired`.
- [ ] Upgrade : les nouvelles capacités s'appliquent selon la politique configurée ; downgrade : voir L1-11e. Le **prorata n'est pas calculé** tant que Q-CLI12 est ouverte (l'upgrade démarre un nouveau produit à plein tarif ou est refusé : choix de l'architecte documenté).
- [ ] Aucune capacité n'est activée tant que l'événement de paiement n'est pas reçu (règle 7) : un test envoie un « retour de page succès » du client, l'entitlement reste `Pending`.
Règles métier : aucun prélèvement automatique ni portefeuille (règle 9 ; doc 01 SUB-001 pour les services). Le prix payé est conservé dans l'achat.
Hors périmètre : écran de choix de plan (voir §7.1, proposition L1-11-F) ; passes recrutement (produit, voir Q-CLI11).
Questions ouvertes : Q-CLI11, Q-CLI12, Q-CLI17, C3.

---

### L1-11g — Étanchéité plans / permissions / vérification (règles 2 et 3)
En tant que **chef de projet**,
je veux des tests qui prouvent qu'un paiement n'achète ni autorité ni vérification,
afin de protéger les deux règles les plus sensibles du client.
Réf. : règles 2, 3 ; doc 05 §2, §15 ; lot 1

Critères d'acceptation :
- [ ] Étant donné une organisation dont un membre est `EDITOR`, quand elle souscrit au plan le plus élevé, alors son rôle, ses capacités `org.*` et la matrice sont inchangés (test avant/après).
- [ ] Étant donné un prestataire ou une organisation non vérifiés, quand ils souscrivent à n'importe quel plan, alors `verified`/badge/statut KYC sont inchangés et aucun produit ne contient de capacité de type vérification (test sur tout le catalogue).
- [ ] Étant donné une organisation en cours de revendication (L1-01i), quand elle souscrit, alors aucun droit sur l'organisation n'est créé.
- [ ] Étant donné un compte sanctionné, alors un plan actif n'annule ni la sanction ni le masquage des offres.
- [ ] Aucun plan n'entre dans le score organique du classement (test : même score avec et sans plan).
- [ ] Un rôle de staff qui modifie les prix n'obtient aucune capacité de vérification ou de modération (séparation des rôles internes, CDC §3.17).
Questions ouvertes : aucune.

---

### L1-11h — Consultation de ses droits et de son usage
En tant que **titulaire**,
je veux voir mon plan, mes limites, ma consommation et mes échéances,
afin de comprendre ce que je peux faire et quand renouveler.
Réf. : UF-27 ; doc 05 §22 ; lot 1

Critères d'acceptation :
- [ ] Quand un membre autorisé du contexte demande ses droits, alors l'API renvoie, par capacité : limite, usage, échéance, statut, produit (nom et version).
- [ ] Un membre sans droit de facturation voit au plus le niveau de limite utile à son travail (ex. « 3 membres sur 5 »), pas les paiements.
- [ ] Un utilisateur d'un autre contexte ou d'une autre organisation reçoit 404 (pas 403) sur les droits d'un tiers.
- [ ] L'historique des achats du titulaire (produit, montant payé, devise, date, statut du paiement) est consultable pendant la durée de Q-CLI15.
Hors périmètre : écrans.

---

### L1-11i — Remboursement, rétrofacturation et sanction : réévaluation des droits
En tant que **agent finance**,
je veux que l'entitlement soit réévalué quand un paiement est remboursé ou contesté,
afin d'éviter qu'un droit reste actif sans paiement valable.
Réf. : doc 05 §14 (« Remboursement / chargeback : réévalué selon politique et audit ») ; COM-006 ; lot 1

Critères d'acceptation :
- [ ] Quand l'événement « remboursement confirmé » (L1-12g) concerne un achat de plan, alors une **décision de politique configurable** s'applique (révoquer, suspendre, laisser courir) ; **par défaut : suspendre et signaler à l'agent finance** (aucune révocation automatique irréversible).
- [ ] Un remboursement partiel ne révoque pas l'entitlement par défaut.
- [ ] Un entitlement `Suspended` pour sécurité ne consomme pas de période : sa fenêtre n'est pas prolongée automatiquement (voir Q-CLI16).
- [ ] La réévaluation est auditée avec la référence du remboursement.
Règles métier : approbation d'un remboursement = finance ; la réévaluation de l'entitlement est un **effet**, pas une nouvelle décision humaine.
Questions ouvertes : Q-CLI16 (politique de remboursement des plans, doc 05 §19 « TBD »).

---

### L1-11j — Octroi manuel par le personnel (proposition, optionnel)
En tant que **personnel (agent finance ou administrateur)**,
je veux accorder un droit gratuit à un titulaire pour un motif documenté (geste commercial, essai),
afin de tester ou compenser sans passer par un paiement.
Réf. : non demandé explicitement par le client ; à valider ; lot 1

Critères d'acceptation (si retenu) :
- [ ] Un octroi manuel exige capacité de staff, motif, durée, et seconde authentification (L1-15) ; il est audité (`ENTITLEMENT_MANUAL_GRANT`) avec le staff, le titulaire, le produit.
- [ ] L'entitlement porte `source = grant` et **aucun lien de paiement** ; il n'apparaît pas dans les revenus.
- [ ] Un octroi manuel ne peut jamais viser une capacité de vérification (inexistante) ni modifier un rôle.
Questions ouvertes : Q-CLI17 (le client veut-il des essais gratuits ?). **Non planifié sans réponse.**

---

# PARTIE B — L1-12 : module `payments` générique

### 5.1. Actions journalisées (`AuditLog`) pour L1-12

`PAYMENT_CREATED` (sans numéro de téléphone), `PAYMENT_STATUS_CHANGED` (avec source : webhook / réconciliation / expiration / staff), `WEBHOOK_REJECTED`, `REFUND_REQUESTED/APPROVED/REJECTED/SUBMITTED/CONFIRMED/FAILED`, `RECONCILIATION_CASE_OPENED/RESOLVED`, `PAYMENTS_SWITCH_CHANGED`, `FINANCE_ADJUSTMENT`. Toute action financière de staff exige la seconde authentification (CDC §3.17) : branchée par L1-15, voir dépendances.

### 5.2. Machines d'état (doc 08 §4 et §16)

- **Payment :** `Initiated → Pending → Successful | Failed | Expired | Cancelled | ReconciliationRequired` ; `Unknown` seulement si indéterminé ; pas de retour de `Successful` vers `Pending`. Un nouvel essai crée un **nouveau** Payment.
- **Refund :** `Requested → UnderReview → Approved → Submitted → Processing → Refunded | Failed` ; `Cancelled`, `Rejected`. `Approved ≠ Refunded`.

---

### L1-12a — Retrait de l'ancien modèle et interrupteur global
En tant que **chef de projet**,
je veux retirer le modèle `Transaction` (achat d'annonce avec séquestre « HELD ») et poser un interrupteur de paiements,
afin de respecter les règles 8 et 9 et le périmètre V1.
Réf. : L0-13 ; règle 9 ; CDC §3.14, §3.17 (interrupteurs) ; lot 1

Critères d'acceptation :
- [ ] Après la refonte, aucun modèle, statut, route ni texte ne mentionne séquestre, `HELD`, `laxpaie`, ou achat d'annonce (recherche textuelle + test).
- [ ] Un interrupteur « paiements » (global) et un par type d'objet payé (`plan`, `promotion`, `ticket`, `subscription`, `donation`) existent en base, modifiables par le personnel, audités. Valeurs de départ : `plan` et `promotion` actifs seulement une fois le fournisseur configuré ; `ticket`, `subscription`, `donation` **désactivés**.
- [ ] Quand un type est désactivé, alors la création d'intention est refusée avec `PAYMENTS_DISABLED` ; les paiements déjà en cours continuent d'être traités par webhook et rapprochement.
- [ ] Les données de l'ancienne table (s'il y en a) sont traitées selon la décision de l'architecte (ADR 0002 permet une réinitialisation avant production) : **question CP, pas de suppression sans accord**.
Questions ouvertes : Q-CP1.

---

### L1-12b — Interface fournisseur et sélection par configuration
En tant que **développeur**,
je veux un contrat de fournisseur de paiement unique et un registre,
afin de brancher l'agrégateur réel sans toucher aux modules consommateurs.
Réf. : COM-001, COM-002 ; CDC §3.14 ; doc 08 §5 ; doc 13 §10 ; lot 1

Critères d'acceptation :
- [ ] Le contrat définit au minimum : créer une demande de paiement ; vérifier la signature d'un webhook ; interpréter un événement ; interroger le statut d'un paiement ; soumettre un remboursement ; interroger son statut ; lister le relevé d'une journée.
- [ ] Le fournisseur actif est choisi par configuration (réglage en base ou variable d'environnement), jamais par un test `if` dans un module consommateur.
- [ ] Les secrets (clé API, secret webhook) sont lus depuis l'environnement ; aucun secret n'est stocké en base, ni dans l'audit, ni dans les journaux (test de recherche dans les journaux).
- [ ] Un fournisseur indisponible (timeout, erreur 5xx) laisse le Payment en `Pending` ou `ReconciliationRequired`, **jamais** `Failed` ni `Successful` supposé (COM-AC-03).
- [ ] Un fournisseur non reconnu en configuration fait échouer le démarrage de la création d'intention avec une erreur claire, sans repli silencieux sur le faux fournisseur.
Hors périmètre : choix et intégration de l'agrégateur réel ; carte bancaire (option, CDC §3.14).
Questions ouvertes : Q-CLI18 (agrégateur et contrat, LEG-PAY-03).

---

### L1-12c — Faux fournisseur de paiement
En tant que **développeur et testeur**,
je veux un fournisseur simulé réaliste,
afin de valider tout le cycle sans agrégateur réel.
Réf. : doc 08 §5, §26, COM-AC-01 à 06 ; lot 1

Critères d'acceptation :
- [ ] Le faux fournisseur n'est activable que si un réglage explicite l'autorise ; **en production** (réglage d'environnement `DEBUG=False` et variable de production) il est refusé au démarrage (test).
- [ ] Scénarios déclenchables par données de test : succès, échec, expiration, délai, **webhook en double**, **webhook jamais reçu**, **montant différent**, **timeout à la création**, **webhook avant la réponse au client**, remboursement réussi, remboursement en échec.
- [ ] Il **signe** ses webhooks avec un secret de test et passe par la même route et la même vérification que le réel ; un test envoie un webhook non signé : il est rejeté.
- [ ] Il produit un relevé journalier cohérent avec les paiements créés, utilisable par le rapprochement (L1-12i), y compris avec des écarts injectés.
- [ ] Aucune page ni route ne permet de marquer un paiement réussi sans passer par un webhook signé (même en développement).
Hors périmètre : simulation de réseaux Mobile Money réels.

---

### L1-12d — Intention de paiement idempotente
En tant que **module consommateur** (plans, promotions, billets…),
je veux créer une intention de paiement pour un objet, de façon rejouable,
afin d'éviter doubles débits et doubles achats après une coupure.
Réf. : COM-001 ; CDC §3.14 (Idempotence) ; doc 08 §3, §5, §26 ; COM-AC-01 ; lot 1

Critères d'acceptation :
- [ ] Étant donné une même clé d'idempotence et les mêmes paramètres, quand la création est rejouée (5 fois, y compris en parallèle), alors **un seul** Payment et **une seule** demande fournisseur existent, et la réponse est identique.
- [ ] Étant donné la même clé avec un montant, une devise ou un objet différent, alors la réponse est une erreur de conflit (`IDEMPOTENCY_CONFLICT`) sans effet.
- [ ] La clé est obligatoire ; son absence est refusée.
- [ ] Le Payment enregistre : payeur (utilisateur), contexte du payeur (type et UUID), objet payé (type + UUID, sans clé étrangère), montant attendu, devise, moyen, fournisseur, statut, bénéficiaire éventuel (voir C5), date d'expiration de la fenêtre de paiement (configurable).
- [ ] Le montant provient du module appelant côté serveur ; l'API publique de `payments` n'accepte **jamais** de montant d'un navigateur.
- [ ] Un utilisateur ne peut payer que dans un contexte dont il est membre avec la capacité de facturation ; sinon refus.
- [ ] Étant donné un fournisseur ou un type d'objet désactivé (L1-12a), alors `PAYMENTS_DISABLED`.
- [ ] Étant donné un double clic en moins d'une seconde, alors une seule intention est créée (action lock).
- [ ] Le moyen de paiement et le numéro Mobile Money sont transmis au fournisseur ; le numéro est stocké **masqué** (4 derniers chiffres) pas en clair (voir L1-12l).
Règles métier : durée de conservation de la clé configurable (Q-CLI15). Un Payment en `Failed`, `Expired` ou `Cancelled` n'est jamais rejoué : nouvel essai = nouveau Payment.
Hors périmètre : paiement en espèces (hors V1) ; commandes.
Questions ouvertes : Q-CLI13, Q-CLI18.

---

### L1-12e — Webhook signé : seule source de vérité
En tant que **système**,
je veux traiter une notification du fournisseur seulement si elle est authentique et unique,
afin qu'un paiement ne soit « réussi » que sur confirmation signée.
Réf. : COM-002 ; règle 7 ; CDC §3.14 ; doc 08 §5 étapes 4 à 8, §21 ; COM-AC-02, 03, 18 ; lot 1

Critères d'acceptation :
- [ ] Étant donné une requête sans signature valide (absente, mauvaise, rejouée hors fenêtre temporelle configurable), alors réponse 401/403, aucun changement d'état, une ligne `WEBHOOK_REJECTED` sans corps complet dans l'audit.
- [ ] Étant donné un événement authentique `Successful` dont montant, devise et référence **concordent** avec le Payment, alors le Payment passe à `Successful` **une seule fois** et un événement de domaine `payments.payment_succeeded` est émis dans la même transaction (outbox, ADR 0003).
- [ ] Étant donné le même événement reçu deux fois (même identifiant fournisseur), alors la seconde réponse est un succès HTTP idempotent, aucun second événement de domaine, aucune seconde notification (COM-AC-02, COM-AC-18).
- [ ] Étant donné un montant ou une devise différent, alors le Payment passe à `ReconciliationRequired`, un cas est ouvert, **aucune** confirmation n'est émise (doc 08 §21).
- [ ] Étant donné un événement pour une référence inconnue, alors il est enregistré (non traité) et signalé, sans erreur 500.
- [ ] Étant donné un événement reçu **avant** que la réponse de création soit renvoyée au client, alors l'état final est appliqué et lu par le client ensuite (doc 08 §26).
- [ ] Étant donné un événement `Failed` reçu après un `Successful` pour le même Payment, alors le statut reste `Successful`, l'incohérence ouvre un cas finance (doc 08 §21 : « bloquer correction automatique risquée »).
- [ ] Étant donné un événement `Successful` reçu après `Expired` ou `Cancelled`, alors il est traité comme incohérence : `ReconciliationRequired`, pas de confirmation automatique.
- [ ] Les événements sont stockés (`ProviderEvent` : identifiant, fournisseur, signature vérifiée oui/non, date, charge utile minimisée) ; la charge utile ne contient ni secret ni numéro en clair.
- [ ] Aucune route de l'API publique (authentifiée par utilisateur) ne permet de changer le statut d'un Payment (test : tous les verbes sur toutes les routes).
Règles métier : la réponse au client lors de la création est « en cours de confirmation », jamais « payé » (doc 08 §5 étape 3 ; règle 7).
Hors périmètre : choix de la bibliothèque de signature.
Questions ouvertes : Q-CLI18 (méthode de signature du fournisseur réel).

---

### L1-12f — Lecture de l'état par le client, expiration, timeouts
En tant que **payeur**,
je veux connaître l'état de mon paiement après une coupure ou une fermeture de l'application,
afin de ne pas payer deux fois.
Réf. : doc 08 §5 étapes 3, 7 ; §26 ; COM-AC-03 ; lot 1

Critères d'acceptation :
- [ ] Un payeur (et un membre autorisé du même contexte) lit l'état de ses paiements par identifiant ; un autre utilisateur reçoit 404.
- [ ] Après fermeture de l'application, un nouveau chargement lit l'état serveur et **ne crée pas de nouvelle charge** tant qu'un Payment `Pending` existe pour la même clé.
- [ ] Une commande cron passe en `Expired` les Payment `Initiated`/`Pending` dont la fenêtre est dépassée **après interrogation du fournisseur** : si le fournisseur répond « réussi », le Payment est traité comme un succès (idempotent) ; s'il est injoignable, le Payment passe à `ReconciliationRequired`, pas à `Expired`.
- [ ] Les libellés renvoyés pour `Pending` sont neutres (« en cours de confirmation ») ; aucun terme « payé » avant `Successful`.
- [ ] Le payeur peut annuler une tentative `Initiated` ; il ne peut pas annuler une tentative déjà `Pending` côté fournisseur sauf si le contrat du fournisseur le permet (sinon refus explicite).

---

### L1-12g — Remboursement : objet distinct et workflow
En tant que **agent finance**,
je veux créer et suivre un remboursement lié au paiement d'origine,
afin de rendre les fonds sans réécrire l'historique.
Réf. : COM-006 ; CDC §3.14 ; doc 08 §16, §17, §27 ; COM-AC-08, 09, 10, 16, 17 ; lot 1 (utilisé par plans, promotions ; billets au lot 2)

Critères d'acceptation :
- [ ] Un remboursement référence obligatoirement un Payment `Successful` et l'objet payé ; il a son propre statut (`Requested … Refunded`) ; le Payment d'origine **n'est jamais modifié** (test : égalité de l'état avant/après).
- [ ] Une demande peut être créée par le système (événement métier, ex. promotion suspendue à tort) ou par le personnel autorisé ; un utilisateur ordinaire ne crée jamais directement un remboursement financier (il passe par une demande, sans effet financier).
- [ ] Quand l'approbation est donnée, le remboursement reste `Approved` et s'affiche « approuvé, non remboursé » ; il passe à `Refunded` **seulement** après confirmation signée du fournisseur (COM-AC-09).
- [ ] La somme des remboursements confirmés **et en cours** pour un Payment ne dépasse jamais le montant payé (test de concurrence : deux demandes simultanées dont la somme dépasse, une est refusée) (COM-AC-10).
- [ ] Le remboursement conserve la devise du paiement (sauf règle explicite du fournisseur).
- [ ] La soumission au fournisseur est idempotente : un retry ne crée pas deux remboursements (COM-AC-16).
- [ ] Un remboursement `Failed` reste visible, avec motif, et peut être repris par un nouveau remboursement lié, sans double remboursement.
- [ ] Au-dessus d'un seuil configurable, l'approbateur doit différer du demandeur (« quatre yeux »). Le seuil est vide (= toujours quatre yeux) tant que Q-CLI19 n'est pas tranchée.
- [ ] Toute action de remboursement exige un motif structuré (code + notes) et est auditée ; la seconde authentification est requise (L1-15).
- [ ] Si le fournisseur n'accepte pas les remboursements partiels ou complets, la demande est refusée à la création avec un message clair ; elle passe en traitement manuel (hors plateforme) tracé.
Règles métier : aucun solde n'est créé au bénéfice du payeur (pas d'avoir, pas de crédit) : le remboursement va au moyen de paiement d'origine (règle 9).
Hors périmètre : litiges (COM-007, TRU-006) ; annulation d'événement (L2-02).
Questions ouvertes : Q-CLI19, Q-CLI16.

---

### L1-12h — Journal financier append-only
En tant que **agent finance**,
je veux un journal immuable des événements financiers,
afin de justifier tout état et toute correction.
Réf. : doc 08 §22 ; doc 13 §10 ; règle 12 ; COM-AC-17 ; lot 1

Critères d'acceptation :
- [ ] Chaque transition de Payment, de Refund et chaque correction crée une entrée (ancien et nouvel état, montant, devise, source, horodatage, référence fournisseur).
- [ ] Les entrées ne sont ni modifiables ni supprimables par l'API, l'administration ni les services (test : tentative de modification lève une erreur) ; une correction crée une **entrée compensatoire** liée.
- [ ] Une correction manuelle exige : capacité de staff, motif, référence de cas, seconde authentification ; sinon refus (COM-AC-17).
- [ ] **Aucun solde** par utilisateur, par organisation ou par bénéficiaire n'est calculé, stocké ni exposé par le journal (voir C2) ; seul un total d'exploitation (revenus par produit et par jour) est exposé au back-office.
Questions ouvertes : C2.

---

### L1-12i — Rapprochement quotidien
En tant que **agent finance**,
je veux comparer chaque jour nos paiements au relevé du fournisseur,
afin de détecter paiements perdus, doublons et écarts.
Réf. : COM-002 ; CDC §3.14 (Rapprochement) ; doc 08 §21 ; ADM-003 ; lot 1

Critères d'acceptation :
- [ ] Une commande cron quotidienne (idempotente : la relancer le même jour ne crée pas de doublon) compare les paiements du jour J-1 au relevé du fournisseur et crée un enregistrement de rapprochement du jour.
- [ ] Cas géré « local `Pending`, fournisseur `Successful` » : vérifie montant, devise, référence, puis applique le succès **de façon idempotente** (même événement de domaine que le webhook, émis une fois).
- [ ] Cas « local `Successful`, fournisseur échec ou absent » : **aucune correction automatique** ; cas finance ouvert (doc 08 §21).
- [ ] Cas « montant différent », « doublon fournisseur », « webhook manquant », « remboursement en attente trop long » : chacun produit un cas distinct avec la raison.
- [ ] Un écart non résolu est visible dans la liste « À traiter » de l'agent finance (donnée d'API ; écran en L1-15), avec ancienneté.
- [ ] La résolution d'un cas exige un motif et est auditée ; elle crée une entrée du journal (L1-12h).
- [ ] Un export CSV des paiements et écarts d'une période est disponible au rôle finance (données minimisées : pas de numéro complet).
- [ ] Si le fournisseur est injoignable, la commande échoue proprement, journalise l'échec et peut être relancée ; elle ne marque aucun écart à tort.
Hors périmètre : écran (L1-15) ; règlement comptable ; reversement.
Questions ouvertes : Q-CLI20 (heure de clôture, fuseau, jour férié).

---

### L1-12j — Frais du fournisseur affichés de façon transparente
En tant que **payeur**,
je veux voir les frais éventuels du fournisseur avant de payer,
afin d'éviter toute surprise, sans qu'il s'agisse d'une commission de la plateforme.
Réf. : règle 6 ; CDC §3.14 (Commission) ; doc 05 §3 ; doc 12 LEG-PAY-09, LEG-TAX-06, LEG-EVT-03 ; lot 1

Critères d'acceptation :
- [ ] Le Payment distingue le **prix de l'objet**, les **frais du fournisseur** (valeur fournie par le fournisseur ou configurée) et le **total débité**.
- [ ] L'écran et l'API affichent la ligne « Frais du fournisseur de paiement » séparée ; aucune ligne « commission » ni pourcentage de la plateforme n'existe dans le code, les libellés ni la configuration (recherche textuelle + test de schéma).
- [ ] Aucun réglage ne permet de saisir un taux en pourcentage appliqué par la plateforme sur un montant payé.
- [ ] Tant que Q-CLI21 est ouverte (frais répercutés ou absorbés), la valeur de départ est « frais à 0 affichés », et le choix est un réglage par fournisseur.
Questions ouvertes : Q-CLI21.

---

### L1-12k — Notifications transactionnelles dédupliquées
En tant que **payeur**,
je veux être informé des transitions importantes, une fois chacune,
afin de suivre mon paiement et mon remboursement.
Réf. : doc 08 §24 ; COM-AC-18 ; NTF-001 ; lot 1

Critères d'acceptation :
- [ ] Les notifications « paiement en cours », « paiement confirmé », « paiement échoué ou expiré », « remboursement soumis », « remboursé », « remboursement échoué » sont émises via événements de domaine vers le module de notifications.
- [ ] Rejouer un webhook ou relancer le rapprochement n'envoie jamais deux fois la même notification (clé de déduplication = identifiant de transition).
- [ ] Une notification « en cours » n'emploie jamais le mot « payé » ; « remboursé » n'apparaît qu'après `Refunded`.
- [ ] Un échec d'envoi de notification n'affecte pas l'état du paiement (réessai séparé).
- [ ] Aucun montant ni numéro de téléphone complet dans le texte d'une notification push/SMS (le SMS reste réservé à l'OTP et à la sécurité, CDC §3.15).

---

### L1-12l — Permissions, confidentialité et reçu technique
En tant que **payeur et agent finance**,
je veux que chacun voie seulement ce qui le concerne, et que le reçu ne soit pas confondu avec une facture fiscale,
afin de respecter la finalité des données et les obligations fiscales à valider.
Réf. : règle 10 ; doc 08 §23, §25, §27 ; COM-AC-19 ; doc 12 LEG-PAY-10, LEG-TAX ; lot 1

Critères d'acceptation :
- [ ] Voir ses paiements : payeur et membres autorisés de son contexte ; un tiers, y compris un autre membre de l'organisation sans capacité de facturation, reçoit 404.
- [ ] Le rôle « agent finance » voit tous les paiements et remboursements ; les rôles support, modérateur et vérificateur ne voient **que** l'état d'un paiement lié à un dossier ouvert (pas les numéros ni les montants détaillés).
- [ ] Le numéro Mobile Money n'apparaît ni dans les journaux, ni dans l'audit, ni dans les événements de domaine ; il n'est stocké que masqué.
- [ ] Le reçu technique porte le titre « Reçu de paiement » ou « Confirmation de transaction » et **jamais** « Facture » (COM-AC-19) tant que Q-CLI14 n'est pas tranchée.
- [ ] Les référence et durées de conservation (paiements, journaux, événements fournisseur) sont des réglages (Q-CLI15) ; aucune suppression avant décision (le cron de purge n'existe pas tant que la durée n'est pas fixée).
Questions ouvertes : Q-CLI14, Q-CLI15.

---

### L1-12m — Bénéficiaire et modèle de reversement : neutralité
En tant que **chef de projet**,
je veux que le module n'impose pas encore de modèle de reversement,
afin de ne pas préjuger de la réponse juridique (LEG-PAY-01, 02, 08).
Réf. : CDC §3.14 (point à trancher) ; règle 9 ; doc 12 LEG-PAY-01, 02, 04, 08 ; doc 08 §29 ; lot 1 puis 2

Critères d'acceptation :
- [ ] Le Payment porte un champ « bénéficiaire » **facultatif** (référence opaque : `platform` pour les plans et promotions ; sinon organisation ou prestataire). Pour les plans et promotions, la valeur est toujours `platform`.
- [ ] Aucun flux de reversement, aucune table de solde ou de versement, aucun statut « à reverser » n'est créé par L1-12.
- [ ] Un type d'objet dont le bénéficiaire n'est pas la plateforme (`ticket`, `subscription`, `donation`) **ne peut pas être activé** (interrupteur L1-12a) tant que Q-CLI22 n'est pas tranchée et qu'une ADR n'est pas ajoutée ; le test vérifie qu'il est désactivé par défaut et que son activation est refusée si le fournisseur actif ne déclare pas le « versement direct à un compte marchand ».
- [ ] Le contrat de fournisseur (L1-12b) prévoit l'option « compte marchand du bénéficiaire », sans l'implémenter dans le faux fournisseur au-delà d'un champ simulé.
Questions ouvertes : Q-CLI22.

---

## 3. Dépendances

| Story | Dépend de | Est requise par |
|---|---|---|
| L1-11a, b, c, d, e, g, h | ADR entitlements (architecte) ; ADR 0006 (matrice de capacités) | L1-13 (crédits de promotion), L1-14 (niveau `CAP-ANALYTICS`, export CSV), L1-01 (`CAP-TEAM-MEMBER`, branché par tâche séparée), L2-xx (événements, emplois) |
| L1-11f | **L1-12d, e** (paiement), ADR 0006 (capacité `billing.*`) | UF-27 |
| L1-11i | L1-12g | — |
| L1-11j | L1-15 (seconde authentification) | — |
| L1-12a à f, h, k | ADR payments (architecte), outbox (ADR 0003), notifications | L1-11f, L1-13 |
| L1-12g, i, l (parties staff) | L1-15 (seconde authentification, écrans, rôle « agent finance ») | L2-02 (remboursement billets) |
| L1-12m | Q-CLI22, doc 12 | L2-02, L2-05, L2-06 |
| L2-02 billets | L1-12d à g, m | — |
| L2-05 abonnements services (SUB-001) | L1-12d à g, m ; règle : aucun prélèvement automatique | — |
| L2-06 dons | L1-12m ; validation juridique (bloqué) | — |
| L1-13 promotions | L1-11d (crédits), L1-12d à g | L1-14 |

**Ordre recommandé :** L1-12a, b, c, d, e (socle) en parallèle des spécifications L1-11a à e ; puis L1-12f, g, h, i ; puis L1-11f ; L1-13 ensuite.

---

## 4. Contradictions et tensions avec les règles verrouillées (à ne pas trancher seuls)

### C1. Crédits de promotion inclus dans un plan vs « aucun solde stocké »
- **Sources :** CDC §3.5 (« crédits de promotion inclus ») et doc 05 (`CAP-PROMO-CREDIT`, type « amount/count ») ; CDC §3.14 (« Aucun solde stocké ») ; règle 9.
- **Tension :** un « crédit » exprimé en **montant** ressemble à un portefeuille.
- **Options :** (A) crédit = **nombre** de promotions d'une durée donnée (quota de type « count »), non monétaire, non transférable, non remboursable, qui expire ; (B) crédit en montant : **refusé**, contraire à la règle 9.
- **Recommandation :** A. À faire confirmer par le client (Q-CLI23).

### C2. Journal financier (« ledger ») vs règle 9
- **Sources :** doc 08 §22 et doc 13 (`LedgerEntry` avec compte, sens, montant) ; règle 9, doc 13 « PlatformWallet/StoredBalance hors V1 ».
- **Tension :** un journal en partie double devient vite un solde.
- **Recommandation :** journal **d'événements** append-only (L1-12h), sans compte par client, sans solde calculé exposé. À confirmer avec le client (Q-CLI23).

### C3. Plans « abonnement » vs absence de prélèvement automatique
- **Sources :** doc 05 §4 (abonnement périodique, SaaS) ; doc 01 SUB-001 (« ne crée pas de prélèvement » pour les abonnements de service) ; règle 9 ; CDC §3.14 ; Mobile Money (paiement initié par le payeur).
- **Tension :** « abonnement » suggère un prélèvement récurrent ; aucune source n'autorise la conservation d'un mandat ou d'un moyen de paiement (équivalent portefeuille).
- **Recommandation :** période prépayée, **renouvellement par nouveau paiement explicite** avec rappel (L1-11f). À confirmer (Q-CLI17).

### C4. Écart de catalogue CDC vs doc 05
- **Sources :** CDC §3.5 cite 4 plans (Particulier Premium, Professionnel, Business, Business Pro). Doc 05 §4 ajoute **Free** (socle), **Enterprise**, **passes** et **achats ponctuels**. ENT-003 (passes) est « V1 — Configurable ».
- **Options :** (A) V1 = Free + 4 plans CDC ; moteur capable de passes mais **aucun** pass seedé ; Enterprise sur contrat hors plateforme. (B) intégrer Enterprise et pass recrutement.
- **Recommandation :** A. Le catalogue étant en base, B reste possible sans migration (Q-CLI9, Q-CLI11).

### C5. Doc 08 couvre des domaines hors V1
Commandes, cash, restauration, livraison (doc 08 §6 à §14) sont **hors V1** (CLAUDE.md §3.2, CDC §3.14). Rien n'est repris ici. Les critères COM-AC-04 à 07, 11 à 12 ne sont pas applicables. COM-AC-13 à 15 relèvent de L2-02.

### C6. Ancien module `payments`
`payments.Transaction` encode un séquestre (`HELD`) : contradiction directe avec la règle 9. Traité par L1-12a ; décision de données : Q-CP1.

### C7. « Premium » du doc 05 vs principe « aucun avantage cachant la confiance »
Doc 05 §6 ouvre, pour Particulier Premium, un « canal/priorité opérationnelle raisonnable » de support. La règle verrouillée est que le paiement n'influence jamais sécurité ni décision. **Pas de contradiction** si limité au support commercial ; critère de L1-11g (« modération et sécurité indépendantes ») le garde. Signalé pour information.

---

## 5. Questions ouvertes

### Pour le client (continuité de la numérotation Q-CLI1 à Q-CLI8 de L1-01)

| ID | Question | Recommandation | Bloquant pour |
|---|---|---|---|
| Q-CLI9 | Liste définitive des produits V1 : Free, Particulier Premium, Professionnel, Business, Business Pro ; Enterprise sur contrat hors plateforme ? Prix exacts, devise, mensuel ou annuel (doc 05 §19 « TBD ») | A (C4). Livrer sans prix ; plans non achetables jusqu'à réponse | Mise en vente (pas le développement) |
| Q-CLI10 | Quotas par plan pour les 4 capacités V1 (offres actives, membres d'équipe, crédits de promotion, niveau d'analytics/export CSV) et limites du Free | Le client fournit un tableau ; le développement avance sur des valeurs de test marquées « provisoires » en base | Mise en vente |
| Q-CLI11 | Passes temporaires (ENT-003, ex. Pass recrutement 30 jours) : en V1 ou plus tard ? | Plus tard (dépend des emplois, lot 2) ; moteur prêt | Non |
| Q-CLI12 | Prorata, upgrade en cours de période, période de grâce après échec de renouvellement | Pas de prorata en V1 ; grâce de 0 jour ; upgrade = nouveau produit | Non (valeurs de départ prévues) |
| Q-CLI13 | Devise(s) de facturation des plans : USD, CDF ou les deux ? Taux de change ? | USD et CDF chacun avec son prix, aucun taux calculé | Mise en vente |
| Q-CLI14 | Taxes (TVA), reçu vs facture : qui émet, quelles mentions (LEG-TAX, doc 08 §23) ? | Reçu technique seul en V1 (C ci-dessus) | Mise en vente |
| Q-CLI15 | Durées de conservation : paiements, journal financier, événements fournisseur, clés d'idempotence, historique d'entitlements (LEG-PAY-10, AML) | Aucune purge avant réponse | Non pour le dev ; oui pour la production |
| Q-CLI16 | Politique de remboursement des plans et passes (doc 05 §19) ; sort d'un entitlement remboursé ou sanctionné ; offres excédentaires après downgrade | Suspension + revue finance ; offres excédentaires visibles, création bloquée | Mise en vente |
| Q-CLI17 | Renouvellement par nouveau paiement explicite plutôt que prélèvement automatique (C3) ? Essais gratuits ou octrois manuels (L1-11j) ? | Oui au renouvellement explicite ; pas d'essai en V1 | L1-11f (valeur de départ prête) |
| Q-CLI18 | Agrégateur de paiement choisi, moyens (M-Pesa, Orange Money, Airtel Money, carte), signature des webhooks, contrat (LEG-PAY-03) | Hors cette tâche ; le faux fournisseur suffit au développement | Mise en production |
| Q-CLI19 | Seuil de remboursement qui exige deux personnes ; qui approuve | Toujours deux personnes tant que non fixé | Non (défaut sûr) |
| Q-CLI20 | Heure et fuseau de clôture du rapprochement quotidien | Africa/Kinshasa, 02 h | Non |
| Q-CLI21 | Frais du fournisseur : répercutés au payeur ou absorbés ? | Affichés, jamais en pourcentage plateforme | Mise en vente |
| Q-CLI22 | Reversement pour billets, abonnements et dons : versement direct à chaque bénéficiaire (compte marchand) ou encaissement puis reversement (LEG-PAY-01, 02, 08) | Versement direct (CDC §3.14 recommande) ; **inactif tant que non tranché par le client et son conseil juridique** | L2-02, L2-05, L2-06 |
| Q-CLI23 | Confirmer C1 (crédits de promotion en nombre, pas en montant) et C2 (journal sans solde) | A (C1), journal d'événements (C2) | L1-11a, L1-12h |

### Pour le chef de projet / l'utilisateur

| ID | Question | Recommandation |
|---|---|---|
| Q-CP1 | Que faire des données de l'ancienne table `payments_transaction` et de la migration : réinitialisation par ADR (ADR 0002) ou conversion ? | Réinitialisation (aucune donnée de production, module inerte, aucune route) |
| Q-CP2 | Capacité `billing.*` : qui peut acheter, qui peut seulement voir ? | `OWNER` achète ; `OWNER` et `ADMIN` voient ; autres : aucun accès (à ajouter à la matrice ADR 0006) |
| Q-CP3 | Seconde authentification (L1-15) : en attendant, les actions financières du personnel sont-elles refusées ou autorisées sans ? | Refusées (défaut sûr) ; services prêts avec crochet |
| Q-CP4 | Un front pour UF-27 (plans) et pour le suivi de paiement est-il créé ? | Oui : voir §7.1 |

---

## 6. Questions bloquantes pour l'architecte

1. **Q-CP1 et Q-CP2** : sort de l'ancien module et capacité de facturation. Réponses attendues avant l'ADR payments et l'ADR entitlements.
2. **C1, C2, C3** : confirmer la lecture « crédit = nombre », « journal sans solde », « renouvellement explicite » avant de figer le modèle de données (irréversible une fois partagé).
3. **Frontière de domaine :** `payments` ne connaît pas l'objet payé ; le lien paiement ↔ entitlement se fait par événement et par UUID. L'architecte doit définir l'événement de domaine `payments.payment_succeeded` et le contrat d'idempotence côté consommateur (le consommateur doit survivre à un événement rejoué).
4. **Quotas existants :** inventorier les limites codées aujourd'hui (offres actives, membres, organisations, photos) et dire lesquelles deviennent quota commercial (règle 11) et lesquelles restent anti-abus.
5. **Concurrence sur SQLite :** consommation atomique de quota et plafond de remboursements cumulés doivent reposer sur un verrou de service portable (pas de contrainte conditionnelle, CLAUDE.md §5).

Aucune question du client ne bloque le **développement** ; Q-CLI9, 10, 13, 14, 16, 21 bloquent la **mise en vente**, Q-CLI18 et Q-CLI22 la mise en production des moyens de paiement et des flux tiers.

---

## 7. Mises à jour proposées (non appliquées)

### 7.1. Backlog (lignes à ajouter par le CP)

| ID | Tâche | Agents | Statut | Réf. |
|---|---|---|---|---|
| L1-11-F | Front : choix de plan, achat, droits et usage du titulaire (UF-27) | designer-ux, dev-frontend | À faire (après L1-11f et L1-12d) | doc 02 UF-27 |
| L1-12-F | Front : suivi d'un paiement (« en cours de confirmation »), reçu technique | designer-ux, dev-frontend | À faire (après L1-12d à f) | doc 08 §5 |
| L1-11-W | Branchement des quotas : offres actives (`marketplace`), membres (`identity`), analytics/export (`L1-14`) | dev-backend | À faire (après L1-11d) | §3.5, §3.6 |

### 7.2. CDC §3.5 (diff texte, à n'appliquer que sur demande du CP)

- **Ancien :** « Les plans Particulier Premium, Professionnel, Business et Business Pro (document 05 du client) donnent des quotas : nombre d'offres actives, crédits de promotion inclus, statistiques avancées, membres d'équipe. »
- **Nouveau :** « Le plan gratuit (Free) reste utile. Les plans Particulier Premium, Professionnel, Business et Business Pro (document 05 du client) donnent des quotas : nombre d'offres actives, nombre de promotions incluses (un nombre, jamais un montant), statistiques avancées, membres d'équipe. Les plans se paient par période prépayée et se renouvellent par un nouveau paiement ; aucun prélèvement automatique. Enterprise et les passes temporaires sont hors V1 en l'état. »

### 7.3. CDC §3.14 (diff texte)

- **Ajout après la table :** « Le journal financier est un journal d'événements immuable ; il ne calcule ni n'expose aucun solde par client ou par bénéficiaire. »

---

## 8. Récapitulatif des stories

| ID | Titre | Dépend de |
|---|---|---|
| L1-11a | Catalogue de produits et capacités, versionné | ADR |
| L1-11b | Prix, périodes, marchés configurables | L1-11a |
| L1-11c | Entitlements : statuts, expiration | L1-11a, L1-12e |
| L1-11d | Vérification d'accès, consommation de quota | L1-11c |
| L1-11e | Gratuit utile ; downgrade sans suppression | L1-11d |
| L1-11f | Souscription, renouvellement, upgrade, grâce | L1-12d, e |
| L1-11g | Étanchéité plans / permissions / vérification | L1-11d |
| L1-11h | Consultation des droits et de l'usage | L1-11c |
| L1-11i | Réévaluation sur remboursement ou sanction | L1-12g |
| L1-11j | Octroi manuel (optionnel, non planifié) | L1-15, Q-CLI17 |
| L1-12a | Retrait de l'ancien modèle ; interrupteurs | Q-CP1 |
| L1-12b | Interface fournisseur | — |
| L1-12c | Faux fournisseur | L1-12b |
| L1-12d | Intention de paiement idempotente | L1-12b |
| L1-12e | Webhook signé | L1-12d |
| L1-12f | Lecture d'état, expiration, timeouts | L1-12e |
| L1-12g | Remboursement distinct | L1-12e |
| L1-12h | Journal financier append-only | L1-12d |
| L1-12i | Rapprochement quotidien | L1-12e, h |
| L1-12j | Frais du fournisseur transparents | L1-12d |
| L1-12k | Notifications transactionnelles | L1-12e, g |
| L1-12l | Permissions, confidentialité, reçu technique | L1-12d |
| L1-12m | Bénéficiaire et neutralité de reversement | L1-12d |
