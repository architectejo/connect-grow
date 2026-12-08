# L1-10 — Localisation et distance : contrat d'API

Réf. CDC v1.2 §3.9 (TAX-003, PLT-007). Règle 10 : aucune position précise n'est stockée côté visiteur, ni renvoyée.
Module : `backend/apps/geo/`. Tous les chemins sont sous `/api/v1/`.

## 1. Consentement (par compte, révocable)

`GET /geo/consent/` (authentifié) -> `200 {"granted": bool, "granted_at": iso|null}`
`PUT /geo/consent/` `{"granted": true|false}` -> `200` même corps. Corps invalide : `400`.
Le retrait supprime les empreintes de provenance du compte. Les deux changements sont journalisés (`AuditLog`).
Anonyme : `401`.

## 2. Filtre « près de moi » (visiteur)

Sur `GET /marketplace/posts/` et `GET /accounts/organizations/` :

| Paramètre | Règle |
| --- | --- |
| `near=lat,lng` | Avec virgule = coordonnées. Sans virgule = ancien `near=<uuid commune>` (proximité D), inchangé. |
| `radius_km` | Facultatif ; défaut et plafond lus dans les réglages (`default_radius_km` 10, `max_radius_km` 50). Valeur au-dessus du plafond : ramenée au plafond. |
| `sort=distance` | Offres : tri par distance. Sans `near` : `400 near_required`. |

- Avec `near` et sans `sort`/`ordering` : tri par distance croissante. Avec un autre `sort`, le filtre de rayon reste actif et l'ordre demandé s'applique.
- Chaque ligne reçoit `distance_km` (nombre, arrondi à 0,5 km ; jamais de coordonnées). Sans `near`, le champ est absent.
- Seules les cibles ayant une position enregistrée apparaissent dans une recherche « près de moi ».
- Les coordonnées du visiteur ne sont ni stockées ni journalisées.

Erreurs (`{detail, code, field?}`) :
- `403 geo_consent_required` : anonyme ou consentement absent/retiré. Le front propose alors d'activer le consentement.
- `400 invalid_coordinates` (`field: near`) : format, latitude hors [-90, 90], longitude hors [-180, 180].
- `400 invalid_radius` (`field: radius_km`) : non numérique ou <= 0.
- `400 near_required` (`field: sort`).

## 3. Position d'une offre ou d'une organisation (propriétaire)

`PUT /geo/points/<offer|organization>/<uuid>/` `{"lat": float, "lng": float}` -> `204`
`DELETE /geo/points/<offer|organization>/<uuid>/` -> `204`

- La position est ramenée au centre d'une cellule de grille (`grid_km`, défaut 0,5 km) AVANT l'écriture. Elle n'est lue par aucune réponse d'API.
- Droits : offre = capacité `offer.edit` du contexte propriétaire ; organisation = `org.edit_profile`. Refus : `403 DENY_*` (ou `404` pour une offre non publique). Anonyme : `401`. Type inconnu : `404`. Coordonnées invalides : `400`.
- Journalisé (`geo.point_set`, `geo.point_cleared`).

## 4. Provenance des visiteurs (tableau de visibilité)

`GET /geo/provenance/<offer|organization>/<uuid>/` -> `200`

```json
{
  "min_count": 10,
  "communes": [{"commune_id": "uuid", "count": 14}],
  "cities": [{"city_id": "uuid", "count": 22}],
  "hidden_zones": 3
}
```

- Une zone n'apparaît que si elle compte au moins `provenance_min_count` visiteurs distincts (défaut 10, réglable). Les autres sont omises ; `hidden_zones` n'indique que leur nombre de zones, jamais leur effectif.
- Droits : `offer.view_internal` / `org.view_internal`.
- Source : commune et ville déclarées au profil du visiteur, enregistrées à la consultation d'une offre (`GET /marketplace/posts/<id>/`) seulement si le visiteur a consenti, n'est pas le propriétaire, et une fois par visiteur et par cible (empreinte HMAC, aucune liste de visiteurs lisible).
- Les noms de zone ne sont pas inclus : le front les résout via le catalogue (`/marketplace/` villes et communes).

## 5. Réglages (back-office, `GeoSettings`)

`default_radius_km`, `max_radius_km`, `grid_km`, `distance_step_km`, `provenance_min_count`, `max_candidates` (plafond de positions examinées par requête).
