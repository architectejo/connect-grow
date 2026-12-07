# DEMO-B : contrat d'API des offres v1.2, de la recherche et du partage

Stories : L1-05 (offres), L1-06 (recherche), L1-09 (partage). CDC v1.2 §3.3, §3.8. Préfixe : `/api/v1/marketplace/`.
Tout est additif : les champs et paramètres existants gardent leur sens, sauf les durcissements listés en §6.

## 1. Offre « Sur devis » (L1-05)

Nouveau champ d'écriture et de lecture : `is_quote_only` (booléen, défaut `false`).

| Cas | Corps `POST/PATCH /posts/` | Résultat |
|---|---|---|
| Offre à prix | `is_quote_only` absent ou `false`, `price` obligatoire (>= 0, 2 décimales, 10 chiffres) | 201 |
| Offre sur devis | `is_quote_only: true`, `price` absent ou `null` | 201 ; `price` renvoyé `null` |
| Sur devis avec prix | `is_quote_only: true` et `price` renseigné | 400 `{"price": ["Une offre « Sur devis » n'a pas de prix."]}` |
| À prix sans prix | `is_quote_only` faux et `price` absent/null (création, ou passage de devis à prix) | 400 `{"price": ["Indiquez un prix, ou cochez « Sur devis »."]}` |
| Prix négatif | `price` < 0 | 400 `{"price": ["Le prix ne peut pas être négatif."]}` |

- En lecture, une offre sur devis renvoie `"is_quote_only": true` et `"price": null` (`currency` reste renseignée mais n'a pas de sens : ne pas l'afficher).
- Une offre sur devis est exclue de tout filtre de prix (`price_min`, `price_max`) et classée en dernier des tris par prix.
- Aucun prix n'est converti entre USD et CDF (pas de taux en dur) : le front envoie `currency` avec les filtres de prix.

## 2. Type de vendeur visible (L1-05)

Champs ajoutés à chaque offre (liste et détail), sans donnée privée (jamais de téléphone, e-mail, NIF, membres, adresse exacte) :

| Champ | Valeurs |
|---|---|
| `seller_type` | `USER`, `PROVIDER`, `ORGANIZATION` |
| `seller_type_label` | « Particulier », « Prestataire », « Organisation » |
| `seller_org_type` | `ENTREPRISE`, `BOUTIQUE`, `ONG`, `ORGANISATEUR_EVENEMENTS`, ou `null` hors organisation |
| `seller_org_type_label` | « Entreprise », « Boutique », « ONG », « Organisateur d'événements », ou `null` |

L'objet `seller` existant (avec `context_type`, `org_type`, `verified_claims`...) est inchangé.

## 3. URL canonique et partage (L1-05, L1-09)

Chaque offre porte : `canonical_path` (`/post/<id>`) et `canonical_url` (URL absolue, §3.1).

### 3.1 Base de l'URL absolue
`MarketplaceSettings.public_site_url` (réglage administrable, vide par défaut). Repli : `settings.PUBLIC_SITE_URL` s'il existe, sinon la première origine de `CORS_ALLOWED_ORIGINS`. Sans barre finale.

### 3.2 `GET /posts/<uuid>/share-meta/`
Public, sans authentification, en lecture seule (n'incrémente aucun compteur ; `POST /posts/<id>/share/` reste le compteur de partage).

200 :
```json
{
  "type": "offer",
  "title": "Titre de l'offre",
  "description": "Description sans retour à la ligne, tronquée à N caractères…",
  "image": "http://host/media/offers/xxx.webp",
  "url": "https://site/post/<id>",
  "site_name": "Connecte+",
  "locale": "fr_FR",
  "price": {"amount": "20.00", "currency": "USD"},
  "is_quote_only": false
}
```
`price` vaut `null` pour une offre sur devis. `N` = `MarketplaceSettings.share_description_max_length` (défaut 160, min 40, max 500) ; si tronquée, se termine par `…` et ne dépasse pas N caractères au total.
Mappage Open Graph : `og:title`=`title`, `og:description`=`description`, `og:image`=`image`, `og:url`=`url`, `og:site_name`=`site_name`, `og:locale`=`locale`, `og:type`=`website`.
Cache : `Cache-Control: public, max-age=60` (privé si jeton ou `X-Context`).
404 neutre `{"detail": "Annonce introuvable.", "code": "not_found"}` : identifiant inconnu ou mal formé, offre en pause, vendue, expirée, supprimée (corbeille), masquée par la modération, vendeur non public.

### 3.3 `GET /sellers/<user|provider|organization>/<id>/share-meta/`
Mêmes règles ; 200 :
```json
{"type": "seller", "title": "Nom public", "description": "…", "image": "http://host/media/…|null", "url": "https://site/seller/organization/<id>", "site_name": "Connecte+", "locale": "fr_FR", "org_type": "ONG|null"}
```
404 neutre `{"detail": "Vendeur introuvable.", "code": "not_found"}` dans les mêmes cas que `GET /sellers/<type>/<id>/` (inconnu, non public, compte ou profil sans offre publique).

## 4. Recherche : `GET /posts/` (L1-06)

Pagination : inchangée. Sans `page` ni `page_size`, tableau simple ; avec l'un des deux, enveloppe `{count, next, previous, results}` (`page_size` plafonné par `API_MAX_PAGE_SIZE`). Le front de recherche doit envoyer `page`.

### 4.1 Filtres (combinables, ET logique)

| Paramètre | Valeur | Notes |
|---|---|---|
| `search` | texte | titre ou description |
| `category` | UUID ou slug | inconnu : liste vide |
| `city` | UUID ou slug de ville | inconnu : liste vide |
| `commune` | UUID | mal formé : 400 `invalid_commune` |
| `location` | texte | nom de commune ou de ville (inchangé) |
| `price_min`, `price_max` | décimal >= 0 | bornes incluses ; non numérique ou négatif : 400 `invalid_price` ; min > max : 400 `invalid_price_range`. Valeur gigantesque : bornée sans erreur. Exclut les offres sur devis. |
| `currency` | `USD` / `CDF` | autre valeur : 400 `invalid_currency` |
| `quote_only` | `true` / `false` | seulement les offres sur devis / seulement à prix ; autre : 400 `invalid_filter` |
| `seller_type` | `USER` / `PROVIDER` / `ORGANIZATION` | utilisable seul (nouveau) ou avec `seller` ; autre : 400 `invalid_seller_type` |
| `org_type` | `ENTREPRISE`, `BOUTIQUE`, `ONG`, `ORGANISATEUR_EVENEMENTS` | restreint aux offres d'organisations publiques de ce type (implique `seller_type=ORGANIZATION` ; combiné à un autre `seller_type` : liste vide) ; autre : 400 `invalid_org_type` |
| `seller` | UUID du contexte vendeur | mal formé : 400 `invalid_seller` |
| `post_type` | `PRODUIT` / `SERVICE` | autre : 400 `invalid_post_type` |
| `condition` | `NEUF`, `OCCASION`, `RECONDITIONNE` | autre : 400 `invalid_condition` |
| `min_rating` | décimal entre 1 et 5 | FILTRE EXPLICITE sur la note d'offre (moyenne affichée >= valeur). Les offres sous le seuil d'affichage des avis en sont exclues. Hors plage ou non numérique : 400 `invalid_rating` |
| `is_exchangeable` | inchangé | ignoré si le troc est désactivé |

### 4.2 Tri

Nouveau paramètre `sort` :

| `sort` | Effet |
|---|---|
| `relevance` (défaut) | score organique E x R x proximité D (`near=<commune>` ou commune du profil) |
| `recent` | `created_at` décroissant |
| `price_asc` / `price_desc` | prix croissant / décroissant ; offres sur devis en dernier ; prix de devises différentes non convertis (combiner avec `currency`) |
| `rating` | note d'offre décroissante, TRI EXPLICITE ; les offres sans note affichée (sous le seuil) viennent après ; égalité : nombre d'avis puis pertinence |

`sort` inconnu : 400 `invalid_sort`. L'ancien paramètre `ordering` (`-visibility_score`, `-created_at`, `price`...) reste accepté ; ses valeurs de note ou de confiance sont toujours ignorées. `sort` l'emporte sur `ordering`.
Règle 4 : sans `sort=rating` ni `min_rating`, la note n'intervient jamais dans l'ordre ni la sélection. Règle 5 : aucun résultat n'est « sponsorisé » ici (`is_sponsored` reste `false`, promotions gérées ailleurs).

### 4.3 Format d'erreur (400)
`{"detail": "<message français>", "code": "<code>", "field": "<paramètre>"}`.

## 5. Champs JSON ajoutés à une offre (récapitulatif)
`is_quote_only`, `seller_type`, `seller_type_label`, `seller_org_type`, `seller_org_type_label`, `canonical_path`, `canonical_url`. Champ changé : `price` peut valoir `null` (offre sur devis).

## 6. Durcissements (ne plus ignorer silencieusement une valeur invalide)
`price_min`/`price_max` non numériques, `seller_type` inconnu, `seller` mal formé, `currency` inconnue, `condition` inconnue répondent désormais 400 au lieu d'une liste vide ou d'un filtre ignoré.

## 7. Migrations
`marketplace/0013` : `Offer.is_quote_only`, `MarketplaceSettings.public_site_url`, `MarketplaceSettings.share_description_max_length`. Aucune migration dans `identity`.
