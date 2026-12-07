# Contrat d'API — DEMO-C / L1-13 : promotions « Sponsorisé »

- **Date :** 07/12/2026 · **Statut :** conforme au code livré (en attente de relecture et d'audit)
- **Préfixe :** `PRM = /api/v1/promotions/`. Conventions (idempotence, montants, erreurs, pagination, objet `Payment`) : `docs/specs/L1-11-L1-12-contrat-api.md` §0.

## 0. Règles d'affichage

- Un emplacement sponsorisé affiche **toujours** le libellé « Sponsorisé » (champ `label`).
- Les emplacements sont une liste **séparée** : ils ne réordonnent, ne remplacent et ne notent jamais un résultat organique. Au plus **1 emplacement après chaque bloc de `every_n` (5) résultats organiques**, aucun avant le premier bloc complet.
- Le champ `is_sponsored` des offres de la marketplace reste `false` : il ne sert pas à ces emplacements.

## 1. `GET PRM packages/` (public, cache 60 s)

```json
{"count": 2, "next": null, "previous": null, "results": [
 {"code": "BOOST_7_DEMO", "name": "Boost 7 jours (démo)", "description": "…", "duration_days": 7, "is_demo": true,
  "prices": [{"currency": "CDF", "amount": "8500.00"}, {"currency": "USD", "amount": "3.00"}],
  "purchasable_currencies": ["CDF", "USD"]}]}
```

Semis : `BOOST_7_DEMO` (3.00 USD / 8500.00 CDF), `BOOST_30_DEMO` (10.00 USD / 28000.00 CDF). Prix de démonstration, modifiables dans le back-office, masqués en production.

## 2. `POST PRM` (acheter ; `Idempotency-Key` ; 30/h partagés avec les plans)

```json
{"target_type": "OFFER", "target_id": "<uuid>", "package_code": "BOOST_7_DEMO", "currency": "USD",
 "city_id": null, "category_id": null,
 "payment": {"method": "MPESA", "msisdn": "+243810000001"}}
```

- `target_type` : `OFFER` (offre publique du **contexte actif**) ou `ORGANIZATION` (`target_id` = identifiant de l'organisation du contexte actif).
- `city_id`, `category_id` : facultatifs (`null` ou absents = toutes).
- Droit : propriétaire de l'organisation (ou titulaire du contexte personnel/prestataire).

Réponse `201` (rejeu `200`) : `Promotion`.

```json
{"id": "<uuid>", "status": "PENDING_PAYMENT", "status_reason": "",
 "target": {"type": "OFFER", "id": "<uuid>"},
 "package": {"code": "BOOST_7_DEMO", "name": "Boost 7 jours (démo)", "duration_days": 7},
 "currency": "USD", "price_paid": "3.00", "city_id": null, "category_id": null,
 "starts_at": null, "ends_at": null, "created_at": "…",
 "payment": {"…": "objet Payment"}}
```

| `status` | Sens |
|---|---|
| `PENDING_PAYMENT` | en attente de la confirmation signée du fournisseur : non diffusée |
| `ACTIVE` | diffusée de `starts_at` à `ends_at` |
| `SUSPENDED` | suspendue (`status_reason` : code du personnel, ou `refunded`) |
| `EXPIRED` | `period_elapsed` |
| `CANCELLED` | `payment_closed` (échec, expiration) ou `no_payment` |

La suspension ne prolonge pas la période.

| HTTP | `code` | Cas |
|---|---|---|
| 400 | `idempotency_key_required`, `amount_not_accepted`, erreurs de champ (`target_type`, `target_id`, `package_code`, `currency`, `city_id`, `category_id`, `payment`) | |
| 403 | `DENY_*` | rôle insuffisant |
| 404 | `not_found` | cible d'un autre contexte ou inconnue |
| 404 | `package_not_found` | |
| 409 | `package_not_purchasable` | |
| 409 | `target_not_promotable` | offre en pause, vendue, expirée, masquée ; organisation non publique |
| 409 | `promotion_already_open` | même cible et même ciblage ; corps avec `promotion_id` |
| 409 | `idempotency_conflict` | |
| 503 | `payments_disabled` | |

## 3. `GET PRM` et `GET PRM <uuid>/` (propriétaire ou administrateur)

Liste paginée des promotions du contexte actif (filtre `status`) ; détail par objet (`404` pour un tiers). Interroger le détail toutes les 3 s tant que `status = "PENDING_PAYMENT"` et `payment.is_final` faux.

## 4. `GET PRM sponsored/` (public, `no-store`)

Paramètres facultatifs : `city` (uuid), `category` (uuid), `limit` (1 à 20), `exclude` (identifiants de cibles déjà dans la page organique, séparés par des virgules). Un `city` ou `category` illisible donne une liste vide.

```json
{"label": "Sponsorisé", "every_n": 5, "results": [
 {"sponsored": true, "label": "Sponsorisé", "promotion_id": "<uuid>", "target_type": "OFFER", "target_id": "<uuid>",
  "title": "…", "image_url": "/media/…", "seller": {"type": "USER", "id": "<uuid>"}},
 {"sponsored": true, "label": "Sponsorisé", "promotion_id": "<uuid>", "target_type": "ORGANIZATION", "target_id": "<uuid>",
  "name": "…", "image_url": null}]}
```

- Au plus 4 emplacements par appel (réglage `max_sponsored_per_page`), ordre aléatoire équitable, une cible une seule fois.
- Avec `city` : promotions de cette ville ou sans ville ; sans `city` : toutes. Même règle pour `category` (pas d'héritage des sous-catégories).
- Une cible devenue non publique n'est jamais servie.
- Pour une offre, le front charge le détail (prix, etc.) par `GET /api/v1/marketplace/posts/<target_id>/` si besoin.

### Intercalage côté front

```ts
const out = [];
organic.forEach((item, i) => {
  out.push(item);
  if ((i + 1) % everyN === 0 && sponsored.length) out.push(sponsored.shift()); // carte libellée « Sponsorisé »
});
```

### Intégration côté serveur (si `marketplace` préfère intégrer)

Dans une **vue** uniquement (pas dans `marketplace.services` : cycle d'import) :

```python
from apps.payments import promotions_services
slots = promotions_services.sponsored_slots(city_id=..., category_id=..., limit=..., exclude_ids=[...])
items = promotions_services.merge_sponsored(organic_items, slots)  # ordre organique inchangé
```

## 5. Personnel (modération)

Permission Django `payments.change_promotion` (sinon `403 DENY_PERMISSION`). Journalisé dans `AuditLog`.

| Route | Effet |
|---|---|
| `GET PRM staff/?status=` | toutes les promotions, paginées |
| `POST PRM staff/<uuid>/suspend/` `{"reason_code": "non_compliant"}` | `ACTIVE` → `SUSPENDED` ; sinon `409 promotion_not_suspendable` |
| `POST PRM staff/<uuid>/reinstate/` | `SUSPENDED` → `ACTIVE` si la période court encore ; sinon `409 promotion_not_reinstatable` |

La suspension ne rembourse rien : un remboursement est une décision distincte.

## 6. Non livré

Statistiques d'affichage et de clics des promotions (L1-14), consommation des crédits de promotion d'un plan (`CAP-PROMO-CREDIT`), remboursement automatique d'une promotion devenue non diffusable.
