# PERF-1b : endpoint agrégé d'accueil `GET /api/v1/home/`

Statut : plan figé, en attente de validation des questions de la section 11. Réf. : CDC v1.2 §4.1, §4.5 ; CLAUDE.md règles 4, 5, 10 ; ADR 0002 (frontières), ADR 0003 (outbox), ADR 0007 (API).

## 1. Constat : appels actuels de l'accueil

Page `frontend/src/pages/Index.tsx`. Pour un visiteur, la page déclenche **6 requêtes distinctes** (et non 5 : les villes viennent du sélecteur de commune du héros) :

| # | Composant | Hook | Requête | Paramètres | Remarques |
|---|---|---|---|---|---|
| 1 | `HeroSection` + `CategoriesSection` | `useCategories` | `GET marketplace/categories/` | aucun | une seule requête (même clé React Query) ; cache HTTP public 60 s déjà en place |
| 2 | `HeroSection` > `CommuneSelect` | `useCities` | `GET marketplace/cities/` | aucun | villes avec communes imbriquées (prefetch) ; cache HTTP public 60 s |
| 3 | `RecommendedPosts` | `usePosts({ordering:'-visibility_score'}, 8)` | `GET marketplace/posts/` | `ordering=-visibility_score` ; **sans `page_size`** : liste complète non paginée (`OptionalPagination`), tronquée à 8 côté navigateur | la plus coûteuse (tri par pertinence, préchargements par lot) ; personnalisée si connecté (`is_favorited`, proximité via commune du profil) |
| 4 | `DiscoverSections` | `useEvents({when:'upcoming'})` | `GET events/` | `when=upcoming` | page de 20 (`page_size` défaut), 3 affichées |
| 5 | `DiscoverSections` | `useCampaigns('active')` | `GET campaigns/` | `status=active` | page de 20, 3 affichées |
| 6 | `DiscoverSections` | `useJobOffers({})` | `GET jobs/offers/` | aucun | page de 20, 3 affichées |

Gaspillage identifié : 20 éléments sérialisés pour en afficher 3 (x3) ; liste de marketplace entière sérialisée pour en afficher 8 ; 6 allers-retours HTTP, 6 cycles middleware/throttle/réglages. Les appels d'appels d'offres ne figurent pas à l'accueil (rien à ajouter).

L'accueil n'affiche **aucun bloc sponsorisé** aujourd'hui (la liste recommandée est le classement organique ; `is_sponsored` vaut toujours `false` dans `OfferSerializer`).

## 2. Décisions

1. **Lecture publique, anonyme et identique pour tous** : la vue n'authentifie pas (`authentication_classes = []`, comme `events` et `campaigns` publics ; un jeton périmé ne casse pas l'accueil). La réponse ne contient donc **aucune donnée personnalisée** : `is_favorited` toujours `false`, pas de `distance_km`, pas de proximité par commune de profil. C'est ce qui rend le cache partageable sans fuite (règle 10).
2. **Visiteur connecté** : le front demande `/home/` **sans le bloc `posts`** (`?blocks=...`) et garde l'appel existant `marketplace/posts/` pour les recommandations (favoris et proximité conservés). Il économise malgré tout 5 requêtes sur 6. Aucun appel `favorites/` supplémentaire.
3. **Un module d'orchestration mince** : nouvelle app `apps/home` (aucun modèle, aucune migration), qui n'importe aucun `models.py`. Elle appelle **une fonction publique de `services.py` par domaine** (section 5). Raison : les modèles et sérialiseurs restent chez leur propriétaire (ADR 0002) ; `home` ne connaît que des dictionnaires JSON.
4. **Aucun bloc « Sponsorisé » dans ce contrat.** Un futur bloc sponsorisé devrait être un bloc distinct, jamais mélangé aux `posts`, **jamais mis en cache** (anti-gonflage des affichages, `visibility.record_sponsored_event`) et libellé « Sponsorisé » (règles 5). Hors périmètre ici.
5. **Aucune note, aucun score** n'est ajouté ; les éléments gardent exactement la forme des listes publiques existantes (règle 4 : la note n'entre pas dans le classement ; on ne change pas l'ordre organique `-visibility_score`).

## 3. Contrat d'API (figé)

### Requête

`GET /api/v1/home/`  (méthodes : GET, HEAD, OPTIONS ; sans authentification ; l'en-tête `Authorization` est ignoré)

Paramètre optionnel :

| Param | Type | Défaut | Règle |
|---|---|---|---|
| `blocks` | liste séparée par virgules, parmi `categories,cities,posts,events,campaigns,jobs` | tous | valeur inconnue ou vide = `400` code `invalid` `{"blocks": ["Valeurs admises : ..."]}` ; l'ordre est sans effet ; doublons ignorés |

Aucun autre paramètre : pas de `page`, pas de `page_size` (les tailles sont fixées par le serveur, section 3.3).

### 3.1 Réponse `200 OK`

```json
{
  "generated_at": "2026-12-23T10:15:00Z",
  "blocks": {
    "categories": { "status": "ok", "count": 8,  "results": [ <Category> ... ] },
    "cities":     { "status": "ok", "count": 3,  "results": [ <City avec communes> ... ] },
    "posts":      { "status": "ok", "count": 8,  "results": [ <Post> ... ] },
    "events":     { "status": "ok", "count": 3,  "results": [ <EventCard> ... ] },
    "campaigns":  { "status": "ok", "count": 3,  "results": [ <CampaignCard> ... ] },
    "jobs":       { "status": "ok", "count": 2,  "results": [ <JobOfferCard> ... ] }
  }
}
```

- Seuls les blocs demandés sont présents.
- `<Category>`, `<City>`, `<Post>`, `<EventCard>`, `<CampaignCard>`, `<JobOfferCard>` : **exactement** les objets déjà renvoyés par les listes publiques correspondantes (`marketplace/categories/`, `marketplace/cities/`, `marketplace/posts/`, `events/`, `campaigns/`, `jobs/offers/`), champ pour champ. Les composants du front n'ont donc pas à changer. Différences uniquement pour `Post` : `is_favorited` = `false`, pas de `distance_km`. Les types TypeScript existants sont réutilisés.
- `count` = nombre d'éléments **renvoyés** dans `results` (pas le total en base : l'accueil n'affiche pas de compteur ; les liens « Voir tout » mènent aux listes paginées).
- `generated_at` : horodatage de génération du bloc le plus ancien (UTC, ISO 8601), pour le diagnostic.
- Un bloc vide est valide : `{"status":"ok","count":0,"results":[]}` (le front masque la section, comme aujourd'hui).

### 3.2 Erreur partielle

Un bloc qui échoue (exception inattendue dans un service) n'affecte pas les autres. La réponse reste `200` :

```json
"events": { "status": "error", "count": 0, "results": [], "code": "block_unavailable" }
```

- `code` fixe : `block_unavailable` (aucun détail technique ni message d'exception exposés ; l'exception est journalisée côté serveur avec le nom du bloc).
- Un bloc en erreur n'est **jamais mis en cache** (les autres blocs, si).
- Si **tous** les blocs demandés échouent : `503` au format d'erreur DRF homogène (`{"detail": "...", "code": "home_unavailable"}`), avec `Retry-After: 10`, sans cache ; le front bascule alors sur l'ancien comportement (section 8).
- Autres erreurs : `400` (`blocks` invalide), `405`, `429` (limite de débit, `Retry-After`).

### 3.3 Tailles maximales par bloc (constantes serveur, non surchargeables par le client)

| Bloc | Éléments | Tri / filtre (identique à l'appel actuel) |
|---|---|---|
| `categories` | tous (référentiel, ~10) | ordre du référentiel |
| `cities` | toutes, communes imbriquées | ordre du référentiel |
| `posts` | **8** | classement organique `-visibility_score`, offres publiques, sans proximité |
| `events` | **3** | `when=upcoming`, tri `starts_at` croissant |
| `campaigns` | **3** | `status=active`, tri `ends_at` croissant |
| `jobs` | **3** | offres publiques, tri par défaut du service existant |

Les constantes vivent dans `apps/home/services.py` (`HOME_LIMITS`). Ce sont des paramètres d'affichage, pas des règles de marché (règle 11 non concernée).

### 3.4 En-têtes

- Réponse `200` anonyme : `Cache-Control: public, max-age=60` (ajouter `/api/v1/home/` à `PUBLIC_REFERENCE_PREFIXES` de `common/middleware.py`, qui garantit déjà : jamais `public` avec jeton, contexte ou cookie), `Vary: Authorization, X-Context` (déjà posé), `ETag` (déjà par `ConditionalGetMiddleware` ; `If-None-Match` = `304`).
- Réponse avec bloc en erreur : `Cache-Control: no-store`.

### 3.5 OpenAPI

Sérialiseurs de documentation dans `apps/home/serializers.py` (`HomeResponseSerializer`, un sérialiseur d'enveloppe par bloc avec `results` typé via les sérialiseurs existants ou `ListField(child=DictField())` documenté). `extend_schema` sur la vue. Le test existant `common/tests_openapi.py` doit continuer à passer.

## 4. Où vit le code

```
backend/apps/home/__init__.py
backend/apps/home/apps.py        # HomeConfig, label 'home'
backend/apps/home/services.py    # build_home(blocks) : orchestration, cache par bloc, isolement des erreurs
backend/apps/home/views.py       # HomeView (APIView, lecture publique, throttle)
backend/apps/home/urls.py
backend/apps/home/serializers.py # schéma OpenAPI uniquement
backend/apps/home/events.py      # abonnés d'invalidation (section 6), importé par ready()
backend/apps/home/tests.py, tests_perf.py
backend/backend/settings.py      # INSTALLED_APPS, throttle rate `home`
backend/backend/urls.py          # path('api/v1/home/', include('apps.home.urls'))
backend/apps/common/middleware.py # préfixe public
```

La vue déclare `acting_context_exempt = "lecture publique, indépendante du demandeur"` (convention existante des vues publiques).

## 5. Agrégation sans importer les modèles des autres : une fonction par domaine

`home.services` appelle uniquement :

| Domaine | Fonction à ajouter dans son `services.py` | Contenu |
|---|---|---|
| `catalog` | `public_home_categories(request)` et `public_home_cities(request)` | mêmes données que `CategoryViewSet` / `CityViewSet` (sérialiseurs existants) |
| `marketplace` | `public_home_offers(request, limit)` | `public_offers()` triées par pertinence (`order_by_relevance(qs, None)`), `[:limit]`, `OfferSerializer(many=True, context={'request': request_anonyme})` ; **doit rendre l'utilisateur anonyme** (pas de `is_favorited`) |
| `events` | `public_home_events(request, limit)` | `public_queryset()` à venir, `EventPresenter.card` par lot, `[:limit]` |
| `campaigns` | `public_home_campaigns(request, limit)` | `public_queryset()` actives, `CampaignPresenter.card` par lot |
| `jobs` | `public_home_offers(request, limit)` | `public_offers()`, `serialize_offers(request, page)` par lot |

Règles :
- Chaque fonction renvoie une `list[dict]` JSON-sérialisable (types simples : `str`, `int`, `float`, `bool`, `None`, `list`, `dict`) ; **aucun `QuerySet` ni modèle ne franchit la frontière**.
- Les sérialiseurs et présentateurs restent dans le module propriétaire ; `services.py` les importe **à l'intérieur de la fonction** (import local) pour éviter l'import circulaire `serializers -> services`. Si `serializers.py` du module est déjà importé par `views.py`, cela ne change rien au comportement.
- Les présentateurs prennent la `request` pour construire des URL absolues de médias : `home` passe la requête reçue (anonyme par construction).
- `home` ne dépend d'aucune fonction privée (`_page`, `_cards`) des vues : si une logique de vue doit être réutilisée, elle est **déplacée** dans le `services.py` du domaine et la vue l'appelle à son tour (refactor sans changement de comportement, couvert par les tests existants).
- Le test `common.tests.DomainBoundariesTests` couvre déjà tous les domaines ; `apps/home` y est inclus automatiquement. Il doit rester vert.
- Pas de transaction couvrant plusieurs domaines : `home` ne fait que des lectures, sans `atomic`. Chaque bloc est indépendant et peut être calculé à un instant légèrement différent (acceptable pour un accueil).

## 6. Politique de cache

| Sujet | Décision |
|---|---|
| Niveau | cache serveur **par bloc** dans le cache `shared` (`DatabaseCache`, voir `docs/CACHE_PARTAGE.md`) : cohérent entre processus Daphne, sans Redis. `default` (LocMem) est écarté : TTL et invalidation divergeraient entre processus. |
| Clé | `home:v1:<bloc>` (un seul exemplaire par bloc : la réponse est identique pour tous, la clé ne contient donc ni utilisateur, ni langue, ni commune). Le suffixe `v1` permet de vider tout le cache en changeant le contrat. |
| Durée | 60 s (constante `HOME_CACHE_TTL = 60`), avec une dispersion aléatoire de +0 à 10 s pour éviter que tous les blocs expirent ensemble. Même durée que le cache HTTP des référentiels : une donnée publiée peut mettre 60 s à apparaître sur l'accueil, ce qui est annoncé en clair dans la section 11. |
| Lecture | un seul `cache.get_many([...])` pour tous les blocs demandés (1 requête SQL sur `django_cache`), puis calcul des seuls blocs manquants, puis `cache.set_many` des blocs réussis. |
| Anonyme / connecté | le contenu est le même ; le cache serveur ne dépend jamais de l'utilisateur (la vue ignore `Authorization`). Côté HTTP, le middleware existant impose déjà `private` quand un jeton est présent et `no-store` avec `X-Context` : aucun cache partagé de navigateur/proxy ne sert une réponse avec jeton à un tiers. |
| Blocs en erreur | jamais écrits dans le cache. |
| Échec du cache lui-même | un `cache.get_many` ou `set_many` qui lève une exception est journalisé et ignoré (calcul direct) : l'accueil ne dépend pas de la table `django_cache`. |
| Protection contre l'avalanche | non verrouillée (pas de verrou distribué sans Redis) ; au pire une poignée de processus recalculent un bloc en même temps pendant la seconde qui suit l'expiration. Acceptable à l'échelle V1. |
| Tests | `settings_test` remplace les caches par `DummyCache` : les tests de cache surchargent `CACHES` en LocMem pour `default` et `shared` (comme `apps/visibility/tests_stats.py`). |

### Invalidation

1. **Expiration naturelle (60 s)** : suffisante pour les publications et les changements d'ordre.
2. **Invalidation immédiate sur retrait de contenu public** (sécurité et modération) : `apps/home/events.py` s'abonne (`@subscribe`, ADR 0003) aux événements qui retirent un contenu de la vue publique et appelle `home.services.invalidate(blocks)` (`cache.delete_many`) :
   - `identity.seller_context_status_changed` -> `posts`, `events`, `jobs`, `campaigns` (vendeur suspendu, organisation bloquée ou archivée) ;
   - `events.event_cancelled`, `events.event_postponed` -> `events` ;
   - le dev-backend recense les autres événements existants de retrait (offre masquée par la modération, offre supprimée, campagne clôturée, offre d'emploi retirée) ; si l'un d'eux n'émet aucun événement de domaine, il n'est **pas** ajouté dans cette tâche (60 s d'attente maximale), et le point est consigné au journal.
   L'invalidation par abonné dépend de la diffusion de l'outbox (immédiate après commit, sinon cron chaque minute) : c'est un complément, pas une garantie.
3. Une commande de gestion `python manage.py clear_home_cache` (optionnelle, 5 lignes) pour l'exploitation.

## 7. Limite de débit

- Vue : `throttle_classes` par défaut + `ScopedRateThrottle` avec scope `home`, taux `600/hour` par IP (`DEFAULT_THROTTLE_RATES`, même ordre de grandeur que `offer_list`). Les adresses IP viennent de `NUM_PROXIES` comme les autres throttles. Réponse `429` avec `Retry-After`.
- Comme la réponse est pour l'essentiel servie par le cache, ce plafond protège surtout contre la boucle de rechargement ; il reste confortable pour plusieurs visiteurs derrière une IP mobile partagée.
- Le front ne bascule **pas** sur l'ancien comportement après un `429` (cela multiplierait la charge par 6).

## 8. Budget de requêtes SQL (test de plafond)

Mesure actuelle (indicative, selon la demande) : ~70 requêtes pour les 6 appels. Cible : environ 25 à froid.

| Scénario | Plafond à ne pas dépasser (`CaptureQueriesContext`) |
|---|---|
| Tous les blocs, cache vide (froid), base de test avec 8 offres, 3 événements, 3 campagnes, 3 emplois, 3 villes, 8 catégories | **30** requêtes (cible 25) |
| Tous les blocs, cache plein (chaud) | **3** requêtes (get_many du cache, plus les éventuelles lectures de session/throttle ; viser 1) |
| `blocks=categories,cities` | **6** à froid |

Tests (`apps/home/tests_perf.py`, dans l'esprit de `apps/events/tests_perf.py`) :
1. plafond à froid et à chaud ci-dessus (le dev-backend calibre le plafond après mesure réelle : il peut le **baisser**, jamais l'augmenter sans accord) ;
2. **requêtes constantes** : le nombre de requêtes à froid avec 3 éléments par bloc est égal (± 0) à celui avec 8 offres, 3 événements... bornés par `HOME_LIMITS` quand on crée 20 éléments de plus (pas de N+1) ;
3. un bloc dont le service lève une exception renvoie `status:"error"` sans casser les autres ni être mis en cache ;
4. tous les blocs en erreur -> `503` `home_unavailable` ;
5. `Authorization` valide ou périmé : même corps de réponse, `is_favorited` toujours `false`, en-tête `Cache-Control` `private` ;
6. anonyme : `Cache-Control: public, max-age=60`, `ETag`, `If-None-Match` -> `304` ;
7. frontières : aucune donnée privée dans les éléments (pas de téléphone, e-mail, adresse exacte : on compare les clés avec celles des listes publiques) ; une offre d'un vendeur bloqué ou masquée n'apparaît pas ; absence de champ `trust_score` ;
8. `blocks` invalide -> `400` `invalid` ; `blocks=posts,posts` accepté ;
9. invalidation : après un événement `identity.seller_context_status_changed` rejoué, le cache du bloc est supprimé.

## 9. Migration du front (avec garde-fou)

Fichiers : `frontend/src/hooks/use-home.ts` (nouveau), `frontend/src/api/types.ts` (types `HomeResponse`, `HomeBlock<T>`), `frontend/src/pages/Index.tsx`, `components/landing/{HeroSection,CategoriesSection,DiscoverSections}.tsx`, tests associés.

1. **Hook `useHome()`** : `useQuery` clé `["home", authenticated]` (la clé change avec l'état de connexion, puisque le visiteur connecté omet `posts`), `staleTime` 60 s, `retry: false` (le repli remplace les nouvelles tentatives), `GET home/` avec `blocks=` selon l'état de connexion.
2. **Alimentation des clés existantes** : à la réussite, le hook fait `queryClient.setQueryData` pour `marketplaceKeys.categories()`, `marketplaceKeys.cities()` (et `marketplaceKeys.posts({ordering:'-visibility_score'}, 8)` pour les visiteurs anonymes seulement), **uniquement pour les blocs `status:"ok"`**. Les autres pages (marketplace, formulaires) réutilisent ces données sans second appel.
3. **Composants** : `CategoriesSection`, `HeroSection/CommuneSelect`, `DiscoverSections` lisent les données du hook `useHome` (sélecteurs par bloc) ; un bloc `status:"error"` est traité comme aujourd'hui `isError` (section masquée pour les sections de découverte ; `ErrorState` avec « Réessayer » pour les recommandations).
4. **Garde-fou (retour à l'ancien comportement)** : si `useHome` échoue pour une raison **de transport ou d'indisponibilité** (erreur réseau, `404`, `5xx`, `503 home_unavailable`), le front active un drapeau `homeFallback` (état du hook) et les composants utilisent **les anciens hooks** (`useCategories`, `useCities`, `usePosts`, `useEvents`, `useCampaigns`, `useJobOffers`), conservés et inchangés. Pas de repli sur `400` (bug du client, à corriger) ni sur `429`. Pour un bloc `status:"error"` isolé, repli **seulement pour ce bloc** (un seul ancien appel, pas les six).
   Implémentation proposée : les anciens hooks reçoivent une option `enabled` ; ils ne partent qu'en cas de repli, afin qu'un chargement normal ne déclenche **aucun** appel redondant (vérifier avec un test qui compte les appels réseau mockés : 1 appel `home/` pour un anonyme, plus `marketplace/posts/` pour un connecté).
5. **Pas de requête en cascade** : les composants ne démarrent pas leurs anciens hooks avant la réponse de `/home/` ; pendant le chargement, mêmes squelettes qu'aujourd'hui.
6. **Retrait** : après une période d'observation en recette, le repli peut être retiré par une tâche séparée (non prévue ici).
7. Tests Vitest : réussite complète ; un bloc en erreur ; erreur réseau -> repli vers les six anciens appels ; `429` -> aucun repli, `ErrorState` ; visiteur connecté -> `blocks` sans `posts` et appel `marketplace/posts/` conservé ; les clés `categories`/`cities` sont alimentées. `npm run lint && npm run test && npm run build` verts.

## 10. Tâches, agents et ordre

| ID | Tâche | Agent | Dépend de | Parallélisable |
|---|---|---|---|---|
| PERF-1b-1 | Mesure de référence : nombre de requêtes SQL et poids JSON des 6 appels actuels (script ou test jetable, résultat au journal) pour calibrer les plafonds | qa-testeur | aucune | oui, avec 2 |
| PERF-1b-2 | Backend : fonctions `public_home_*` dans les `services.py` de `catalog`, `marketplace`, `events`, `campaigns`, `jobs` (refactor de la logique de vue au besoin, comportement inchangé) | dev-backend | contrat figé (ce document) | oui, avec 4 |
| PERF-1b-3 | Backend : app `home` (vue, services, cache par bloc, throttle, middleware, OpenAPI, abonnés d'invalidation, commande `clear_home_cache`) + tests des sections 8 et 6 | dev-backend | 2 | non |
| PERF-1b-4 | Frontend : types, hook `useHome`, migration des composants, repli, tests (peut utiliser un mock conforme à la section 3) | dev-frontend | contrat figé | oui, avec 2 et 3 |
| PERF-1b-5 | Relecture backend et frontend | relecteur-code | 3 et 4 | oui, deux relectures en parallèle |
| PERF-1b-6 | Recette : accueil anonyme et connecté, panne simulée d'un bloc, repli, mesure avant/après (requêtes SQL, nombre d'appels HTTP, temps) | qa-testeur | 5 | non |
| PERF-1b-7 | BACKLOG et JOURNAL | chef de projet | 6 | non |

Aucun audit sécurité dédié n'est exigé (données déjà publiques, aucun compte ni paiement) ; le relecteur vérifie les points 5 et 7 de la section 8. Pas de migration de base. Retour arrière : retirer `apps.home` et les routes ; le front retombe sur l'ancien comportement par le repli (ou par retrait du hook).

## 11. Risques et questions

Risques :
1. **Fuite par personnalisation** : un sérialiseur qui lit `request.user` (favoris, distance, proximité) rendrait le cache partagé dangereux. Atténuation : vue sans authentification, requête anonyme, test 5.
2. **Fraîcheur** : 60 s de retard pour une publication, et jusqu'à 60 s pour un retrait si aucun événement d'invalidation n'existe pour ce cas (section 6).
3. **Poids d'un bloc** : `Post` embarque description et images complètes ; 8 offres peuvent peser 40 à 60 Ko avant compression. À mesurer en PERF-1b-1 ; un allègement (champs réduits de carte) serait un changement de contrat à planifier, hors périmètre.
4. **Cache de base** : `DatabaseCache` ajoute une écriture SQLite par bloc recalculé ; en cas de verrou SQLite (`database is locked`) l'échec est ignoré (section 6).
5. **Dérive de contrat** : `home` dépend de la forme des listes ; le test de forme (clés égales aux listes publiques) l'attrape.
6. **Mesure** : le chiffre « 70 -> 25 » est une estimation ; les plafonds sont calibrés sur mesure réelle.

Questions à l'utilisateur :
1. Accepte-t-on **jusqu'à 60 s de décalage** sur l'accueil (publication d'un événement, retrait d'une offre par la modération) ? Alternative : TTL 30 s.
2. Accueil du visiteur **connecté** : acceptable de garder l'appel `marketplace/posts/` personnalisé (favoris et proximité) en plus de `/home/` ? (Choix proposé : oui, 2 appels au lieu de 6.)
3. Un **bloc sponsorisé** doit-il apparaître sur l'accueil à terme ? (Non prévu ici ; il demanderait un contrat distinct, sans cache.)
