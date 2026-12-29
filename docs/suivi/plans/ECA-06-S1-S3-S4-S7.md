# Plan ECA-06 — S3 (capacités), S1 (catégories), S7 (corbeille), S4 (contrôleurs désignés)

Source des critères : `docs/suivi/stories/ECA-06.md` §4 (cités ici sous la forme « S1 CA-5 », sans les recopier).
Réf. : CDC v1.2 §3.10, §3.16, §4.2 ; règles 2, 8, 10, 11, 12 ; ADR 0001, 0003, 0006 §5 et §6.4, 0010, 0011 §4.2.
Contrat existant complété : `docs/specs/DEMO-D-contrat-api.md`. Préfixe de toutes les routes : `/api/v1/events/`.

## 0. Vue d'ensemble

| Ordre | Story | Migration `events` | Fichiers backend | Dépend de |
|---|---|---|---|---|
| 1 | S3 | aucune | `identity/capabilities.py`, constantes `CAP_*` | rien (lignes disjointes d'ECA-17) |
| 2 | S1a puis S1b | `event_category` | `events/*`, commande de semis | ECA-17 (0004) ; dev-A entre S1a et S1b |
| 3 | S7 | `event_trash` | `events/*`, crontab | S3 |
| 4 | S4 | `event_staff` | `events/*`, `identity/context_reads.py` | S3 ; S7 de préférence |

- Numéro de migration : le suivant au moment du `git pull --rebase`. Une seule story backend à la fois sur `events` ; ECA-05 s'insère entre deux stories.
- Règles communes aux nouvelles vues : `acting_context_exempt` renseigné (sinon `identity/tests_route_guard.py` échoue), `no_store` sur tout ce qui n'est pas public, `lock_row` en **première instruction** de la transaction, autorisation refaite sous le verrou.
- Chaque story met à jour `DEMO-D-contrat-api.md` (routes, champs, réglages du §8, §9 « Hors périmètre »). S3 y ajoute ce qui manque déjà : `POST manage/<id>/verify/` et le code `check_in_not_open`.
- `ManagedEvent`, `EventCard`, `EventBrief` désignent les objets de DEMO-D (`EventBrief` = `event_brief()`). Toutes les évolutions JSON sont additives.

---

## 1. S3 — Capacités `event.*`

### 1.1 Matrice à écrire dans `identity/capabilities.py`

| Capacité | Rôles | Mesures ciblées | `CLOSING` | Constante d'`events` | Remplace |
|---|---|---|---|---|---|
| `event.view_internal` | `_NOT_MEMBER` | `UNRESTRICTABLE_CAPABILITIES` | permise | `CAP_VIEW` | `offer.view_internal` |
| `event.publish` | `_NOT_ANALYST` | `PUBLICATION_BLOCK` | refusée | `CAP_CREATE` | `offer.publish` |
| `event.edit` | `_NOT_ANALYST` | `PUBLICATION_BLOCK` | refusée | `CAP_EDIT` | `offer.edit` |
| `event.cancel` | `_NOT_ANALYST` | `UNRESTRICTABLE_CAPABILITIES` | refusée | `CAP_CANCEL` | `offer.delete` |
| `event.check_in` | `_NOT_ANALYST` | `UNRESTRICTABLE_CAPABILITIES` | refusée | `CAP_CHECK_IN` | `offer.delete` |

Arrivent plus tard, avec leur story : `event.delete` (S7) et `event.manage_staff` (S4). Une capacité sans usage ne se déclare pas.

Points à ne pas manquer :

- `CLOSING` est une **liste de permissions** (`CAPABILITIES_BY_LIFECYCLE`) : n'y ajouter que `event.view_internal`. Suspension totale et archivage : rien à ajouter.
- `offer.delete` se scinde en deux capacités de même classement. Scan et annulation restent donc permis sous `PUBLICATION_BLOCK`.
- `PERSONAL_CAPABILITIES` prend tout ce qui ne commence pas par `org.` : les `event.*` y entrent sans rien changer. **Ne pas les en exclure** : `create_order()` contrôle l'état du compte avec `CAP_VIEW` dans le contexte `USER` (S3 CA-3).
- La règle « éditeur refusé à l'annulation si des billets sont vendus » (`cancel()`) reste telle quelle ; seul son commentaire cite `offer.delete`.
- `_CONTEXT_PROBE_CAPABILITY` (`acting.py`) reste `offer.publish`.
- Aucun paramètre de plan : `capabilities.py` et `authorize_on` n'en reçoivent pas (règle 2).

### 1.2 Effets sur l'API et le front

- Les listes `capabilities` et `restricted_capabilities` (`accounts/contexts/`, `organizations/<id>/internal/`, aperçu d'invitation) contiennent les nouveaux codes, en ordre alphabétique. Sous `PUBLICATION_BLOCK`, `restricted_capabilities` d'un éditeur vaut `["event.edit", "event.publish", "offer.edit", "offer.publish"]`.
- `offer.*` ne disparaît pas : un ancien front (PWA en cache) continue de marcher. **Le backend se déploie avant le front**, sinon les boutons d'événements disparaissent.
- Front : table `CAPABILITY` de `lib/events.ts` ; `lib/role-access.ts` (nouveau thème `events` dans `ACCESS_GROUPS`, cinq codes) et ses libellés `access.group.events`, `access.cap.event_*` dans `fr.ts`. Sans cela, l'aperçu d'invitation afficherait « et 5 autres accès ».

### 1.3 Preuve « comportement identique » (S3 CA-1)

Nouveau `events/tests_capabilities.py`, **écrit et vert avant le renommage, dans un commit séparé, puis inchangé**. Les attentes sont écrites à la main, sans lire `capabilities.py`, et parlent d'actions, jamais de noms de capacité.

| Action | Rôles autorisés (`ACTIVE`, `DORMANT`) | `PUBLICATION_BLOCK` | `CLOSING` |
|---|---|---|---|
| fiche gérée, bilan | tous sauf `MEMBER` | inchangé | inchangé |
| liste gérée (`X-Context`) | tous sauf `MEMBER` | inchangé | `DENY_OBJECT_STATE` |
| créer, publier, modifier, reporter, types de billets | propriétaire, administrateur, éditeur | `DENY_RESTRICTION` | `DENY_OBJECT_STATE` |
| annuler, scanner, vérifier | propriétaire, administrateur, éditeur | inchangé | `DENY_OBJECT_STATE` |

- Autres refus : rôle insuffisant `DENY_PERMISSION` ; étranger 404 sur un événement, `403 DENY_RELATION` pour lister et créer (`X-Context`) ; suspension totale `DENY_SECURITY` ; archivée `DENY_OBJECT_STATE`. Les autres mesures ciblées ne changent rien.
- Ordre des refus : l'état de l'organisation passe avant le rôle (un analyste en `CLOSING` reçoit `DENY_OBJECT_STATE`).
- Volume : par HTTP, 7 acteurs (5 rôles, prestataire titulaire, étranger) × actions × 3 états (`ACTIVE`, `PUBLICATION_BLOCK`, `CLOSING`), chaque appel dans un point de sauvegarde annulé. Les autres états : `authorize_on` seul, avec les constantes `CAP_*`. Fabriques : `identity/testing.py`.

Tests existants à compléter (nouveaux codes seulement) : `identity/tests_organizations.py` (`EXPECTED_MATRIX`, nombre de capacités), `tests_lifecycle_restrictions.py` (`CLOSING_ALLOWED` et les listes exactes de `restricted_capabilities` et de `CLOSING`), `tests_restrictions.py` (`BLOCKED` et deux listes exactes) ; front `lib/events.test.ts`, `lib/role-access.test.ts`, `events-screens.test.tsx`.
Autres tests : S3 CA-4 (capacités de chaque rôle avec et sans plan actif) ; S3 CA-6 (aucun littéral `offer.` de capacité dans `events/*.py` hors tests).

### 1.4 Sécurité

Risque unique : un droit élargi ou perdu par erreur de classement. Le test de §1.3 et `test_every_capability_is_classified…` le couvrent. Audit : lecture du diff de `capabilities.py`.

---

## 2. S1 — Catégories d'événements

### 2.1 Modèle et migration `event_category`

Emplacement : app `events` (pas `catalog` : autre usage, autre propriétaire, et une clé étrangère entre domaines est interdite).

`EventCategory(BaseModel)`, tri `['position', 'name']` :

| Champ | Type | Règle |
|---|---|---|
| `name` | `CharField(100)` | espaces réduits à l'enregistrement |
| `name_key` | `CharField(300, unique=True, editable=False)` | `catalog_services.normalize_key(name)` calculée dans `save()` |
| `slug` | `SlugField(100, unique=True, blank=True)` | déduit du nom si vide ; **figé après création** (clé du semis et des liens) |
| `description` | `CharField(255, blank=True, default='')` | |
| `position` | `PositiveSmallIntegerField(default=0)` | |
| `is_active` | `BooleanField(default=True)` | |

`Event.category` : `ForeignKey(EventCategory, null=True, blank=True, on_delete=PROTECT, related_name='events')`.

- **Unicité** : contrainte simple sur `name_key`, sans condition (CLAUDE.md §5). `clean()` donne l'erreur lisible du formulaire (S1 CA-3). Modèle à suivre : `catalog.NormalizedKeyMixin`, à ne pas importer.
- **Index** : celui de la clé étrangère suffit. Les listes filtrent d'abord par `event_city_status_date` ou par le tri de dates ; pas d'index composé de plus.
- **Données** : aucune reprise. Les événements existants gardent `category = null` (S1 CA-7). Retour arrière : les catégories choisies sont perdues, sans autre effet.

### 2.2 Semis

Commande `seed_event_categories`, sur le modèle de `seed_catalog` : lancée une fois par environnement, **jamais au démarrage du conteneur** (elle recréerait une catégorie supprimée par le personnel). Pour chaque famille : rien à faire si le `slug` **ou** le `name_key` existe déjà ; sinon création. Un nom changé par le personnel est donc conservé (S1 CA-11).

Slugs, dans l'ordre (positions 10, 20…) : `business-networking`, `formation-atelier`, `culture-divertissement`, `communaute-social`, `sport-fitness`, `religieux-spirituel`, `cause-association` (actives), `prive-familial`, `operationnel-restreint` (inactives). Libellés de la story. Une ligne dans `backend/README.md`, « Données de départ ».

### 2.3 Contrat d'API

`GET categories/` — public, sans jeton. Page standard, tri par `position` puis `name`, actives seulement :

```json
{"count": 7, "next": null, "previous": null,
 "results": [{"id": "uuid", "name": "Formation & atelier", "slug": "formation-atelier", "description": "…"}]}
```

Le front appelle `?page_size=100`.

| Élément | Évolution |
|---|---|
| `EventCard`, `EventDetail`, `ManagedEvent` | `"category": {"id": "uuid", "name": "…", "slug": "…"}` ou `null` |
| `GET /` et `GET calendar/` | `?category=<uuid ou slug>`, cumulable. Inconnue : `400 {"category": ["Catégorie inconnue."]}`. Une catégorie inactive reste filtrable |
| `POST manage/`, `PATCH manage/<id>/` | `category_id` (UUID, facultatif, nul admis) |
| `POST manage/<id>/publish/` | sans catégorie : `400 {"category_id": ["Choisissez une catégorie avant de publier."]}` |

Règles de `category_id` :

- La catégorie est contrôlée **seulement si elle change** : inconnue ou inactive, `400` sur `category_id`. Renvoyer la même catégorie devenue inactive est accepté (S1 CA-6).
- Événement non brouillon qui a une catégorie : la remplacer par `null` est refusé, `400` sur `category_id`.
- Publication : contrôle après `event_not_publishable` et `organizer_not_public`. Un brouillon dont la catégorie est devenue inactive reste publiable (il « la garde »).

### 2.4 Services, back-office, fichiers

- `services.py` : `active_categories()`, `resolve_category(raw)`, `get_category_id_by_slug(slug)` (pour `seed_demo`) ; `_check_content()` et `publish()` complétés.
- `serializers.py` : `EventInput.category_id` ; `EventPresenter.__init__` charge les catégories de la page en **une** requête, comme les villes. Pas de `select_related` chez les appelants : `public_home_events` en profite sans modification. **Dérogation (S1b, décision du chef de projet)** : `public_home_events` joint la catégorie (`select_related('category')`) et `EventPresenter` réutilise les catégories déjà jointes, sinon la requête des catégories dépasse d'une unité les budgets de l'accueil (`apps/home/tests_perf.py`), laissés inchangés.
- `views.py` : filtre dans `_apply_filters` (commun à la liste et au calendrier).
- `admin.py` : `slug` en lecture seule après création ; audit `EVENT_CATEGORY_CREATED`, `EVENT_CATEGORY_UPDATED` (champ, ancienne et nouvelle valeur), `EVENT_CATEGORY_DELETED`. Suppression d'une catégorie utilisée : refusée par `PROTECT` (S1 CA-4). `category` dans `EventAdmin`.
- Front : `EventForm.tsx` (liste chargée ; une catégorie inactive déjà portée reste affichée), `Events.tsx` (filtre dans l'adresse), `EventDetail.tsx`, `EventActions.tsx` (erreur `category_id` à la publication), `use-events.ts` (catégorie dans les clés de liste et de calendrier), `api/types.ts`, `fr-events.ts`.

### 2.5 Livraison en deux temps

`common/seed_demo` publie par `events_services.publish()` : rendre la catégorie obligatoire avant son adaptation casse la démonstration et `common/tests_seed_demo.py`.

1. **S1a** : tout, sauf le refus à la publication. Fusion.
2. **dev-A** adapte `seed_demo` et `setup_roles` (demande D1).
3. **S1b** : refus à la publication (S1 CA-5) et `category_id` dans les fabriques de test d'`events`. Fusion.

Le front ne dépend que de S1a.

### 2.6 Tests et sécurité

- `events/tests_categories.py` : S1 CA-1 à CA-11 ; CA-12 après D1. CA-10 : égalité stricte entre 20 et 40 événements, avec et sans filtre. Doublons `Culture`, `CULTURE`, ` culture `, `ÉVÉNEMENT` et `événement`.
- Ligne `('get', 'api/v1/events/categories/')` dans `EXPECTED_PUBLIC` (zone partagée, commit séparé).
- Risques faibles : textes écrits par le personnel, échappés par React. Droit d'écriture réservé au groupe Administrateur (D1).

---

## 3. S7 — Corbeille

### 3.1 Modèle et migration `event_trash`

- `Event.deleted_at` : `DateTimeField(null=True, blank=True)` ; nul = vivant. Un seul champ, pas de booléen en double. Le statut ne change pas (règle 8) : la restauration rend l'état d'avant.
- `EventsSettings.trash_retention_days` : `PositiveSmallIntegerField(default=30)`, de 1 à 365 (règle 11).
- Index `event_deleted` sur `deleted_at` (purge). Les index publics ne changent pas.
- L'auteur de l'action est dans `AuditLog`, pas sur le modèle.
- Retour arrière : supprimer `deleted_at` **remettrait en ligne** les événements publiés en corbeille. Vider la corbeille avant de revenir en arrière.
- `identity` : `event.delete` = `_NOT_ANALYST`, dans `UNRESTRICTABLE_CAPABILITIES`, refusée en `CLOSING` (même classement que `event.cancel`). Compléter les tables de §1.3 et les libellés du front.

### 3.2 Point unique de filtrage

`services.live_events()` = `Event.objects.filter(deleted_at__isnull=True)`. Tout le reste en part :

| Lecture | Changement |
|---|---|
| `public_queryset()`, `get_public_event()` | partent de `live_events()`. Suivent sans modification : listes, calendrier, `.ics`, partage, publication sociale (`social/content.py`, S7 CA-12), `public_home_events` |
| `get_managed_event()`, `_locked_managed_event()` | vivants par défaut ; paramètre `trashed` (`False`, `None` = les deux) réservé aux services de la corbeille. Suivent : modifier, publier, reporter, annuler, scanner, vérifier, bilan (S7 CA-4) |
| `ManageListCreateView.get`, `_managed()` (`views.py`) | passent par le service. **Plus aucun `Event.objects` dans `views.py`** (test statique) |
| `find_ticket_type()` | exige un événement vivant. Sinon `is_free_type()`, appelée avant `create_order()`, répond 400 au lieu de 404 |
| `_reserve()` | relit `deleted_at` **sous le verrou** : 404 |
| `find_event()` | vivants seulement |

Le gestionnaire par défaut d'`Event` reste non filtré : `lock_row` et l'administration en dépendent.

### 3.3 Course avec une commande (S7 CA-3)

`create_order()` et la mise en corbeille prennent le même verrou (`lock_row(Event)`), puis relisent :

- corbeille : verrou, autorisation, `event.orders.exists()`, écriture de `deleted_at` ;
- commande : verrou, relecture de l'événement dans `_reserve()`, création.

Un billet appartient toujours à une commande : tester les commandes suffit, **tous statuts confondus**.

Deux corrections nécessaires, car un événement peut désormais disparaître :

1. `_locked_managed_event()` lit (`exists()`) avant de verrouiller, contre la règle de `common/locking.py`. Verrouiller d'abord.
2. `LockTargetMissing` devient un 404 dans `_locked_managed_event()` **et** dans `create_order()` ; aujourd'hui, ce serait une erreur 500.

### 3.4 Contrat d'API

`ManagedEvent` gagne `deleted_at` et `purge_at` (`deleted_at` + délai en vigueur, calculé à la lecture ; nuls hors corbeille).

| Route | Capacité | Réponse |
|---|---|---|
| `GET manage/trash/` (`X-Context`) | `event.view_internal` | page de `ManagedEvent`, tri `-deleted_at`, `id` |
| `POST manage/<id>/trash/` | `event.delete` | `200 ManagedEvent` ; déjà en corbeille : `200` sans nouvel audit |
| `POST manage/<id>/restore/` | `event.delete`, **plus** `event.publish` si `PUBLISHED` ou `POSTPONED` | `200 ManagedEvent` |
| `POST manage/<id>/delete/` corps `{"confirm": true}` | `event.delete` | `204` |

| Statut | `code` | Cas |
|---|---|---|
| 400 | `confirmation_required` | `confirm` absent ou différent de `true` |
| 403 | `DENY_PERMISSION`, `DENY_RESTRICTION`, `DENY_SECURITY`, `DENY_OBJECT_STATE` | inchangés |
| 404 | `not_found` | inconnu, étranger, ou toute autre route sur un événement en corbeille |
| 409 | `event_has_orders` | au moins une commande, quel que soit son état. L'écran propose l'annulation |
| 409 | `event_not_in_trash` | restauration ou suppression définitive d'un événement vivant |
| 409 | `event_ended` | restauration d'un événement publié ou reporté déjà terminé |

Ordre à la restauration : `event.delete`, présence en corbeille, `event.publish`, puis `event_ended`. Brouillon et événement annulé : `event.delete` suffit.

### 3.5 Suppression définitive et purge

- Fonction commune `_erase(event, actor, action)`, sous verrou : commandes recontrôlées (409 si l'une existe), audit écrit **avant** la suppression, types de billets supprimés (clé `PROTECT`), événement supprimé, puis affiche effacée par `delete_file_after_commit(event.image)`.
- Audit : `EVENT_TRASHED`, `EVENT_RESTORED`, `EVENT_DELETED`, `EVENT_PURGED` (acteur nul).
- Commande `purge_event_trash` : une transaction par événement ; sous le verrou, relire `deleted_at` (une restauration a pu passer). Un échec n'arrête pas les suivants. Crontab : chaque nuit à 2 h 12.

### 3.6 Front

- `EventActions.tsx` : « Mettre à la corbeille » avec confirmation ; sur `event_has_orders`, proposer l'annulation.
- `EventsManage.tsx` : lien « Corbeille » vers une page neuve `/events/manage/trash`. Restaurer, supprimer définitivement (confirmation), date de purge.
- `lib/events.ts` : action `delete` → `event.delete` et trois codes d'erreur. Boutons masqués pour l'analyste.

### 3.7 Tests et sécurité

- `events/tests_trash.py` : S7 CA-1 à CA-12. Fonction partagée `assert_absent_from_public_outputs(event)` (liste, recherche par organisateur, calendrier, fiche, `.ics`, partage, publication sociale, `public_home_events` si PERF-1b est fusionné) : S6 la réutilisera.
- Course, de façon déterministe : substituer `services.lock_row` pour faire passer l'autre opération juste avant le verrou, dans les deux sens. Pas de fils d'exécution.
- Purge : 29, 30 et 31 jours, horodatages explicites ; délai modifié ; second passage ; restauration concurrente.
- Risques : événement visible par une sortie oubliée (point unique et fonction partagée) ; perte de preuve d'une vente (refus strict, `PROTECT` en base en dernier recours) ; republication malgré un blocage (`event.publish` exigé à la restauration).

---

## 4. S4 — Contrôleurs désignés par événement

### 4.1 Modèle et migration `event_staff`

`EventStaffAssignment(BaseModel)` : `event` (`ForeignKey(Event, CASCADE, related_name='staff')`), `user_id` (UUID), `status` (`ACTIVE` ou `REVOKED`, `CharField(10)`), `assigned_at`, `assigned_by_id`, `revoked_at` (nul), `revoked_by_id` (nul).

- Contrainte simple `uniq_event_staff` sur (`event`, `user_id`) : une ligne par personne et par événement, réactivée au besoin. L'historique est dans `AuditLog`.
- Index `event_staff_user` sur (`user_id`, `status`) pour « Mes contrôles ».
- `CASCADE` : la suppression définitive de S7 emporte les désignations sans code de plus (compléter le test S7 CA-7).

Même migration, deux réglages dans `EventsSettings` (règle 11), modifiés et journalisés par l'administration existante :

| Réglage | Type | Défaut | Bornes | Effet |
|---|---|---|---|---|
| `max_staff_per_event` | `PositiveSmallIntegerField` | 20 | 1 à 100 | Désignations **valables** (§4.2) par événement |
| `check_in_listed_hours_after` | `PositiveSmallIntegerField` | 12 | 1 à 72 | Temps pendant lequel « Mes contrôles » garde un événement terminé. **Sans effet sur le scan** |

Défauts : 20 couvre plusieurs portes et une relève ; 12 h est le pendant de `check_in_opens_hours_before` et couvre une soirée qui déborde. Le plafond est le même pour tous et ne dépend d'aucun plan (règle 2, S4 CA-12). Le baisser ne révoque personne : il bloque seulement les ajouts.

### 4.2 Fin d'appartenance : contrôle à la lecture

Choix : **le droit est recalculé à chaque scan**, pas retiré par un abonné à `identity.membership_changed`. L'outbox est diffusée par cron (une minute ou plus, ou échec définitif) : une personne retirée pourrait encore scanner, ce que S4 CA-5 interdit.

Une désignation vaut si, à cet instant : elle est `ACTIVE`, la personne est membre actif de l'organisation, et `assigned_at >= joined_at` de son appartenance en cours. La dernière condition traite le retrait suivi d'une réinvitation : `identity` réactive la même ligne avec un nouveau `joined_at`, donc l'ancienne désignation ne revit pas. Une désignation refaite prend un nouvel `assigned_at`. Un changement de rôle ne modifie pas `joined_at` et n'a pas d'effet.

### 4.3 Autorisation du scan : un seul point de passage

`services.authorize_check_in(user, event_id) -> (événement, 'role' | 'staff')` :

1. événement vivant, sinon 404 ;
2. `authorize_on(…, CAP_CHECK_IN)` : accepté, renvoyer `'role'` ;
3. refus `DENY_RELATION` : 404. Tout refus autre que `DENY_PERMISSION` est relevé tel quel ;
4. refus `DENY_PERMISSION` : désignation valable (§4.2), renvoyer `'staff'` ; sinon 403 si la personne a `event.view_internal`, 404 si elle ne l'a pas.

L'étape 4 est sûre : `authorize_on` ne rend `DENY_PERMISSION` qu'après avoir validé l'appartenance active, l'état de l'organisation et l'état du compte. La désignation ne remplace **que le rôle** ; suspension, fermeture et sanction du compte continuent de bloquer. Aucun plan n'intervient (règle 2).

Appelée par `check_in()` (avant **et** après l'écriture, dans la transaction : S4 CA-6), `verify_ticket()` et la lecture de contrôle ; S8a la reprendra. `get_managed_event()` ne connaît pas les désignations : toutes les autres routes restent fermées (S4 CA-3). L'audit du scan ajoute `via=role` ou `via=staff`.

**Changement voulu** : un simple `MEMBER` non désigné qui scanne ou vérifie reçoit 404 au lieu de 403 (S4 CA-2 l'impose, rien ne le distingue d'un membre désigné ailleurs). Modifier ces deux seules lignes du test de §1.3. L'analyste garde 403.

### 4.4 Capacité et lectures d'`identity`

- `event.manage_staff` = `_OWNER_ADMIN`, refusée en `CLOSING`, retirée par `TEAM_CHANGES_BLOCK` (désigner donne un droit à une personne). Sous cette mesure, **seul l'ajout est refusé** ; la liste et la révocation restent permises, car sans la liste l'écran n'a pas l'`assignment_id` à révoquer.
  - `get_managed_event()` et `_locked_managed_event()` reçoivent un paramètre nommé `ignore_restrictions=False`, transmis à `authorize_on`. Deux appels seulement le mettent à `True` : lire la liste et révoquer. C'est l'usage prévu par `authorize()` (lire sans agir, réduire l'exposition).
  - Il ne saute que le contrôle des mesures **ciblées**, le dernier de l'ordre. Suspension totale, cycle de vie, état du compte et rôle sont contrôlés avant. En suspension totale, en fermeture ou archivée, liste et révocation sont donc refusées, mais le scan aussi.
  - Rien de nouveau n'est exposé : `GET members/` (`org.view_internal`) reste lisible sous cette mesure et donne déjà ces champs.
- `identity/context_reads.py`, exporté par `services.py`, sans téléphone ni e-mail :
  - `get_active_members(organization_id, *, membership_ids=None, user_ids=None)` → `MemberInfo(membership_id, user_id, display_name, role, joined_at)`, une requête, comptes inactifs exclus ; `display_name` = `public_display_name()` ;
  - `get_member_since_by_organization(user_id, capability)` → `{organization_id: joined_at}`, organisations dont l'état permet la capacité ; vide si le compte est inutilisable.

`events` n'importe aucun modèle d'`identity`. `_activate_membership` n'est pas modifiée.

### 4.5 Contrat d'API

| Route | Droit | Réponse |
|---|---|---|
| `GET manage/<id>/staff/` | `event.manage_staff`, même sous `TEAM_CHANGES_BLOCK` | page de `StaffAssignment`, désignations valables seulement, tri `assigned_at`, `id` |
| `POST manage/<id>/staff/` corps `{"membership_id": "uuid"}` | `event.manage_staff` | `201 StaffAssignment` ; déjà désigné : `200`, sans nouvel audit |
| `DELETE manage/<id>/staff/<assignment_id>/` | `event.manage_staff`, même sous `TEAM_CHANGES_BLOCK` | `204` ; déjà révoquée : `204` sans nouvel audit |
| `GET manage/<id>/check-in/` | `authorize_check_in` | `CheckInInfo` |
| `POST manage/<id>/check-in/`, `POST manage/<id>/verify/` | `authorize_check_in` | corps et réponses inchangés |
| `GET my-check-ins/` | compte connecté, `X-Context` ignoré | page de `MyCheckIn`, tri `starts_at`, `id` |

```text
StaffAssignment: {"id": "uuid", "membership_id": "uuid", "display_name": "Marie K.", "role": "MEMBER", "joined_at": "…", "assigned_at": "…"}
CheckInInfo:     {"event": "EventBrief", "check_in_opens_at": "…", "checked_in": 12}
MyCheckIn:       {"event": "EventBrief", "organizer": {"id": "uuid", "display_name": "…"}, "check_in_opens_at": "…"}
```

`membership_id` vient de `GET accounts/organizations/<id>/members/`, déjà livré.

**Homonymes** : `joined_at` (arrivée dans l'équipe) distingue deux « Marie K. ». `Member` l'expose déjà à tout membre, et `MemberInfo` le lit sans requête de plus. Ni e-mail ni téléphone ne sont ajoutés (règle 10). Dette acceptée : même nom abrégé, même rôle et même jour d'arrivée restent indiscernables.

| Statut | `code` ou champ | Cas |
|---|---|---|
| 400 | `membership_id` : « Ce membre ne peut pas être désigné. » | inconnu, autre organisation, ancien membre, compte inactif : **même réponse** (S4 CA-8) |
| 403 | `DENY_PERMISSION` | éditeur, analyste, membre |
| 403 | `DENY_RESTRICTION` (`measure`) | **ajout** sous `TEAM_CHANGES_BLOCK` ; jamais la liste ni la révocation |
| 403 | `DENY_SECURITY`, `DENY_OBJECT_STATE` | suspension totale ou compte sanctionné ; fermeture ou archivée |
| 404 | `not_found` | étranger, événement en corbeille, désignation d'un autre événement |
| 409 | `event_staff_not_supported` | événement d'un prestataire, après l'autorisation |
| 409 | `event_not_editable` | désignation sur un événement annulé ou terminé |
| 409 | `event_staff_limit_reached`, avec `limit` (entier) | ajout au-delà de `max_staff_per_event`. Même statut que `ticket_type_limit_reached` |

Ordre à l'ajout : autorisation, `event_staff_not_supported`, `event_not_editable`, `membership_id`, déjà désigné (`200`, même au plafond), puis plafond. Le compte se fait sous le verrou de l'événement, sur les désignations valables : une personne partie de l'équipe n'occupe pas de place.

- `CheckInInfo` ne contient ni billets émis, ni recettes, ni détenteur : `checked_in` est le seul nombre (S4 CA-4).
- `my-check-ins/` : désignations valables, événements vivants, `PUBLISHED` ou `POSTPONED`, avec `ends_at` postérieur à maintenant moins `check_in_listed_hours_after`. Nombre de requêtes constant.
- **La liste n'est pas la règle de scan.** `check_in()` et `verify_ticket()` ne lisent pas `ends_at` : un billet valide est accepté sans limite de temps après la fin. Cela ne change pas. Une fois l'événement sorti de la liste, l'adresse directe `manage/<id>/check-in/` répond encore.
- S4 CA-13 (« un terminé » absent de la liste) se lit : terminé depuis plus longtemps que ce délai.
- Audit `EVENT_STAFF_ASSIGNED`, `EVENT_STAFF_REVOKED` : cible = l'événement ; détails = `assignment=<uuid>; user=<uuid>`.
- Désignation et révocation se font sous `lock_row(Event)` : deux envois simultanés donnent une ligne et un audit (S4 CA-10).

**Fonctions coupées : comportement actuel, conservé** (Q-ECA-06-13). `FeatureSwitchMiddleware` ne refuse que les écritures ; toute lecture reste ouverte.

| Appel | Interrupteur `ticketing` coupé | Interrupteur `events` coupé |
|---|---|---|
| `GET check-in/`, `GET my-check-ins/`, `GET staff/` | 200 | 200 |
| `POST check-in/` | `403 feature_disabled`, billet non consommé | `403 feature_disabled` |
| `POST verify/` | permis | `403 feature_disabled` |
| `POST staff/`, `DELETE staff/…` | permis | `403 feature_disabled` (le scan l'est aussi) |

`EventsSettings.ticketing_enabled` est un autre réglage : coupé, il n'arrête que les nouvelles commandes, jamais le scan.

### 4.6 Front

`docs/specs/ECA-06-S4-ecrans-controle.md` fait foi pour les écrans.

- `EventCheckIn.tsx` : l'accès dépend de la réponse de `GET check-in/`, plus du profil actif. Le bilan (compteur « entrées / émis ») n'est lu que si le profil actif a `event.view_internal`.
- Fiche gérée : panneau « Équipe de contrôle » si `event.manage_staff` est dans `capabilities` **ou** `restricted_capabilities`, **et** `organizer.type === "ORGANIZATION"` (un prestataire a la capacité dans sa liste, mais la route répond 409).
- Page neuve « Mes contrôles » et son entrée de menu.
- `lib/cache-rules.ts` : ajouter `my-check-ins` à `isTicketingPrivateRequest`, avec son test.

### 4.7 Tests et sécurité

- `events/tests_staff.py` : S4 CA-1 à CA-13, plus : retrait puis réinvitation ; promotion puis retour au rôle `MEMBER` ; organisation suspendue ou en fermeture ; compte sanctionné ; révocation entre la lecture et l'écriture (substituer `authorize_check_in` au second appel) ; désignation d'un autre événement passée à `DELETE`.
- `TEAM_CHANGES_BLOCK` : liste `200`, révocation `204`, ajout `403 DENY_RESTRICTION`. Avec une suspension totale en plus, les trois donnent `DENY_SECURITY` ; éditeur et étranger toujours refusés. Test statique : `ignore_restrictions=True` n'apparaît que dans ces deux appels d'`events`.
- Plafond : dernier ajout permis, suivant `409` avec `limit` ; renvoi d'un membre déjà désigné `200` au plafond ; une révocation ou un départ libère une place ; réglage baissé sous le nombre actuel : personne n'est révoqué.
- « Mes contrôles » : événement terminé dans le délai (présent), au-delà (absent), délai modifié ; scan accepté dans tous les cas.
- `ticketing` coupé : le tableau de §4.5, et le billet reste `VALID` après le refus.
- Recherche du nom, de l'e-mail et des montants dans **chaque** réponse servie au contrôleur.
- `identity` : tests des deux lectures (membre retiré, compte inactif, autre organisation, nombre de requêtes).

| Risque | Parade |
|---|---|
| Seconde source de droit oubliée ou élargie | `authorize_check_in` seul lecteur des désignations ; test statique |
| Droit conservé après un départ | contrôle à la lecture, `assigned_at >= joined_at` |
| Découverte de comptes ou d'événements | 400 unique, 404 neutre |
| Mesure d'équipe contournée | l'ajout ne reçoit jamais `ignore_restrictions` ; test statique |
| Contrôleur qui déduit les ventes | ni `issued` ni bilan dans `CheckInInfo` ; `verify` garde son quota horaire |

---

## 5. Demandes à dev-A, prêtes à envoyer

**D1 — `common/seed_demo` et `moderation/setup_roles` (S1, après fusion de S1a ; bloque S1b)**
> S1a est fusionné. Merci d'adapter : (1) `demo_data.EVENTS`, une clé `category` par événement (`concert` : `culture-divertissement` ; `numerique` et `atelier` : `formation-atelier` ; `defile` : `culture-divertissement` ; `lecture` : `cause-association` ; `salon` : `business-networking`) ; (2) `seed_demo` : `call_command('seed_event_categories', verbosity=0)` après `seed_catalog`, et `'category_id': events_services.get_category_id_by_slug(spec['category'])` dans l'appel à `create_event` ; (3) `setup_roles`, `ADMINISTRATOR_EXTRA_PERMISSIONS` : `'events.eventcategory': ['view', 'add', 'change', 'delete']`. J'attends ton message avant de rendre la catégorie obligatoire à la publication. Facultatif : `authorize_on(…, 'offer.publish')` de `_events` peut devenir `'event.publish'`.

**D2 — `platform_core/catalog.py` et `home/events.py` (S7, ne bloque pas)**
> Merci de déclarer `EventType('events.event_unlisted', emitter_pending=True)`, charge utile `event_id` et `reason` (`trashed` en S7, `private` en S6), et un abonné `home.invalidate_on_event_unlisted` qui vide le bloc `events`. Autorises-tu dev-B à retirer `emitter_pending` dans le commit qui émet l'événement ? Le test du catalogue l'exige.

Sans D2, S7 se livre sans émettre l'événement : l'accueil se met à jour à l'expiration de son cache (60 s).

**D3 — Informations, sans action**
> (a) `EventCard`, donc le bloc événements de l'accueil, gagne `category` (objet ou `null`). (b) `events` utilise `catalog.services.normalize_key` : merci de la garder accessible. (c) `common/tests.py` reçoit une ligne `EXPECTED_PUBLIC` pour `events/categories/`. (d) ECA-08 : `events.services.get_public_event()` refuse un événement en corbeille ; elle accepte un événement **annulé**, à refuser de ton côté. (e) `capabilities`, `restricted_capabilities` et l'aperçu d'invitation contiennent des codes `event.*`. (f) `platform_core` : S4 ajoute `GET events/manage/<id>/check-in/`, dont le chemin correspond au motif `ticketing`. Le middleware ne bloquant que les écritures, cette lecture reste ouverte, et S4 compte dessus. Merci de me prévenir avant de fermer des lectures ou d'ajouter `verify/` à ce motif : Q-ECA-06-13 n'est pas tranchée.

## 6. Tâches

| ID | Tâche | Agent | Dépend de | En parallèle de |
|---|---|---|---|---|
| S3-B0 | Test de matrice, vert sur le code actuel | dev-backend | — | ECA-17 |
| S3-B1 | Capacités, constantes, tests d'`identity` | dev-backend | S3-B0 | S3-F |
| S3-F | `lib/events.ts`, thème d'accès, libellés, tests | dev-frontend | ce plan | S3-B1 |
| S1-B1 | S1a | dev-backend | ECA-17, S3-B1 | S1-F |
| S1-F | Formulaire, filtre, fiche | dev-frontend | ce plan | S1-B1 |
| S1-B2 | S1b | dev-backend | D1 traité | — |
| S7-B | Corbeille, purge | dev-backend | S1-B1 | S7-F |
| S7-F | Actions, page Corbeille | dev-frontend | S1-F | S7-B |
| S4-U | Écrans « Équipe de contrôle » et « Mes contrôles » : **livrés**, `docs/specs/ECA-06-S4-ecrans-controle.md` | designer-ux | ce plan | S1, S7 |
| S4-B | Désignation, contrôle, lectures d'`identity` | dev-backend | S7-B | S4-F |
| S4-F | Panneau, page, écran de scan | dev-frontend | S4-U, S7-F | S4-B |

`relecteur-code` après chaque tâche ; `auditeur-securite` sur S3-B1 et S4-B ; `qa-testeur` en fin de story. S1-B2 est petite : si D1 tarde, faire S7-B d'abord.

## 7. ADR et points à valider

Aucune décision ne contredit un ADR. Deux amendements courts sont à prévoir, non écrits ici :

- **ADR 0006 §5 et ADR 0011 §4.2** : leurs tables sont dites figées. Y ajouter les sept capacités `event.*` et leur classement.
- **ADR 0006 §6.4** : l'autorisation par objet vient du rôle réel. S4 ajoute une seconde source, limitée au scan d'un événement. À écrire **avant S4-B**. La table `RoleAssignment` (ADR 0010 §4.8) reste non livrée.

Tranché par le chef de projet le 24/12/2026 (§4 amendé en conséquence) :

1. `event.manage_staff` retirée sous `TEAM_CHANGES_BLOCK` ; liste lisible et révocation permise (§4.4).
2. `MEMBER` non désigné : 404 au scan, au lieu de 403 (§4.3).
3. La personne désignée n'est pas notifiée. « Mes contrôles » suffit en V1.
4. Plafond de désignations et durée d'affichage après la fin : réglages d'`EventsSettings` (§4.1).

Toujours ouvertes : Q-ECA-06-8 (contrôleurs extérieurs) et Q-ECA-06-13 (scan quand la vente est coupée, en fermeture ou en suspension).
