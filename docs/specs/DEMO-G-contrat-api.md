# Contrat d'API — DEMO-G / L1-14 : statistiques de visibilité et export CSV

- **Préfixes :** `STATS = /api/v1/stats/` ; comptage sponsorisé sous `/api/v1/promotions/`.
- **Réf. :** CDC v1.2 §3.6 ; règles verrouillées 2, 4, 5, 10, 11, 12.
- **Erreurs :** `{"detail", "code"}` ; erreurs de champ au format DRF `{"champ": ["message"]}` (sans `code`).

## 0. Droits

Toutes les routes `STATS` exigent un JWT et la capacité `stats.view` (propriétaire, administrateur, éditeur, analyste ; jamais « Membre » ; périmètre couvrant toute l'organisation ; titulaire pour un contexte personnel ou prestataire).

| Route | Contexte qui autorise | Refus |
| --- | --- | --- |
| `context/` | en-tête `X-Context` (absent : compte personnel) | `403 DENY_PERMISSION` / `DENY_RELATION` / `DENY_CONTEXT` |
| `offers/<uuid>/` | contexte propriétaire de l'offre (en-tête ignoré) | offre inconnue `404` ; tiers : `403 DENY_RELATION` si l'offre est publique, `404` sinon ; rôle insuffisant `403 DENY_PERMISSION` |
| `promotions/<uuid>/` | contexte propriétaire de la promotion (en-tête ignoré) | inconnue ou tiers `404` ; rôle insuffisant `403 DENY_PERMISSION` |

Sans jeton : `401`. Réponses `Cache-Control: private, no-store`. Chaque route a son export : même chemin suivi de `export/` (§5), mêmes droits.

## 1. Conventions communes

- `?days=7|30|90` (défaut 30) sur `context/` et `offers/`. Autre valeur : `400 {"days": ["Valeurs acceptées : 7, 30 ou 90."]}`.
- Dates `YYYY-MM-DD` (fuseau du serveur). `series` contient **une ligne par jour**, jours à zéro compris, du plus ancien au plus récent, aujourd'hui inclus.
- `Period` = `{"days": 7, "from": "2026-12-01", "to": "2026-12-07"}` ; `previous_period` : même durée, juste avant.
- `Comparison` = `{"current": 8, "previous": 4, "change_percent": 100.0}` ; `change_percent` (1 décimale) vaut `null` si `previous = 0`.

| Clé | Sens |
| --- | --- |
| `views` | vues uniques des fiches (une par visiteur et par jour), **toutes provenances**, y compris après un clic sponsorisé |
| `contacts` | contacts comptés (le jour courant est lu en direct) |
| `shares` | partages |
| `favorites` | favoris ajoutés ce jour-là **et toujours présents** (un favori retiré disparaît de la courbe) |
| `new_followers` | abonnements pris ce jour-là **et toujours actifs** (même règle) |
| `impressions`, `clicks` | affichages et clics des emplacements « Sponsorisé » ; jamais additionnés aux clés précédentes |

Aucune donnée de visiteur, aucune ventilation par visiteur (ville, commune, appareil), aucune note ni score.

### `SponsoredBlock` (affiché à part, sous le libellé `label`)

```json
{"label": "Sponsorisé",
 "series": [{"date": "2026-12-07", "impressions": 40, "clicks": 3}],
 "totals": {"impressions": {"current": 300, "previous": 0, "change_percent": null},
            "clicks": {"current": 18, "previous": 0, "change_percent": null}},
 "promotions": [{"id": "<uuid>", "status": "ACTIVE", "target_type": "OFFER", "target_id": "<uuid>",
                 "starts_at": "2026-11-27T09:00:00Z", "ends_at": "2026-12-27T09:00:00Z",
                 "impressions": 300, "clicks": 18}]}
```

`promotions` : celles dont la période recoupe la période demandée (50 au plus, les plus récentes d'abord) ; `impressions` et `clicks` limités à cette période. Aucun prix. `starts_at` et `ends_at` sont au format date-heure ISO 8601 (le fuseau peut être `+HH:MM` au lieu de `Z`).

## 2. `GET STATS offers/<uuid>/?days=`

```json
{"scope": "offer", "id": "<uuid>", "name": "Titre de l'annonce",
 "period": Period, "previous_period": Period,
 "series": [{"date": "2026-12-07", "views": 18, "contacts": 1, "shares": 1, "favorites": 0}],
 "totals": {"views": Comparison, "contacts": Comparison, "shares": Comparison, "favorites": Comparison},
 "sponsored": SponsoredBlock,
 "csv_export": {"allowed": true}}
```

`sponsored` ne couvre que les promotions dont la cible est cette offre.

## 3. `GET STATS context/?days=`

```json
{"scope": "context", "context": {"type": "ORGANIZATION", "id": "<uuid>"}, "name": "Démo Fleuve Informatique",
 "period": Period, "previous_period": Period,
 "series": [{"date": "2026-12-07", "views": 40, "contacts": 2, "shares": 1, "favorites": 1, "new_followers": 0}],
 "totals": {"views": Comparison, "contacts": Comparison, "shares": Comparison, "favorites": Comparison,
            "new_followers": Comparison},
 "followers_total": 4,
 "top_offers": [{"id": "<uuid>", "title": "…", "views": 120, "contacts": 6}],
 "sponsored": SponsoredBlock,
 "csv_export": {"allowed": true}}
```

- Contexte `USER` : `followers_total` vaut `null` et la clé `new_followers` est **absente** de `series` et `totals`.
- `top_offers` : 5 au plus, par vues de la période.
- `sponsored` couvre toutes les promotions du contexte (offres et organisation).

## 4. `GET STATS promotions/<uuid>/`

Pas de `days` : la période est la période payée, bornée à aujourd'hui.

```json
{"scope": "promotion", "id": "<uuid>", "label": "Sponsorisé", "status": "ACTIVE",
 "target": {"type": "OFFER", "id": "<uuid>", "name": "…"},
 "starts_at": "2026-11-27T09:00:00Z", "ends_at": "2026-12-27T09:00:00Z",
 "period": Period, "previous_period": Period,
 "series": [{"date": "2026-12-07", "impressions": 40, "clicks": 3}],
 "totals": {"impressions": 300, "clicks": 18, "click_rate_percent": 6.0},
 "target_activity": {"views": Comparison, "contacts": Comparison, "shares": Comparison, "favorites": Comparison},
 "csv_export": {"allowed": true}}
```

- `totals` : ici de simples nombres (`click_rate_percent` `null` sans affichage).
- `target_activity` compare l'activité de la cible pendant la promotion à la même durée avant son démarrage. Cible `ORGANIZATION` : activité de toutes ses offres, plus `new_followers`.
- Promotion jamais démarrée (`PENDING_PAYMENT`, `CANCELLED` avant paiement) : `period`, `previous_period`, `target_activity` `null`, `series` `[]`.

## 5. Export CSV : `GET STATS context/export/?days=`, `offers/<uuid>/export/?days=`, `promotions/<uuid>/export/`

- `200 text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="statistiques-<context|offer|promotion>-<date>.csv"`.
- UTF-8 avec marque d'ordre des octets, séparateur `;`, fins de ligne CRLF, une ligne par jour.
- Colonnes : `Date;Élément;Vues;Contacts;Partages;Favoris ajoutés;Nouveaux abonnés;Affichages (Sponsorisé);Clics (Sponsorisé)` (`Nouveaux abonnés` : contexte organisation ou prestataire seulement ; promotion : `Date;Élément;Affichages (Sponsorisé);Clics (Sponsorisé)`).
- Protection contre l'injection de formules : un texte commençant par `=`, `+`, `-`, `@` ou un caractère de contrôle est préfixé d'une apostrophe.
- `403 plan_required` si le niveau de statistiques du plan est insuffisant (réglage back-office `csv_export_min_level`, **vide par défaut : ouvert à tous**). Lire `csv_export.allowed` pour griser le bouton. La permission est contrôlée avant le plan.
- 60 exports par heure et par compte (`429`). Chaque export est journalisé (`STATS_EXPORTED`).
- Front : télécharger avec le client authentifié (`responseType: "blob"`), pas avec un simple lien.

## 6. Comptage des emplacements « Sponsorisé »

### 6.1. `GET /api/v1/promotions/sponsored/` (inchangé, un champ ajouté)

Chaque élément de `results` porte en plus `"tracking_token": "<chaîne signée>"`. Il désigne la promotion, jamais le visiteur.

### 6.2. `POST /api/v1/promotions/sponsored/events/` (public, sans authentification ni cookie)

```json
{"type": "impression", "tokens": ["<tracking_token>"]}
```

- `type` : `impression` ou `click` ; `tokens` : 1 à 20.
- `204` sans corps pour tout corps bien formé, que l'événement soit compté ou non. `400 {"type"|"tokens": [...]}` sinon. `429` au-delà de 600 envois par heure et par adresse IP.

**À faire côté front :**

1. Envoyer `impression` quand la carte est réellement affichée (idéalement visible à l'écran), pas à la simple réception de la liste : des emplacements servis peuvent ne pas être intercalés.
2. Envoyer `click` à l'ouverture de la carte, après son `impression`, sans bloquer la navigation (`fetch` avec `keepalive`, corps `application/json`).
3. Ignorer toute erreur ; ne rien mettre en stockage local.

**Anti-gonflage (réglages back-office « Paramètres de visibilité ») :**

| Réglage | Défaut |
| --- | --- |
| `sponsored_window_minutes` (fenêtre et validité du jeton) | 60 |
| `sponsored_max_impressions_per_window` (par adresse IP et promotion) | 3 |
| `sponsored_max_clicks_per_window` (par adresse IP et promotion) | 1 |

Un événement n'est compté que si le jeton est authentique et non périmé et si la promotion est en cours de diffusion ; un clic exige un affichage préalable depuis la même adresse. L'adresse IP n'est jamais enregistrée : son empreinte à clé secrète vit dans le cache mémoire le temps de la fenêtre.

## 7. Limites connues

- Les affichages organiques dans les listes ne sont pas comptés.
- La provenance des visiteurs par ville et commune (CDC §3.6) n'est pas collectée ; si elle l'est un jour, seuil minimal de 10 par ventilation.
- Derrière une même adresse IP (réseaux mobiles), les affichages et clics sponsorisés sont sous-comptés.
- Les anciennes routes `marketplace/stats/dashboard/` et `marketplace/stats/post/<uuid>/` restent inchangées.
