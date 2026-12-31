# Plan ECA-08 — Promotions : nouvelles cibles, ciblage par commune, 24 h et 3 jours, crédits

Réf. : CDC v1.2 §3.5 (PRM-001), doc05 §10 ; règles 2, 4, 5, 6, 7, 8, 9, 11, 12 ; ADR 0001, 0003, 0009, 0012.
Document de plan seulement : aucun code n'est modifié.

## 1. Existant (vérifié dans le code)

| Sujet | État | Reste à faire |
|---|---|---|
| Cibles | `OFFER`, `ORGANIZATION` (`Promotion.target_type`, `CharField(15)`) | `EVENT`, `CAMPAIGN`, `JOB` |
| Ciblage | `city_id`, `category_id` (catalogue des offres) | `commune_id` |
| Durées | `PromotionPackage.duration_days` ; semis : 7 et 30 jours (démo) | 1 et 3 jours : **données seulement** (24 h = `timedelta(days=1)`) |
| Crédits | **Déjà consommés** depuis ECA-03 Q4 (`funding=CREDIT`, `PromotionCreditUse`, sélecteur côté front) | Rien à construire ; à tester sur les nouvelles cibles. La ligne ECA-08 du backlog est périmée sur ce point |
| Diffusion | `sponsored_slots` contrôle que la cible est publique ; seule la page Marketplace affiche des emplacements | Listes événements, emplois, campagnes |
| Activation | `on_payment_succeeded` ne revérifie pas la cible | Refuser une cible terminée (§4.3) |
| Statistiques | `visibility/reporting.py` traite toute cible non `OFFER` comme une organisation | Corriger avant d'ouvrir une nouvelle cible |

**Prérequis** : ECA-CAP (droits `job.*`, `campaign.*`) doit être sur `main`. Au moment du plan, il n'est que sur
`integ/ECA-CAP` ; `main` est à `572b71e`.

## 2. Frontières de modules

`payments` ne lit les cibles que par les `services.py` de `events`, `campaigns`, `jobs`. Aucune clé étrangère, aucune
écriture dans un autre domaine.

Type partagé, `apps/common/promotion_targets.py` (dev-A) :

```python
@dataclass(frozen=True)
class PromotionTargetInfo:
    id: uuid.UUID
    owner_context_type: str      # PROVIDER ou ORGANIZATION
    owner_context_id: uuid.UUID
    title: str
    image_url: str | None
    city_id: uuid.UUID | None
    commune_id: uuid.UUID | None
    category_id: uuid.UUID | None  # référentiel propre au domaine (événements)
    date: datetime | None          # début (événement), échéance (emploi), fin (campagne)
    is_promotable: bool            # public et ouvert maintenant
    is_ended: bool                 # terminé sans retour possible
```

Dans chaque domaine (dev-B) : `get_promotion_targets(ids) -> dict[uuid, PromotionTargetInfo]`, par lot, nombre de
requêtes constant. Un identifiant inconnu est absent du résultat.

| Cible | `is_promotable` | `is_ended` | Droit exigé à l'achat (en plus de la facturation) |
|---|---|---|---|
| `EVENT` | dans `public_queryset()` et `ends_at > now` (exclut corbeille, brouillon, annulé, et les futurs événements privés d'ECA-06) | annulé ou `ends_at <= now` | `event.edit` |
| `CAMPAIGN` | `ACTIVE`, `ends_at > now`, dons non mis en pause, organisation publique | `CLOSED` ou `ends_at <= now` | `campaign.edit` |
| `JOB` | `jobs.presenters.is_offer_open` et organisation publique | supprimée | `job.edit` |

Registre `payments/promotion_targets.py` : par type, la fonction de lecture, le droit, la surface, l'interrupteur
(`platform_core.features` : `events`, `jobs`, `campaigns`) et la prise en charge de la catégorie.

## 3. Modèle et migrations (`payments`, dernier numéro : 0007)

- `0008_promotion_commune` : `Promotion.commune_id = UUIDField(null=True, blank=True)`. Pas d'index nouveau (le filtre
  reste porté par `status, ends_at`). `MinValueValidator(1)` sur `duration_days`.
- `0009_seed_short_packages` : `BOOST_24H_DEMO` (1 jour) et `BOOST_3_DEMO` (3 jours), `is_demo=True`,
  `credit_cost=1`, prix fictifs USD et CDF. Retour arrière : supprime les formules jamais utilisées, désactive les autres.
- `0010_campaign_promotion_switch` : `PromotionsSettings.campaign_promotions_enabled = BooleanField(default=False)`,
  à inscrire parmi les bascules sensibles (`common/singletons.py`).

Aucune migration de données sur les promotions existantes. `commune_id` entre dans l'unicité « une promotion ouverte
par cible et ciblage » (contrôle en service, sous `HolderLock`) et dans la comparaison de rejeu d'`Idempotency-Key`.

## 4. Règles de service

### 4.1 Achat

1. `ensure_billing(ctx, 'purchase')`, puis propriété de la cible (sinon 404), puis droit, puis `is_promotable`.
2. `EVENT`, `CAMPAIGN`, `JOB` : `category_id` refusé en V1 (le référentiel est celui des offres).
3. Ciblage : `commune_id` impose sa ville (déduite si `city_id` est absent ; 400 si elle diffère).
4. Crédit : chemin inchangé ; la cible est déjà revérifiée sous le verrou.

### 4.2 Diffusion

- Surfaces : `marketplace` (offres, organisations), `events`, `jobs`, `campaigns`. Une cible n'apparaît que sur la
  sienne.
- Un emplacement n'est servi que si le ciblage correspond **et** si la cible correspond aux filtres consultés (ville,
  commune, catégorie d'événement).
- Commune : une promotion ciblée sur une commune n'est servie que si la consultation porte sur cette commune (Q1).
- Règle 5 inchangée : liste séparée, libellée « Sponsorisé », au plus 1 sur N, ordre organique intact.
- Interrupteur coupé ou `campaign_promotions_enabled=False` : aucun emplacement de ce type.

### 4.3 Fin de diffusion quand la cible disparaît

Deux niveaux.

- **Indisponibilité temporaire** (corbeille, suspension, organisation masquée, offre d'emploi fermée puis rouvrable,
  dons en pause) : aucun changement d'état ; le contrôle à la diffusion masque. La période n'est pas prolongée.
- **Fin définitive** : événement de domaine ; la promotion `ACTIVE` passe `SUSPENDED`, motif `target_ended`, non
  reprenable. Ni remboursement ni restitution automatiques (règles 8 et 9) ; le personnel peut rendre le crédit
  (`release_credit`) ou traiter un remboursement.

| Événement | Émetteur | Charge utile | État |
|---|---|---|---|
| `events.event_cancelled` | `events.cancel` | `event_id` | existe |
| `events.event_removed` | `_erase` (purge de la corbeille, suppression immédiate) | `event_id`, `trashed_at` | ECA-08-P |
| `campaigns.campaign_closed` | `_close_locked` (ONG, personnel, échéance) | `campaign_id` | nouveau |
| `jobs.offer_removed` | `delete_offer` | `offer_id` | nouveau |

Pour `events.event_removed`, la fin est datée de la mise en corbeille (`trashed_at`), non de la purge.

Abonnés dans `payments/events.py`, idempotents, sous `HolderLock`. Les deux nouveaux types sont déclarés dans
`platform_core/catalog.py` dans la même livraison que l'émetteur et l'abonné. Une date passée (événement, échéance,
campagne) n'a pas besoin d'événement : le contrôle à la diffusion suffit.

- **Paiement confirmé sur une cible `is_ended`** : promotion `SUSPENDED`, motif `target_unavailable`, sans période, et
  `payment_services.flag_unserved(payment)` (remboursement à approuver). Modèle : le cas `refunded` d'ECA-03-R2.
- `target_ended` et `target_unavailable` rejoignent `RESERVED_REASONS`. `reinstate_promotion` les refuse
  (`promotion_not_reinstatable`).

Audit : `PROMOTION_SUSPENDED` avec `reason=...` (règle 12). Les promotions d'offres et d'organisations gardent leur
comportement actuel.

## 5. Contrat d'API

Aucune nouvelle version ; ajouts seulement.

### `GET /api/v1/promotions/packages/`
Inchangé ; renvoie en plus les formules `duration_days: 1` et `3`. Le front affiche « 24 heures » pour 1.

### `GET /api/v1/promotions/targets/<type>/<uuid>/` (nouveau)
`type` : `offer|organization|event|campaign|job`. Permission : celle de l'achat, sur le contexte actif.

```json
{"type": "EVENT", "id": "uuid", "title": "…", "city_id": "uuid|null", "commune_id": "uuid|null",
 "date": "2027-01-10T18:00:00Z", "promotable": true, "allows_category": false}
```
404 cible inconnue ou d'un autre contexte ; 403 `DENY_PERMISSION` ; 409 `target_type_disabled`.

### `POST /api/v1/promotions/` (`Idempotency-Key` obligatoire)

```json
{"target_type": "EVENT", "target_id": "uuid", "package_code": "BOOST_24H_DEMO", "currency": "USD",
 "city_id": "uuid|null", "commune_id": "uuid|null", "category_id": null,
 "funding": "PAYMENT", "payment": {"method": "…", "msisdn": "…"}}
```
Réponse 201 (200 en rejeu) : objet actuel, avec `commune_id` en plus ; `target.type` peut valoir les trois nouveaux
types. `GET` liste et détail : même ajout.

| Code HTTP | `code` | Cas |
|---|---|---|
| 400 | `invalid` | `target_type`, `commune_id` (inconnue, hors de la ville), `category_id` sur une cible qui ne l'accepte pas (erreur par champ) |
| 404 | (introuvable) | cible inconnue ou d'un autre contexte |
| 409 | `target_not_promotable` | cible non publique ou terminée |
| 409 | `target_type_disabled` (nouveau) | interrupteur coupé ou campagnes non ouvertes à la promotion |
| 409 | `promotion_already_open` | même cible et même ciblage (avec `promotion_id`) |

Les autres erreurs (`package_*`, `payments_disabled`, `DENY_ENTITLEMENT`, `DENY_PERMISSION`) sont inchangées.

### `GET /api/v1/promotions/sponsored/`
Paramètres : `surface=marketplace|events|jobs|campaigns` (défaut `marketplace`, comportement actuel), `city`,
`commune`, `category` (UUID sur `marketplace`, slug sur `events`, ignoré ailleurs), `limit`, `exclude`. Surface ou
filtre illisible : `results: []`.

```json
{"label": "Sponsorisé", "every_n": 5, "results": [
  {"sponsored": true, "label": "Sponsorisé", "promotion_id": "uuid", "target_type": "EVENT", "target_id": "uuid",
   "title": "…", "image_url": "…", "seller": {"type": "ORGANIZATION", "id": "uuid"},
   "date": "2027-01-10T18:00:00Z", "tracking_token": "…"}]}
```
Offres et organisations : forme actuelle inchangée (`name` pour une organisation). Emploi : image = logo de
l'organisation.

## 6. Tranches livrables

| Tranche | Contenu | Agents | Dépend de |
|---|---|---|---|
| **S1** Durées | `0009` (ou `0008` si livrée avant S2), libellé « 24 heures », tests paiement et crédit, expiration | dev-paiements, dev-frontend | rien |
| **S2** Commune | `commune_id`, règle de diffusion, `commune` sur `sponsored/`, sélecteur sur Promouvoir, **filtre commune sur Marketplace** (absent aujourd'hui) | dev-paiements, dev-frontend (dev-A) | Q1 |
| **S3** Événements, serveur | type partagé, registre, `events.get_promotion_targets`, `surface`, `targets/`, activation, abonné d'annulation, correction de `visibility/reporting.py` (nom et activité de la cible, via `payments.services`, pas d'import d'`events` par `visibility`) | dev-backend (dev-B : lecture), dev-paiements | ECA-CAP |
| **S3-F** Événements, écrans | `Promote` (route `/promote/event/:id`), carte sponsorisée sur `/events`, bouton « Promouvoir » dans la gestion, statut et motifs en i18n | dev-frontend (A : Promouvoir, types ; B : pages) | S3 |
| **S4** Emplois | `jobs.get_promotion_targets`, `jobs.offer_removed`, écrans | dev-backend, dev-paiements, dev-frontend | S3 |
| **S5** Campagnes | `0010`, `campaigns.get_promotion_targets`, `campaigns.campaign_closed`, écrans | dev-backend, dev-paiements, dev-frontend | S3, Q3 pour l'ouverture |

Parallèle possible : S1 et S2 entre eux (se partager les numéros de migration) ; S4 et S5 après S3 ; S3 et S3-F une
fois le §5 figé. Chaque tranche : relecture, audit (paiement, permissions) à partir de S2, recette.

**Répartition** (`REPARTITION.md` §6) : `events`, `campaigns`, `jobs` sont à dev-B. Demande à déposer dans
`docs/suivi/message.md` : les trois fonctions de lecture, les deux émissions et les boutons et listes de ses pages.

**Tests à prévoir** : cible d'un autre contexte (404) ; droit retiré (`PUBLICATION_BLOCK`, rôle Analyste) ; cible
devenue indisponible entre achat et confirmation ; rejeu des abonnés ; désordre annulation puis confirmation ; aucune
apparition hors ciblage ou hors surface ; ordre organique inchangé ; crédit sur chaque nouveau type ; frontières
(`common/tests.py`) ; nombre de requêtes constant sur `sponsored/`.

## 7. Risques

1. **Promotion payée jamais affichée** : `merge_sponsored` n'insère rien avant N résultats organiques (5). Les listes
   d'événements, d'emplois et surtout de campagnes seront souvent plus courtes (Q2). À trancher avant d'ouvrir S3-F.
2. **Cohérence du ciblage** (préexistant) : sans filtre, une promotion ciblée par ville ou catégorie est montrée à
   tous ; la catégorie propre d'une offre n'est pas comparée à la catégorie consultée ; la recherche textuelle est
   ignorée. Le critère « n'apparaît jamais hors de son ciblage » (CDC, recette) n'est pas pleinement tenu (Q1).
3. **Sanctions** (préexistant, ECA-03-S3) : une organisation sous `PUBLICATION_BLOCK` peut encore se promouvoir
   (`org.edit_profile`) et, selon ECA-CAP, une campagne (`campaign.edit` n'est pas retiré par cette mesure). À régler
   avec ECA-03-S3 avant S5.
4. **Pas de modération** des événements, emplois et campagnes : seule la suspension de la promotion par le personnel
   existe (ECA-09-E, MOD-EVT).
5. Période vendue plus longue que la vie de la cible : l'écran doit afficher la date de fin de la cible et avertir (Q4).
6. Prix de démonstration : `is_demo` les exclut de la production ; les vrais prix restent à fixer.

## 8. Questions au client

| N° | Question | Recommandation |
|---|---|---|
| Q-ECA-08-1 | Un visiteur sans filtre voit-il une promotion ciblée ? | Commune : non (strict). Ville et catégorie : garder l'affichage actuel en V1 et l'écrire dans les conditions de vente. À confirmer : sous cette règle, une promotion par commune ne touche que les visiteurs qui filtrent par commune |
| Q-ECA-08-2 | Liste de moins de 5 résultats : affiche-t-on la promotion ? | Oui, un seul emplacement en fin de liste dès 1 résultat : la place payée est servie, l'ordre organique reste intact. Cela déroge à « 1 sur 5 au maximum » : accord écrit nécessaire. Sinon garder la règle et le dire à l'achat |
| Q-ECA-08-3 | Peut-on promouvoir une campagne de dons avant la revue « ONG vérifiée » (ECA-01) ? | Non : livrer le code, interrupteur coupé jusqu'à ECA-01 |
| Q-ECA-08-4 | Événement annulé, campagne close, emploi supprimé : remboursement ou crédit rendu ? | Pas d'automatisme ; décision du personnel au cas par cas, à inscrire dans les conditions de vente (juriste, LEG-PAY-05) |
| Q-ECA-08-5 | Prix des formules 24 h et 3 jours ; coût en crédits selon la durée ? | Prix au back-office ; 1 crédit pour 24 h, 3 et 7 jours, 3 crédits pour 30 jours (réglage, aucun code) |
| Q-ECA-08-6 | Le profil d'un prestataire individuel doit-il être promouvable ? Emplacements sur l'accueil (« en haut du fil ») ? | Hors ECA-08 : deux lignes de backlog distinctes |

Aucune question ne bloque S1. Q1 bloque S2, Q2 bloque les écrans de S3 à S5, Q3 bloque l'ouverture des campagnes.

## Décisions (28/12/2026)

- Q2 et Q3 : recommandations acceptées par l’utilisateur (emplacement « Sponsorisé » en fin de liste de moins de 5 résultats ; promotion des campagnes livrée coupée tant que « ONG vérifiée » n’existe pas). Q2 déroge au « 1 sur 5 » du CDC : à reporter au CDC.
- Q1, Q4, Q5 : recommandations du plan appliquées par le chef de projet (choix réversibles, signalés à l’utilisateur).
