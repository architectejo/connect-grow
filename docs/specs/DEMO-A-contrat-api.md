# DEMO-A — Contrat d'API : page publique d'organisation, suivi (abonnés), fil de publications

- **Date :** 07/12/2026 ; **stories :** L1-03 (page publique), L1-07 (suivi). **Backend :** nouvelle app Django `follows` (`backend/apps/follows/`).
- **Règles :** 3 (la page ne dit que ce qui est vérifié), 4 (la note reste par contexte, aucun classement), 10 (aucune adresse exacte, pièce, e-mail, téléphone, membre), 11 (limites dans `FollowSettings`, administrable).
- **Préfixes :** `/api/v1/pages/…` (lecture publique et fil) et `/api/v1/follows/…` (suivi). Les onglets Offres et Avis réutilisent les routes existantes (section 3).

## 0. Conventions

- **Format d'erreur :** `{"detail": "<français>", "code": "<code>"}` ; erreur de champ : `{"<champ>": ["<message>"]}`. Refus de contexte : 403 avec `code` parmi `DENY_RELATION`, `DENY_SECURITY`, `DENY_OBJECT_STATE`, `DENY_PERMISSION`.
- **Pagination :** `?page=` et `?page_size=` (défaut 20, plafond 100), enveloppe `{"count": n, "next": url|null, "previous": url|null, "results": [...]}`.
- **`X-Context` : IGNORÉ** par toutes ces routes (le suivi est toujours personnel ; la publication est autorisée d'après le rôle réel du compte dans l'organisation désignée par le chemin).
- **Segment `<type>`** (chemin) : `organization` ou `provider` (minuscules, comme `marketplace/sellers/<type>/<id>/`). Tout autre type : `404`.
- **404 neutre :** organisation ou prestataire inexistant, suspendu, archivé, en fermeture, masqué, en revue de création, sans administration, ou (prestataire) sans offre publique : même réponse `404 {"detail": "Page introuvable.", "code": "not_found"}`, sans oracle d'existence.
- **Authentification :** JWT `Authorization: Bearer` là où c'est indiqué (401 sinon). Les routes publiques n'en lisent aucune (un jeton périmé ne les casse pas).
- **Cache :** routes publiques `GET` : `Cache-Control: public, max-age=60` si la requête ne porte ni jeton ni `X-Context` ; routes authentifiées : `private, no-store`.
- **Dates :** ISO 8601 UTC. **Identifiants :** UUID.

## 1. Page publique d'une organisation (L1-03)

### 1.1 Lire la page

`GET /api/v1/pages/organizations/<uuid>/` — public, sans authentification.

`200` (clés exactes, ni plus ni moins) :

```json
{
  "context_type": "ORGANIZATION",
  "context_id": "uuid",
  "display_name": "Atelier Tech Kinshasa",
  "photo": "https://…/media/logos/….webp",
  "cover": null,
  "description": "Texte public (2000 caractères au plus)",
  "org_type": "ENTREPRISE",
  "city_id": "uuid | null",
  "commune_id": "uuid | null",
  "category_ids": ["uuid"],
  "verified_claims": [{"code": "…", "label": "…", "verified_at": "…"}],
  "verification_summary": {"complete": false, "label": null},
  "member_since": "2026-11-09T08:00:00Z",
  "followers_count": 12,
  "active_offers_count": 4,
  "posts_count": 3,
  "seller_rating": {"average": 4.5, "count": 8}
}
```

- `photo` : logo (URL absolue) ou `null`. `cover` : **toujours `null` pour l'instant** (aucun champ de couverture n'existe encore côté identité ; point ouvert).
- `city_id` / `commune_id` : identifiants du catalogue (le front résout les noms par `marketplace/config`). Jamais d'adresse exacte, de coordonnées, de NIF, de téléphone, d'e-mail, de pièce, de note interne ni de liste de membres.
- `verified_claims` / `verification_summary` : dérivés des pièces validées uniquement (règle 3) ; un plan payant n'y change rien.
- `seller_rating` : note du **contexte** seul (règle 4), n'entre dans aucun classement ; `{"average": null, "count": 0}` sous le seuil d'affichage des avis (réglage `ReviewSettings`).
- `followers_count` : nombre d'abonnés au sens de la section 2 ; `posts_count` : publications du fil.
- `404 not_found` (neutre, voir section 0).

### 1.2 Fil de publications — lire

`GET /api/v1/pages/organizations/<uuid>/posts/` — public, sans authentification, paginé, du plus récent au plus ancien.

`200` paginé de `Post` :

```json
{"id": "uuid", "body": "Texte de la publication", "image": "https://…/media/org_posts/….webp | null", "created_at": "…"}
```

Aucun auteur n'est exposé. `404 not_found` si la page est introuvable.

### 1.3 Fil de publications — publier

`POST /api/v1/pages/organizations/<uuid>/posts/` — authentifié, capacité `offer.edit` dans l'organisation (propriétaire, administrateur, éditeur ; pas l'analyste ni le membre simple). `multipart/form-data` (ou JSON sans image).

| Champ | Règle |
|---|---|
| `body` | obligatoire, texte, espaces de bord retirés, 1 à `FollowSettings.post_max_length` caractères (défaut 1000) |
| `image` | facultatif, image (JPEG, PNG, WebP, GIF), ré-encodée en WebP sans métadonnées |

- `201` + `Post`. Effet : événement `follows.post_published` (sans donnée personnelle) ; les abonnés reçoivent **au plus une notification par organisation et par fenêtre de `FollowSettings.notification_window_hours` heures** (défaut 24), texte neutre : titre « Nouvelle publication », contenu « « <nom de l'organisation> » a publié une nouvelle publication. », lien `/seller/organization/<id>`. Jamais le texte de la publication ni un nom de membre.
- Erreurs : `400 {"body": [...]}` / `{"image": [...]}` ; `401` ; `403 DENY_RELATION` (non-membre, **y compris organisation inexistante**), `DENY_SECURITY` (organisation suspendue, compte restreint), `DENY_OBJECT_STATE` (archivée ou en fermeture), `DENY_PERMISSION` (rôle sans capacité) ; `429 post_limit_reached` (plus de `FollowSettings.max_posts_per_day` publications sur 24 h pour cette organisation).
- Action journalisée dans `AuditLog` (`ORG_POST_CREATED`).

### 1.4 Fil de publications — supprimer

`DELETE /api/v1/pages/organizations/<uuid>/posts/<uuid:post_id>/` — authentifié, capacité `offer.edit`. Pas de corps.

- `204`. Erreurs : `401` ; `403 DENY_*` (comme 1.3) ; `404 post_not_found` (inexistant ou d'une autre organisation). Journalisé (`ORG_POST_DELETED`).

## 2. Suivi (L1-07)

On suit une **organisation** ou un **prestataire** (`<type>` = `organization` | `provider`). On ne suit pas un compte personnel. Toutes les routes sont authentifiées (401 sinon), `Cache-Control: private, no-store`.

### 2.1 Suivre

`PUT /api/v1/follows/<type>/<uuid>/` — pas de corps. **Idempotent** : suivre une cible déjà suivie renvoie le même résultat sans doublon.

- `200` :
```json
{"following": true, "notify_posts": true, "followers_count": 13}
```
- Erreurs : `404 not_found` (cible introuvable ou non publique, neutre) ; `400 cannot_follow_own_context` (membre actif de l'organisation, ou titulaire du prestataire) ; `409 follow_limit_reached` (plus de `FollowSettings.max_follows_per_account` abonnements, défaut 500).

### 2.2 Ne plus suivre

`DELETE /api/v1/follows/<type>/<uuid>/` — **idempotent** : toujours `200`, même si l'on ne suivait pas ou si la cible a disparu.

- `200` : `{"following": false, "followers_count": 12}` ; `followers_count` vaut `null` si la cible n'est plus publique.

### 2.3 État du suivi pour la page

`GET /api/v1/follows/<type>/<uuid>/`

- `200` : `{"following": true, "notify_posts": true, "is_own_context": false}`. `following` est `false` (et `notify_posts` `false`) si l'on ne suit pas. `is_own_context` : le front masque le bouton « Suivre » si `true`.
- `404 not_found` si la cible est introuvable ou non publique.

### 2.4 Préférence de notification

`PATCH /api/v1/follows/<type>/<uuid>/` — corps `{"notify_posts": false}` (booléen obligatoire). Reste abonné ; seule la notification « nouvelle publication » est coupée (ou remise).

- `200` : `{"following": true, "notify_posts": false}`. Erreurs : `400 {"notify_posts": [...]}` ; `404 not_following` (aucun abonnement de ce compte à cette cible).

### 2.5 Mes abonnements

`GET /api/v1/follows/` — paginé, du plus récent au plus ancien. Filtre facultatif `?type=organization|provider` (autre valeur : `400 {"type": [...]}`).

`200` paginé de :

```json
{
  "context_type": "ORGANIZATION",
  "context_id": "uuid",
  "display_name": "Atelier Tech Kinshasa",
  "photo": "https://… | null",
  "org_type": "ENTREPRISE | null",
  "notify_posts": true,
  "followed_at": "…",
  "is_available": true
}
```

Si la cible n'est plus publique (suspendue, archivée…), la ligne reste dans la liste (l'utilisateur peut se désabonner) avec `is_available: false`, `display_name` `null`, `photo` `null`, `org_type` `null`.

## 3. Onglets Offres et Avis (routes existantes, inchangées)

Le front appelle d'abord 1.1 (404 → page « introuvable »), puis :

- **Offres :** `GET /api/v1/marketplace/posts/?seller=<uuid>&seller_type=ORGANIZATION` (public, paginé ; ne renvoie que les offres actives d'un vendeur public).
- **Avis :** `GET /api/v1/interactions/reviews/?seller=<uuid>&page=1` (public, paginé ; avis masqués exclus).
- **À propos :** les champs de 1.1 (`description`, `org_type`, `city_id`, `commune_id`, `category_ids`, `verified_claims`, `member_since`).

Dette connue : la liste d'avis `?seller=` ne contrôle pas elle-même la visibilité du vendeur ; le front ne l'appelle qu'après un 200 de 1.1.

## 4. Événement de domaine

`follows.post_published` (v1) : `{"context_type": "ORGANIZATION", "context_id": "uuid", "post_id": "uuid"}`. Aucun nom, texte ni identifiant de compte. Abonné : `notifications.notify_followers_of_post`. Les abonnés (`user_id`) sont résolus à la livraison par `follows.services`.

## 5. Réglages administrables (`FollowSettings`, ligne unique, back-office)

`post_max_length` (1000), `max_posts_per_day` (10), `notification_window_hours` (24), `max_follows_per_account` (500).

## 6. Points ouverts

- `cover` (image de couverture) : aucun champ dans `identity.Organization` ; la clé est servie à `null`.
- Les notifications « nouvelle publication » sont de type `SYSTEM` (pas de type dédié) et rattachées au contexte personnel de l'abonné.
- `is_available` (2.5) suit la visibilité publique d'`identity` : une organisation dormante peut y figurer disponible alors que sa page répond 404 (la page exige une organisation active).
- Pas de limitation de débit propre aux routes de suivi (taux par défaut anonyme/utilisateur du projet) : `settings.py` n'a pas été modifié.
