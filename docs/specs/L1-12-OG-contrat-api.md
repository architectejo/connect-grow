# L1-12-OG - Aperçus de partage Open Graph rendus côté serveur

## Problème
Le front est une SPA : WhatsApp, Facebook, X et Telegram ne lisent pas le JavaScript et n'affichent aucun aperçu. Le
serveur sert donc une courte page HTML contenant les balises Open Graph.

## Endpoints (publics, GET seul, HTML)
| URL | Contenu |
|---|---|
| `/api/v1/share/offer/<uuid>/` | offre marketplace publique et active |
| `/api/v1/share/seller/<user\|provider\|organization>/<id>/` | vendeur public (mêmes types que `/marketplace/sellers/...`) |
| `/api/v1/share/event/<uuid>/` | événement publié, reporté ou annulé après publication |
| `/api/v1/share/job/<uuid>/` | offre d'emploi publiée ou fermée (pas d'image) |
| `/api/v1/share/campaign/<uuid>/` | campagne active ou clôturée |

Réponse 200 : `text/html; charset=utf-8`, `Cache-Control: public, max-age=60`, `X-Content-Type-Options: nosniff`,
aucun cookie, aucun en-tête CORS. Balises : `og:site_name`, `og:locale`, `og:type` (product, profile, article),
`og:title`, `og:description` (200 caractères max, 160 pour offre/vendeur selon réglage), `og:url` (URL publique du FRONT),
`og:image` (absolue, seulement si une image publique existe), `twitter:card` (`summary_large_image` avec image, sinon
`summary`), `twitter:title/description/image`, `link rel=canonical`, `meta http-equiv=refresh` vers le front et lien
visible. Tout est échappé (`django.utils.html.escape`).

Réponse 404 : page HTML neutre (`noindex`), identique pour inconnu, mal formé, brouillon, en pause, vendu, expiré,
corbeille, masqué par la modération, vendeur ou organisation non public (aucun oracle). Limitée par `SellerProfileThrottle`.

Données : issues des services publics (`get_offer_share_meta`, `get_seller_share_meta`, `get_public_event`,
`get_public_campaign`, `get_public_offer` emploi). Jamais de prix, d'adresse, de téléphone ni de donnée personnelle
(règle 10). Les promotions ne modifient pas le contenu ; aucune mention n'est ajoutée car la page n'est pas un emplacement
sponsorisé.

## Configuration
`SOCIAL_PUBLIC_BASE_URL` (env, `.env.example`) : URL publique du front (ex. `https://connecteplus.cd`), sans barre finale.
Chemins front produits : `/post/<id>`, `/seller/<type>/<id>`, `/events/<id>`, `/jobs/<id>`, `/campaigns/<id>`.

## Routage des robots (Nginx, fin de projet)
Option A (recommandée, sans changement de domaine) : le bouton « Partager » copie directement l'URL `share/...`.
Les humains arrivent sur la page, qui les redirige aussitôt vers le front.

Option B : Nginx sur le domaine du front détecte les robots et les envoie au backend, les humains restent sur la SPA :
```
map $http_user_agent $is_bot {
    default 0;
    ~*(facebookexternalhit|WhatsApp|Twitterbot|TelegramBot|LinkedInBot|Slackbot|Discordbot) 1;
}
location ~ ^/post/(?<id>[0-9a-f-]+)$            { if ($is_bot) { rewrite ^ /api/v1/share/offer/$id/ break; proxy_pass http://daphne; } try_files /index.html /index.html; }
# idem : /seller/<type>/<id> -> share/seller/..., /events/<id> -> share/event/..., /jobs/<id>, /campaigns/<id>
```
Il faut alors que le domaine du front et celui de l'API partagent le même Nginx (`proxy_set_header Host`).

## Changements front à faire (non faits)
1. Le bouton « Partager » (offre, vendeur, événement, emploi, campagne) doit copier/partager
   `${API_PUBLIC_ORIGIN}/api/v1/share/<kind>/<id>/` au lieu de l'URL de la page (kinds : offer, seller, event, job, campaign ;
   vendeur : `share/seller/<type>/<id>/`).
2. Les URL `share-meta` JSON existantes restent valables (même source de données).
3. Exposer l'origine publique de l'API en variable Vite (ex. `VITE_SHARE_BASE_URL`), sans `/api/v1/` en dur dans les composants.
4. Aucun changement sur les routes React : la redirection de la page `share` renvoie vers les chemins existants.

## Points ouverts
- HTTPS et domaine définitifs requis pour que les robots de Meta récupèrent `og:image` (URL absolue construite depuis
  l'hôte de la requête : `proxy_set_header Host` et `X-Forwarded-Proto` à régler, `SECURE_PROXY_SSL_HEADER`).
- Pas d'image pour les emplois (aucun champ image) ; image par défaut du site non fournie.
