# ECA-03 — Application des quotas des plans (plan d'implémentation)

Réf. : CDC v1.2 §3.5 (ENT-001/002) ; ADR 0009 §6-8, §17 (E2, E3) ; ADR 0012 (décisions de ce plan) ; règles 2, 11, 12.
Date : 23/12/2026. Statut : proposé, en attente des réponses de la section 12.

## 1. Constat sur l'existant

- `payments/plans_services.get_effective_limits(holder_type, holder_id)` calcule la limite effective (`max(Free, droits actifs)`), renvoie `used`, `remaining`, `over_limit`, `ui_state`. **Aucun service ne l'appelle pour refuser.** `GET /api/v1/entitlements/summary/` l'expose au front, qui affiche « quotas indicatifs, non appliqués » (`i18n fr.ts` `plans.provisional`).
- `used` n'existe que pour `CAP-PUB-LISTING` (`marketplace_services.count_active_offers`). `CAP-TEAM-MEMBER` : `used = None`. `CAP-PROMO-CREDIT` : n'est lu nulle part ; les promotions s'achètent uniquement par paiement (`promotions_services.create_promotion`), aucun crédit n'est consommé.
- Valeurs semées (migration `payments 0003_seed_demo_catalog`, **provisoires**) : Free = 10 offres, 3 membres, 0 crédit ; Pro = 50 / 10 / 2 ; Premium = illimité / 50 / 5.
- `payments` importe `marketplace.services` et `identity.services` : l'inverse est impossible (cycle, frontière). D'où la passerelle `platform_core/quotas.py` (ADR 0012 D1).
- Limites anti-abus distinctes, **inchangées** : `max_pending_invitations` (20), `max_organizations_per_account`, `max_categories_per_context`, 8 photos par offre, quotas de révélation. Aucun plan ne les relève.

## 2. Inventaire des quotas à appliquer

| Capacité | Mode | Titulaire | Ce qui est compté | Source de vérité |
|---|---|---|---|---|
| `CAP-PUB-LISTING` | STOCK | contexte vendeur (USER, PROVIDER, ORGANIZATION) | `Offer` avec `is_active=True` et `is_deleted=False` du contexte (= `count_active_offers`) | table `marketplace_offer` |
| `CAP-TEAM-MEMBER` | STOCK | ORGANIZATION seulement | `Membership` au statut `ACTIVE` de l'organisation, propriétaire compris | table `identity_membership` |
| `CAP-PROMO-CREDIT` | FLOW | tout contexte | crédits donnés par les droits actifs moins crédits utilisés, par droit | nouveau `PromotionCreditUse` |
| `CAP-ANALYTICS` | LEVEL | tout | hors ECA-03 (L1-14) | — |

Ne comptent pas : offres en pause, vendues, expirées, masquées par la modération, en corbeille ; invitations en attente.

## 3. Passerelle neutre (`apps/platform_core/quotas.py`)

```
register_limit_resolver(fn, *, upgrade=None)  # fn(holder_type, holder_id, capability) -> Limit | None
                                              # upgrade(holder_type, holder_id, capability, limit) -> bool, au refus seulement
Limit(limit: int | None, unlimited: bool, provisional: bool)
ensure_room(holder_type, holder_id, capability, *, used: int, adding: int = 1) -> None
has_room(holder_type, holder_id, capability, *, used: int, adding: int = 1) -> bool   # même calcul, sans lever
class EntitlementDenied(CodedAPIException)   # 403, code DENY_ENTITLEMENT, extra={'entitlement': {...}}
```

Précisions issues de la relecture de Q1 (le contrat de référence est la docstring de `platform_core/quotas.py`) : un seul résolveur (le remplacer lève `RuntimeError`) ; `used` et `adding` doivent être des entiers ; `has_room` sert au refus neutre de l'invité (`team_full`, Q3) ; `CAP-PROMO-CREDIT` ne passe pas par la passerelle (le résolveur renvoie `None`, Q4 lève `EntitlementDenied` lui-même) ; une opération qui passe coûte 3 requêtes (interrupteur, droits, lignes de limite), `upgrade_available` n'étant calculé qu'au refus.

- `payments.apps.PaymentsConfig.ready()` enregistre le résolveur `plans_services._resolve_limit`, qui lit `plans_services._limit_sources` (une seule capacité : droits effectifs et lignes de limite, socle gratuit compris) et non `get_effective_limits` (réservé au récapitulatif) : ni occupation, ni catalogue vendable. Une ligne de type compte mal saisie (ni limite ni « illimité ») d'un droit payé renvoie `Limit(limit=None)` (échec ouvert, jamais retour au socle gratuit) ; ligne absente ou mal saisie sont journalisées une fois par processus et par capacité, et signalées par `payments.W001`.
- `ensure_room` : si `EntitlementsSettings.enforce_quotas` est faux, pas de résolveur, capacité sans ligne, ou `unlimited` : retour. Sinon, si `used + adding > limit` : lève `EntitlementDenied`. Si `adding == 0` : retour immédiat.
- `used` est fourni par l'appelant, **sous son propre verrou** (jamais calculé par la passerelle).
- `upgrade_available` : vrai si au moins un plan vendable (`is_purchasable`) pour ce type de titulaire offre une limite supérieure ou illimitée pour la capacité. Calculé par le résolveur (payments), mis en cache 60 s comme `plans/`.
- Ne lit jamais d'autorisation : l'appelant a déjà passé `authorize_on` (ordre : garde du compte, rôle, éligibilité de l'objet, **quota**, écriture). Test d'ordre : un acteur sans permission reçoit `DENY_PERMISSION`, jamais `DENY_ENTITLEMENT`.

## 4. Points d'application et comportement à la limite

### 4.1 Offres actives (`marketplace/services.py`, tâche Q2)

Un helper privé `_ensure_listing_room(context_type, context_id, adding)` : sous `SellerQuotaLock`, `used = count_active_offers(type, id)`, puis `platform_core.quotas.ensure_room(..., 'CAP-PUB-LISTING', used=used, adding=adding)`.

Structure de chaque point : `atomic()` > `lock_row(SellerQuotaLock)` en première instruction > ré-autorisation (`authorize_on` / `authorize_offer`, déjà faite sous transaction) > `_ensure_listing_room` > écriture.

| Fonction | Accroît le compteur quand | `adding` |
|---|---|---|
| `create_offer` | toujours (offre créée active) | 1 |
| `renew_offer` | l'offre n'était pas active (`not offer.is_active`, ex. expirée) | 0 ou 1 |
| `unpause_offer` | statut `PAUSED` (et non échue) | 1 |
| `restore_from_trash` | l'offre restaurée est active (`offer.is_active`) | 1 ou 0 |
| `lift_moderation_hiding` | **exempt** (ADR 0012 D5) ; peut produire `used > limit` | — |
| `update_offer` | jamais : vérifier par test que `status` / `is_active` ne sont pas modifiables par PATCH (sinon contournement) | — |

Comportement à la limite : 403, `DENY_ENTITLEMENT`, aucune écriture, aucune offre créée ; la transaction est annulée. Le `detail` de l'API reste générique et sans chiffres (« La limite incluse dans votre formule est atteinte pour cette action. », ADR 0012 D7) ; c'est le front qui affiche « Votre formule inclut {limit} offres actives et vous en avez déjà {used}. » à partir du bloc `entitlement`.
Décroissements non bloqués : `pause_offer`, `mark_offer_sold`, `move_to_trash`, `delete_offer`, expiration cron, masquage par modération. Le vendeur libère une place en pausant ou en archivant : aucun `release` à écrire.

### 4.2 Membres d'équipe (`identity/organizations.py` et `invitations.py`, tâche Q3)

Point unique d'accroissement : `_activate_membership` (création et réactivation, appelée par `add_member`, `_accept_locked` pour un rôle sans confirmation, et la confirmation d'une invitation Administrateur). Les trois appelants tiennent déjà le verrou de l'organisation (`_lock_organization`) : **aucun nouveau verrou**.

- Dans `_activate_membership`, avant toute écriture : `ensure_room(ORGANIZATION, org.pk, 'CAP-TEAM-MEMBER', used=count_active_members(org.pk), adding=1)`. Nouveau `identity.services.count_active_members(organization_id)` (aussi source de `used` du récapitulatif).
- Un ancien membre réactivé compte comme un nouveau.
- Hors compteur : changement de rôle, transfert de propriété, départ, révocation, invitation envoyée.
- **Création d'une invitation** (`create_invitation`) : contrôle d'**information** précoce (`used >= limit` : refus 403 `DENY_ENTITLEMENT`, pour ne pas laisser un manager inviter dans le vide). Le contrôle qui fait foi reste à l'activation. Les invitations déjà en attente restent valables.
- **Acceptation par l'invité** : si l'organisation est pleine, refus avec `_Refusal('team_quota', ...)` donc invitation restée `PENDING` (elle redevient acceptable après un changement de plan ou un départ). Le message à l'invité est **neutre et sans chiffres** : 409, code `team_full`, « Cette équipe ne peut pas accueillir de nouveau membre pour le moment. Contactez l'organisation. » Audit `INVITATION_REFUSED reason=team_quota` (visible des managers).
- **Confirmation par un manager** (invitation Administrateur) et **ajout direct** (`add_member`, interne) : corps complet `DENY_ENTITLEMENT`.
- Aucun appel à `payments` depuis `identity` : seulement `platform_core.quotas` (le test d'introspection « aucune signature identity ne reçoit plan, prix ou droit » reste vrai).

### 4.3 Crédits de promotion (`payments/promotions_services.py`, tâche Q4)

Nouveau mode de financement d'une promotion : un crédit, au lieu d'un paiement.

- `create_promotion` accepte `funding` : `PAYMENT` (défaut, comportement actuel inchangé) ou `CREDIT`.
- `CREDIT` : dans la transaction sous `HolderLock` (déjà posé), après les contrôles existants (cible, doublon `promotion_already_open`) : calculer les crédits disponibles ; si insuffisants, `EntitlementDenied` (capacité `CAP-PROMO-CREDIT`, `limit` = crédits donnés, `used` = crédits utilisés) ; sinon créer `Promotion` directement `ACTIVE` (`starts_at = now`, `ends_at = now + duration_days`, `funding='CREDIT'`, `price_paid = 0`, pas de `payment_id`, pas de paiement) et une ligne `PromotionCreditUse` par droit imputé, dans la même transaction. Aucun appel au fournisseur. Règle 7 respectée : aucun paiement n'est déclaré réussi ; le droit a été payé à l'achat du plan, confirmé par signature.
- Idempotence : la clé `Idempotency-Key` existante ; un rejeu renvoie la promotion existante sans second crédit. `PromotionCreditUse.promotion` est une clé étrangère, avec unicité `(promotion, entitlement)`.
- Crédits disponibles = somme, sur les droits **effectifs** (`ACTIVE`, dans la période) du titulaire, de `limit_int(CAP-PROMO-CREDIT) - credits utilisés pour ce droit`. Le coût est réparti sur ces droits, celui qui expire le plus tôt d'abord : une ligne `PromotionCreditUse` par droit, avec le nombre de crédits pris (`amount`). **Les crédits non utilisés expirent avec le droit** (ADR 0009 D4) ; un renouvellement donne un nouveau lot.
- Un crédit utilisé n'est pas restitué si la promotion est suspendue par le personnel ou arrive à échéance ; il l'est si la promotion est annulée avant mise en ligne (cas non atteignable en V1 puisque l'activation est immédiate ; prévoir la méthode `release_credit(promotion)` utilisée par le personnel pour une erreur de la plateforme, journalisée).
- Remboursement total du plan (décision de l'utilisateur du 28/12/2026, ECA-03-R1, qui remplace « les promotions actives continuent ») : le droit passe `SUSPENDED`, les crédits restants disparaissent et les promotions non terminées ayant consommé au moins un crédit de ce droit passent `SUSPENDED`, motif `plan_refunded`, ou `plan_refunded_held` si le personnel les avait déjà suspendues (`on_plan_refunded`, appelé après la suspension du droit ; `PROMOTION_SUSPENDED` au journal). Le crédit consommé n'est pas rendu, y compris la part prise sur un autre droit (le personnel garde `release_credit` pour un droit encore actif). Aucune ne peut être reprise. Seules les `plan_refunded` libèrent leur cible ; les `plan_refunded_held` la bloquent toujours jusqu'à leur échéance, pour que la sanction ne se contourne pas par un rachat (décision du chef de projet). Le personnel ne peut pas saisir ces motifs système. Une confirmation de paiement traitée après le remboursement total n'active pas le droit : il naît `SUSPENDED`. De même, une promotion payée à l'unité et remboursée avant son activation passe `SUSPENDED` (`refunded`), sans période, non reprenable et sans bloquer sa cible (ECA-03-R2). Remboursement partiel : aucun effet. Les conditions de vente restent à valider par le juriste (LEG-PAY-05).
- `PromotionPackage.credit_cost` (entier, nul = formule non finançable par crédit) : nombre de crédits d'une formule, configurable au back-office (règle 11). Le prix en argent n'est pas modifié.

## 5. Baisse de plan, expiration, remboursement

Principe unique : **on ne supprime, ne masque et n'archive rien** (seule exception, décidée le 28/12/2026 : au remboursement total d'un plan, les promotions financées par ses crédits sont suspendues, sans être supprimées ; voir 4.3). `expire_entitlements` ne touche pas aux offres ni aux membres ; la limite effective retombe sur celle de Free au prochain calcul.

- `used > limit` : état `over_limit = true`. Création, réactivation, restauration et nouveaux membres refusés ; tout le reste (modifier, mettre en pause, supprimer, lire, recevoir des contacts) reste permis.
- Les offres déjà en ligne restent en ligne jusqu'à leur expiration naturelle ; **leur renouvellement** (`renew_offer` d'une offre expirée) est refusé si le quota est atteint (cohérent : c'est un accroissement). Le front l'explique avant le clic.
- Un seul message de rappel (bannière d'usage, voir section 8), jamais de compte à rebours ni de menace de suppression.

## 6. Concurrence

- Offres : `SellerQuotaLock` (nouveau, `lock_seq`), obtenu par `get_or_create` tolérant à `IntegrityError` (même schéma que `plans_services.holder_lock`, exécuté **avant** la transaction), puis `lock_row` première instruction de l'`atomic`. Deux créations simultanées sur la dernière place : la seconde attend le verrou, recompte et est refusée.
- Membres : verrou de l'organisation existant ; un acceptation et un `add_member` concurrents sont sérialisés par lui.
- Crédits : `HolderLock` existant, avec l'unicité `(promotion, entitlement)` de `PromotionCreditUse` comme ceinture.
- Tests de concurrence : N threads sur la dernière place, `TransactionTestCase` sur SQLite fichier ; un seul succès. À ajouter au registre de recette MySQL (`docs/suivi/RECETTE_MYSQL.md`).
- Aucun verrou n'est tenu pendant un appel externe.

## 7. Audit (règle 12)

Journal via `moderation.services.record_audit`, contexte = titulaire :

| Action | Quand | Détails (jamais de donnée personnelle) |
|---|---|---|
| `ENTITLEMENT_LIMIT_REACHED` | refus d'un accroissement | `capability=…; limit=…; used=…; operation=create_offer\|renew_offer\|…` ; écrit **hors** transaction annulée ; au plus une trace par (contexte, capacité) et par 10 minutes (cache) pour éviter l'inondation |
| `PROMOTION_CREDIT_USED` | crédit consommé (une entrée par droit imputé) | `promotion=<uuid>; entitlement=<uuid>; amount=<n>; remaining=<n>` |
| `PROMOTION_CREDIT_RELEASED` | restitution par le personnel | idem + `reason_code` |
| `SETTINGS_CHANGED` | bascule de `enforce_quotas` au back-office | écrit par `record_settings_change` (admin `EntitlementsSettingsAdmin`, mixin des réglages à ligne unique) : `entitlementssettings : enforce_quotas : True -> False` ; la création de la ligne au back-office écrit `SETTINGS_CREATED` avec ses valeurs initiales. Pas d'action dédiée : même trace que tout autre réglage |

Un refus de quota ne crée ni notification ni e-mail (pas de pression) : seule la réponse d'API et l'affichage d'interface informent.

## 8. Affichage côté front

Source : `GET /api/v1/entitlements/summary/` (champs enrichis, section 10). Ton neutre, aucun rouge, aucune urgence ; l'invite à changer de plan est un lien discret, jamais un blocage plein écran.

- **Jauge d'usage** (barre + « 7 sur 10 offres actives ») dans le tableau de bord vendeur, la page « Mes offres », la page Équipe de l'organisation, l'écran de promotion. Couleur neutre jusqu'à 100 % (aucune alarme à 80 %).
- **À la limite** : le bouton « Publier une offre » reste visible mais désactivé avec le texte : « Votre formule inclut 10 offres actives. Mettez une offre en pause ou archivez-en une pour en publier une nouvelle, ou consultez les formules. » Même principe pour « Inviter » (« Votre équipe a atteint le nombre de membres de sa formule. ») et « Utiliser un crédit ».
- **Au-dessus de la limite** (`over_limit`) : « Vous avez 12 offres actives pour 10 incluses. Vos offres restent en ligne ; il n'est simplement pas possible d'en ajouter. »
- **Lien vers les formules** seulement si `upgrade_available` et si l'utilisateur peut acheter (`scope = full`). Sinon : « Contactez l'Administrateur principal de l'organisation. » (la règle du client écarte « propriétaire » des textes affichés)
- **Réponse 403 `DENY_ENTITLEMENT`** reçue malgré la prévention (course, onglet périmé) : même texte, issu de `entitlement.capability`, `limit`, `used` ; rafraîchissement du récapitulatif ; jamais de message générique « accès refusé » (ce n'est pas une permission).
- **Invité qui accepte** une invitation vers une équipe pleine (`team_full`) : texte neutre sans chiffres.
- **Crédits** : « 2 crédits de promotion, valables jusqu'au 12 janvier » ; formule financée par crédit libellée « Sponsorisé » comme les autres (règle 5). Sélecteur de mode : « Payer » ou « Utiliser 1 crédit » (si `credit_cost` non nul).
- Retrait du message « quotas indicatifs » (`plans.provisional`) pour les capacités appliquées ; conservé tant que `provisional = true` en production (« valeurs provisoires »).
- Tous les textes en français via i18n (`fr.ts`), clés `quota.*`.

## 9. Modèles et migrations

| App | Migration | Contenu | Retour arrière |
|---|---|---|---|
| `marketplace` | `NNNN_seller_quota_lock` | `SellerQuotaLock(seller_context_type CharField(20), seller_context_id UUID, lock_seq PositiveInteger default 0)` + `UniqueConstraint(type, id)` (inconditionnelle) | `DeleteModel` |
| `payments` | `NNNN_entitlements_settings` | `EntitlementsSettings(SingletonSettingsModel)` : `enforce_quotas` Boolean défaut `True` | `DeleteModel` |
| `payments` | `NNNN_promotion_credits` | `PromotionPackage.credit_cost` PositiveSmallInteger nul ; `Promotion.funding` CharField(10) défaut `PAYMENT` ; `Promotion.currency` et `price_paid` acceptent 0 / vide pour `CREDIT` (à vérifier dans le modèle actuel) ; `PromotionCreditUse(entitlement FK, promotion FK, amount PositiveSmallInteger, released_at nul)` + unicité `(promotion, entitlement)` (une ligne par droit) + index `(entitlement, released_at)` | `RemoveField` / `DeleteModel`, réversible |
| `payments` | `NNNN_seed_credit_cost` (données) | `credit_cost = 1` pour les formules `is_demo` seulement | opération inverse : remettre à nul |

Aucune clé étrangère entre domaines (`seller_context_*` en UUID). Pas de migration de données sur les offres ni les membres. Appliquer sur une base SQLite vierge et sur la base de démonstration existante.

## 10. Contrat d'API

Aucune route nouvelle. Routes modifiées :

**Erreur de quota (toutes routes concernées)** : HTTP 403
```json
{"detail": "La limite incluse dans votre formule est atteinte pour cette action.",
 "code": "DENY_ENTITLEMENT",
 "entitlement": {"capability": "CAP-PUB-LISTING", "reason": "limit_reached",
                 "limit": 10, "used": 10, "upgrade_available": true}}
```
`reason` : `limit_reached` (seule valeur en V1 ; `not_granted` et `not_applicable` réservées). `limit` est `null` si illimité (jamais d'erreur dans ce cas). `capability` ∈ `CAP-PUB-LISTING`, `CAP-TEAM-MEMBER`, `CAP-PROMO-CREDIT`. Le texte `detail` est en français, **générique et sans chiffres** (décision de relecture de Q1, ADR 0012 D7) : le front fabrique son propre message depuis `capability`, `limit` et `used`. Le corps ne contient jamais de prix, de nom de plan ni de donnée personnelle.

**Routes qui peuvent renvoyer `DENY_ENTITLEMENT`** (aucun changement de requête) :
| Méthode et URL | Opération |
|---|---|
| `POST /api/v1/marketplace/posts/` | création (`CAP-PUB-LISTING`) |
| `POST /api/v1/marketplace/posts/<id>/renew/` | renouvellement d'une offre non active |
| `POST /api/v1/marketplace/posts/<id>/unpause/` | reprise après pause |
| `POST /api/v1/marketplace/posts/<id>/restore/` | restauration depuis la corbeille |
| `POST /api/v1/organizations/<id>/invitations/` | création d'invitation (information précoce) |
| `POST /api/v1/organizations/<id>/invitations/<id>/confirm/` | confirmation d'une invitation Administrateur |
| `POST /api/v1/promotions/` avec `funding: "CREDIT"` | crédit de promotion |

(Les chemins exacts sont à reprendre de `marketplace/urls.py`, `identity/urls.py` et `payments/urls_promotions.py` ; la tâche ne crée aucune route.)

**Refus neutre de l'invité** : `POST /api/v1/organizations/invitations/accept/` (route actuelle d'acceptation) : 409 `{"detail": "Cette équipe ne peut pas accueillir de nouveau membre pour le moment. Contactez l'organisation.", "code": "team_full"}`. L'invitation reste valide.

**`POST /api/v1/promotions/`** : nouveau champ optionnel `funding` (`"PAYMENT"` par défaut, `"CREDIT"`). Avec `CREDIT` : `method`, `msisdn` ignorés ; `Idempotency-Key` toujours requise ; réponse 201 (ou 200 en rejeu) avec la promotion au statut `ACTIVE`, `funding: "CREDIT"`, `payment: null`, `price_paid: "0.00"`. Erreur supplémentaire : 409 `package_not_creditable` (formule sans `credit_cost`).

**`GET /api/v1/promotions/packages/`** : chaque formule reçoit `credit_cost` (entier ou `null`).

**`GET /api/v1/entitlements/summary/`** : champs ajoutés à chaque élément de `capabilities` :
| Champ | Type | Sens |
|---|---|---|
| `used` | entier ou null | maintenant renseigné aussi pour `CAP-TEAM-MEMBER` (membres actifs) et `CAP-PROMO-CREDIT` (crédits utilisés dans la période) |
| `remaining` | entier ou null | `max(limit - used, 0)` |
| `over_limit` | booléen | déjà présent ; `used > limit` |
| `ui_state` | `FREE` \| `INCLUDED` \| `LIMIT_REACHED` | déjà présent |
| `upgrade_available` | booléen | déjà présent ; devient exact (plan vendable plus généreux ; catalogue mis en cache 60 s) |
| `resets_at` | date-heure ou null | échéance du droit qui porte la limite (crédits) ; **`null` dans la vue limitée** (`scope = limited`, sans `billing.view`) : l'échéance d'un droit est une donnée de facturation (décision du chef de projet, relecture de Q1) |
| `enforced` | booléen | vrai seulement pour une capacité de type compte (`COUNT`) ; faux si `enforce_quotas` est désactivé (le front n'affiche alors ni blocage ni jauge d'alerte) |

Les champs `limit`, `unlimited`, `provisional`, `scope` restent inchangés (pas de rupture).

## 11. Tests à écrire

Backend (ajouts, `payments`, `marketplace`, `identity`, `platform_core`) :
1. Passerelle : sous limite, à la limite, illimité, `adding=0`, `enforce_quotas` faux, sans résolveur, capacité sans ligne ; corps d'erreur exact ; `upgrade_available` vrai/faux.
2. Offres : création refusée à la limite et aucune ligne créée ; renouvellement d'une offre expirée refusé à la limite, d'une offre déjà active accepté ; reprise après pause refusée ; restauration refusée ; pause, vente, corbeille, suppression libèrent une place ; levée de masquage exempte ; PATCH ne peut pas changer `status` / `is_active`.
3. Contextes : le quota d'une organisation n'est pas celui du compte personnel ; un plan acheté par l'organisation ne profite pas aux autres contextes.
4. Plans : achat confirmé relève la limite aussitôt ; expiration (`expire_entitlements`) la fait retomber sans rien supprimer ; remboursement total suspend le droit et la limite retombe ; `over_limit` vrai ; modification et suppression restent permises.
5. Équipe : `add_member`, acceptation, confirmation, réactivation refusés à la limite ; refus de l'invité neutre (`team_full`, aucun chiffre, invitation toujours `PENDING`, ré-acceptable après hausse de limite) ; manager reçoit `DENY_ENTITLEMENT` ; création d'invitation refusée à la limite ; invitations en attente ne comptent pas.
6. Crédits : consommation, solde, expiration avec le droit, imputation sur le droit le plus proche de l'échéance, rejeu idempotent sans second crédit, crédit insuffisant, `package_not_creditable`, remboursement du plan, promotion active inchangée après expiration du droit.
7. Ordre : un acteur sans permission reçoit `DENY_PERMISSION` (pas `DENY_ENTITLEMENT`) ; compte restreint ou contexte suspendu : code existant prioritaire.
8. Concurrence (`TransactionTestCase`, SQLite fichier) : N créations simultanées sur la dernière place d'offre ; N acceptations sur la dernière place d'équipe ; N utilisations du dernier crédit.
9. Audit : `ENTITLEMENT_LIMIT_REACHED` écrit (une fois par fenêtre), `PROMOTION_CREDIT_USED`, aucune donnée personnelle dans `details`.
10. Frontières : `marketplace` et `identity` n'importent pas `payments` ; `ensure_room` ne reçoit ni prix ni plan ; les valeurs `IdentitySettings` et `MarketplaceSettings` sont identiques avec et sans plan (ADR 0009 §6).
11. Régression : `python manage.py test apps` en entier. **Attention** : la migration sème Free = 10 offres / 3 membres ; des tests ou `seed_demo` qui créent plus de 10 offres pour un même vendeur vont échouer. Corriger ces tests par une fabrique qui insère directement (`Offer.objects.create`) ou en désactivant `enforce_quotas` dans le test ; `seed_demo` doit acheter un plan ou désactiver l'interrupteur pour ses gros vendeurs de démonstration.
12. Migrations : `makemigrations --check`, application sur base vierge, retour arrière de chaque migration.

Frontend (vitest) : jauge et textes à la limite, au-dessus de la limite, illimité, `enforced=false` ; réaction à un 403 `DENY_ENTITLEMENT` ; lien vers les formules masqué sans `scope=full` ; `team_full` neutre ; sélecteur Payer / Utiliser un crédit.

## 12. Questions pour le client (avec recommandation)

| # | Question | Recommandation |
|---|---|---|
| Q1 | Valeurs des quotas du plan gratuit et des 4 plans (offres, membres, crédits) : Q-CLI9/10 toujours ouvertes. | Garder les valeurs de démonstration appliquées en développement ; **ne pas mettre en production** avant validation écrite. Contrôle Django d'avertissement en production tant que `provisional`. |
| Q2 | Que compte-t-on dans « offres actives » ? | Seulement les offres de la marketplace visibles (actives, non expirées, hors corbeille) ; pas les événements, emplois, appels d'offres ni campagnes. Ces modules ne sont pas limités par plan en V1. |
| Q3 | Le propriétaire compte-t-il dans les membres d'équipe ? | Oui (il occupe un siège). Les invitations en attente ne comptent pas. |
| Q4 | Quota par contexte ou par compte ? | Par contexte (cohérent avec les règles 1 et 2) ; le plafond anti-abus de 10 organisations par compte limite le contournement. |
| Q5 | Crédits de promotion : combien par période, que couvrent-ils, reportables ? | Un crédit = une promotion d'une formule marquée `credit_cost`, valable la période du plan, **non reportable** ni remboursable (ADR 0009 D4). Cela évite tout équivalent portefeuille (règle 9). |
| Q6 | Plan expiré avec plus d'offres que le gratuit : délai de grâce ? | Aucune suppression ni masquage ; blocage des seules créations. `grace_days` reste 0 (ADR 0009 D12) ; à revoir si le client veut un rappel avant expiration (`remind_entitlement_renewals`, hors ECA-03). |
| Q7 | Une offre levée de masquage de modération au-dessus du quota ? | Exemptée (le vendeur n'est pas fautif). |
| Q8 | Statut HTTP 403 pour un quota | Conservé par cohérence avec l'ADR 0009, mais **code distinct** `DENY_ENTITLEMENT` (jamais traité comme une permission par le front). Alternative : 409. Décision interne, pas besoin du client. |

## 13. Découpage en tâches et ordre

| ID | Agent | Contenu | Dépend de |
|---|---|---|---|
| ECA-03-Q1 | dev-backend | `platform_core/quotas.py` (passerelle, `EntitlementDenied`), `EntitlementsSettings` (+ admin, migration), résolveur enregistré dans `PaymentsConfig.ready()` (`plans_services`), `used` pour `CAP-TEAM-MEMBER` via `identity.services.count_active_members`, champs `resets_at` / `enforced` du récapitulatif, contrôle Django « limite provisoire en production », tests 1, 7, 10 | — |
| ECA-03-Q2 | dev-backend | Offres : `SellerQuotaLock` + migration, branchement de `create_offer`, `renew_offer`, `unpause_offer`, `restore_from_trash`, audit ; tests 2, 3, 8 (offres), 9 ; correction des tests existants et de `seed_demo` | Q1 |
| ECA-03-Q3 | dev-backend | Équipe : `_activate_membership`, création et confirmation d'invitation, `team_full` neutre, audit ; tests 5, 8 (équipe) | Q1 |
| ECA-03-Q4 | dev-paiements | Crédits : `PromotionCreditUse`, `credit_cost`, `funding='CREDIT'`, `create_promotion`, solde et expiration, `release_credit`, données `seed_credit_cost` ; tests 4 et 6, 8 (crédits) | Q1 |
| ECA-03-F1 | dev-frontend | Jauge (`QuotaGauge`), textes `quota.*` en i18n, désactivation des boutons, gestion de l'erreur `DENY_ENTITLEMENT` et `team_full`, sélecteur Payer / Crédit, retrait du message « indicatifs » ; types TypeScript ; tests | contrat figé (section 10) ; peut démarrer en parallèle de Q2-Q4 sur réponses simulées |
| ECA-03-R | relecteur-code, auditeur-securite | Relecture ; audit : ordre permission puis quota, absence de fuite du plan à l'invité, contournement par multiples contextes, inondation du journal | Q2-Q4 |
| ECA-03-T | qa-testeur | Recette des critères d'acceptation, concurrence, scénarios de baisse de plan | R, F1 |

Ordre : **Q1** puis **Q2 ∥ Q3 ∥ Q4 ∥ F1** (modules d'écriture distincts : `marketplace`, `identity`, `payments`, `frontend`) ; puis relecture et audit ; puis recette. Q2 et Q3 modifient chacun un module différent : parallélisables sans conflit. Q1 et Q4 touchent `payments` : Q4 après Q1, jamais en même temps.

## 14. Risques

1. **Tests et démonstration cassés par les limites semées** (Free = 10 / 3) : tests qui créent beaucoup d'offres, `seed_demo`. Prévoir leur correction dans Q2/Q3 (section 11, point 11).
2. **Valeurs provisoires appliquées** : tant que Q-CLI10 est ouverte, un vendeur réel serait bridé par des chiffres de démonstration. Mitigation : interrupteur `enforce_quotas` et contrôle de production (D6).
3. **Contournement par multiples contextes** (plusieurs prestataires ou organisations) : accepté, borné par `max_organizations_per_account` ; question Q4.
4. **PATCH d'offre** pouvant modifier `status` / `is_active` : à vérifier par test (section 4.1) ; sinon le quota se contourne.
5. **Écarts d'usage** (offre active mais échue avant passage du cron d'expiration) : elle est comptée tant que `is_active` est vrai ; conséquence mineure, cron d'expiration existant.
6. **Cohérence de l'ADR 0009** : l'ADR décrit `consume` / `release` / `QuotaCounter` ; ce plan les abandonne (ADR 0012) ; l'ADR 0009 doit recevoir une note de renvoi lors de la clôture.
7. **Promotion par crédit sans paiement** : s'écarte du flux « ACTIVE seulement après `payment_succeeded` » ; justifié par le fait que le crédit provient d'un plan payé et confirmé ; à faire valider par l'auditeur-securite.
8. **Coût de requête** : un `COUNT` et un calcul de limite par accroissement ; acceptable ; limiter les appels au récapitulatif côté front (React Query, cache court).
