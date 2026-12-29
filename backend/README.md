# Backend Connecte+ : notes Docker

Base SQLite seule (ADR 0001). Voir `CLAUDE.md` section 7 pour les commandes hors Docker.

## Prérequis et dépendances (SEC-DJ52, ADR 0014)

- Django 5.2 LTS. Python 3.11 au minimum (référence du projet : 3.12), SQLite 3.31 au minimum.
- Installation, depuis `backend/` (PowerShell ou bash) : `pip install -r requirements.txt -c constraints.txt`. `constraints.txt` fige les dépendances transitives : le mettre à jour avec `requirements.txt`.
- Environnement créé avant cette version : le recréer (`python -m venv`) plutôt que de le mettre à jour.
- Si `pip` échoue avec `CERTIFICATE_VERIFY_FAILED` (Windows, `pip` 24.0 d'un environnement neuf) : utiliser un `pip` 24.2 ou plus récent, par exemple celui d'un autre environnement avec `pip --python <interpréteur cible> install ...`. Ne pas désactiver la vérification TLS (`--trusted-host`).

## Données persistantes sous Docker

| Volume | Contenu |
|---|---|
| `backend_data` | base SQLite (`/app/data/db.sqlite3`), partagée par `backend` et `cron` |
| `backend_media` | médias publics |
| `backend_private` | pièces KYC (`/app/private_media`), service `backend` uniquement |

Attention :
- `docker compose down -v` supprime ces volumes : la base SQLite et les pièces KYC sont détruites de façon irréversible. Utiliser `docker compose down` sans `-v` pour un simple arrêt.
- Le `db.sqlite3` présent dans le dossier `backend/` de l'hôte n'est pas utilisé dans Docker (le compose impose `DB_NAME=data/db.sqlite3` sur le volume). La base Docker est donc distincte de celle du développement local.

## Versionnement de l'API et pagination (L0-11, ADR 0007)

- Toutes les routes REST sont sous `/api/v1/` (ex. `/api/v1/accounts/login/`) ; l'ancien préfixe `/api/` répond 404 (pas de redirection). Les WebSocket `/ws/` sont inchangés.
- Pagination : `?page_size=` est accepté mais plafonné (`API_MAX_PAGE_SIZE`, 100) ; valeur nulle, négative ou non numérique : taille par défaut (`API_PAGE_SIZE`, 20).

## Documentation OpenAPI (L0-11b, ADR 0007)

- Schéma : `GET /api/v1/schema/` (OpenAPI 3, JSON ou YAML selon `Accept`), public (structure seule).
- Interface Swagger : `GET /api/v1/docs/`, **uniquement avec `DEBUG=True`** (assets CDN) ; absente en production.
- Fichier : `python manage.py spectacular --file schema.yml --validate` (base migrée requise ; ne pas pointer vers `db.sqlite3` de travail si l'on veut l'éviter : `DB_NAME` absolu vers un fichier temporaire).

## Données de départ

Après `migrate` sur une base vierge :

```bash
python manage.py setup_roles     # groupes Modérateur et Administrateur
python manage.py seed_catalog    # villes, communes, catégories, produits interdits
python manage.py seed_event_categories    # catégories d'événements
```

`seed_catalog` lit `apps/catalog/seed/initial_catalog.json` (ou un autre fichier via `--file`). Il est idempotent : il crée ce qui manque et ne modifie jamais l'existant. Les valeurs se gèrent ensuite dans le back-office ; ne pas l'ajouter au démarrage du conteneur, il recréerait les entrées supprimées par l'administration. Mêmes règles pour `seed_event_categories` (`apps/events/seed/initial_categories.json`), à lancer une fois par environnement.

## Après déploiement : réglages à ligne unique (ECA-03 Q1)

Les réglages du back-office (`*Settings`) n'ont qu'une ligne, de clé fixe. Avant ECA-03 Q1, le bouton « Ajouter » de l'admin pouvait créer une ligne de clé aléatoire, jamais lue par l'application (ligne orpheline : le réglage saisi restait sans effet). Le contrôle Django `common.W001` (affiché par `migrate` et `python manage.py check --database default`) liste les réglages qui en ont encore. Au back-office, la ligne fixe ne peut être créée (bouton « Ajouter ») que si elle manque et par un compte qui a le droit de modifier ce réglage ; ouvrir une page n'écrit rien.

Une fois, sur chaque base existante (développement, démonstration, production), après `migrate`, **toujours d'abord en simulation** :

```bash
python manage.py repair_singleton_settings --dry-run                                  # n'écrit rien ; aucun acteur requis
python manage.py repair_singleton_settings --dry-run --actor admin@exemple.cd          # vérifie aussi les droits de l'acteur
python manage.py repair_singleton_settings --actor admin@exemple.cd                   # écrit
```

- **`--actor <e-mail>` est obligatoire pour toute écriture** (seul `--dry-run` s'en passe). Le compte doit exister, être actif, faire partie du personnel (`is_staff`) et avoir la permission `change_<modèle>` de chaque réglage écrit, plus, champ par champ, le même droit qu'au back-office : les seuils de revue de création d'`IdentitySettings` (`max_memberships_hard_limit`, `org_creation_review_*`) exigent `identity.change_creation_review_settings`, détenue par le groupe « Vérification » (un superutilisateur hors de ce groupe est refusé, ADR 0010 D8). Sinon : refus, rien n'est écrit. Il est l'acteur de chaque entrée du journal d'audit (son e-mail n'y est jamais copié). **Cet acteur est déclaré, non authentifié** : la commande ne demande aucun mot de passe, elle fait confiance à la personne qui a accès au serveur. Pour recouper la déclaration, chaque entrée enregistre aussi le compte système et le nom de la machine qui ont lancé la commande.
- **Changements sensibles** (liste complète : `SENSITIVE_CHANGES` dans `apps/common/singletons.py`). Ils sont affichés en tête de la simulation et refusés sans l'option explicite `--allow-sensitive` :
  - tout changement, dans un sens ou dans l'autre, des interrupteurs des paiements, des dons, de la billetterie, des abonnements, des promotions et des quotas (`enforce_quotas`) ;
  - fin du double contrôle des remboursements (`refund_four_eyes`), ouverture des canaux Appel / WhatsApp des organisations (`org_phone_channels_enabled`), fin du justificatif exigé pour un changement de nom d'affichage, seconde authentification du personnel valable plus longtemps ;
  - position plus précise ou seuil d'anonymat plus bas (`grid_km`, `distance_step_km`, `provenance_min_count`), comptes considérés « nouveaux » moins longtemps (`new_account_hours`) ;
  - révélation des numéros plus permissive (plafonds, seuil et fenêtre de détection des abus), tolérance des webhooks plus large ;
  - purge avancée (`trash_retention_days`, `kyb_file_retention_days` y compris depuis 0 = illimité, `invitation_history_days`, `unique_view_retention_days`), activation ou raccourcissement de la dormance, de la restriction et de l'archivage des organisations orphelines, délai de fermeture raccourci ;
  - tout changement de l'adresse publique du site (`public_site_url`).
- Tout est d'abord simulé (modèle, clé, validation, droits, changements sensibles) : un refus n'écrit rien. Puis tout s'exécute dans une seule transaction (tout ou rien). La ligne fixe et l'orpheline sont relues sous verrou (`select_for_update`) juste avant l'écriture (passe automatique, `--adopt` et `--discard`) : les valeurs journalisées sont celles qui sont effectivement remplacées ou supprimées.

Passe automatique, pour chaque réglage : si la ligne de clé fixe manque et qu'une seule orpheline existe, ses valeurs deviennent celles de la ligne fixe **par le même chemin que `--adopt`** (validation du modèle, son `save()` et ses crochets, crochet de l'admin, droits de l'acteur, changements sensibles), puis l'orpheline est supprimée (entrée `SETTINGS_SINGLETON_REPAIRED`, chaque champ « valeur par défaut -> valeur de l'orpheline » : tant que la ligne fixe manque, l'application lit les valeurs par défaut). Si la ligne fixe et des orphelines coexistent (`CONFLICT`), s'il y a plusieurs orphelines sans ligne fixe (`AMBIGUOUS`) ou si les valeurs de l'orpheline sont refusées par le modèle (`INVALID`), rien n'est écrasé ni choisi : la commande affiche les valeurs de chaque ligne (aussi avec `--dry-run`) et la commande à lancer pour trancher. Si une requête crée la ligne fixe pendant la réparation, ce réglage est classé `CONFLICT` sans arrêter les autres. La commande est idempotente (un second passage ne fait rien).

Trancher un cas (options répétables) :

```bash
python manage.py repair_singleton_settings --dry-run --adopt visibility.RankingSettings=<clé>   # montre « ancienne -> nouvelle » par champ
python manage.py repair_singleton_settings --actor admin@exemple.cd --adopt visibility.RankingSettings=<clé>
python manage.py repair_singleton_settings --actor admin@exemple.cd --discard moderation.ModerationSettings=<clé>
python manage.py repair_singleton_settings --actor admin@exemple.cd --allow-sensitive --adopt payments.EntitlementsSettings=<clé>
```

- `--adopt app.Modele=<clé>` : les valeurs de l'orpheline remplacent celles de la ligne fixe (créée au besoin), enregistrée par le `save()` du modèle après validation ; le crochet de l'admin est appelé s'il existe (ex. recalcul du classement pour `RankingSettings`) ; chaque champ est journalisé « ancienne -> nouvelle » (`SETTINGS_ORPHAN_ADOPTED`), puis l'orpheline est supprimée. Si la ligne fixe est créée par une autre requête entre la lecture et l'écriture, la commande s'arrête sans rien écrire (« ligne unique créée entre-temps ») : la relancer.
- `--discard app.Modele=<clé>` : l'orpheline est supprimée, ses valeurs journalisées (`SETTINGS_ORPHAN_DISCARDED`). La ligne fixe n'est jamais supprimée.
- Un réglage visé par `--adopt` ou `--discard` n'est jamais traité par la passe automatique dans le même lancement : la commande le signale seulement. S'il reste une orpheline (par exemple après `--discard` d'une orpheline sur deux), relancer avec `--dry-run` pour décider de la suivante. `--dry-run` annonce ainsi exactement ce que le lancement réel écrira.

Ces entrées du journal ont pour acteur le compte de `--actor` ; leur détail commence par `origine=commande repair_singleton_settings ; compte système=… ; machine=…` et mentionne tout changement sensible autorisé. Au back-office, une orpheline reste consultable en lecture seule ; enregistrer une orpheline par le code lève `OrphanSettingsRowError`.

Contrôles des quotas de plans (`payments.W001` configuration incomplète, `payments.W002` valeurs provisoires en production) : ils lisent la base, donc ne s'affichent qu'avec `migrate` ou `python manage.py check --database default`.

## Tests

```bash
python manage.py test apps
```

`manage.py test` charge automatiquement `backend/settings_test.py` : pas de `.env` ni de `DEBUG=True` nécessaires, redirection HTTPS désactivée, hachage MD5 (tests uniquement), stockages dans un dossier temporaire. Comptez quelques dizaines de secondes. Ces réglages ne se chargent que par `manage.py test` (ils lèvent `ImproperlyConfigured` ailleurs) et fixent eux-mêmes les variables d'environnement lues par `settings.py`, pour qu'un `.env` local ne change pas le résultat.

## Limitation de débit derrière Nginx

Définir `NUM_PROXIES=1` (et `BEHIND_PROXY=True`) en production derrière Nginx, avec `proxy_set_header X-Forwarded-For $remote_addr;` et `proxy_set_header X-Forwarded-Proto $scheme;` : sans cela, tous les clients partagent l'IP du proxy ou l'en-tête devient falsifiable. Le cache de production devra être partagé entre processus (LocMem est local à chaque processus). Les marqueurs financiers et anti-gonflage utilisent le cache nommé `shared` (table de base `django_cache`) : lancer `python manage.py createcachetable` après `migrate` (voir `docs/CACHE_PARTAGE.md`). `EVENTS_TICKET_SECRET` est obligatoire hors dev/test (contrôle `events.E001`). `TENDER_ENCRYPTION_KEYS` et `TENDER_ENCRYPTION_ACTIVE` le sont aussi (contrôle `tenders.E001`, voir « Chiffrement des soumissions d'appels d'offres » ci-dessous).

### NUM_PROXIES (obligatoire hors développement)

Derrière Nginx : `NUM_PROXIES=1` et `BEHIND_PROXY=True` dans l'environnement, avec dans Nginx :

```nginx
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Forwarded-Proto $scheme;
```

`$remote_addr` (et non `$proxy_add_x_forwarded_for`) écrase tout en-tête envoyé par le client : l'IP lue par les limites de débit n'est alors pas falsifiable. Un contrôle Django (`common.E001`, exécuté par `check`, `migrate`, `runserver`...) échoue si `DEBUG=False` et `NUM_PROXIES=0`.

### Déconnexion, CORS et filtres (L0-19)

- `POST /api/v1/accounts/logout/` est public (sans jeton d'accès) : le refresh du corps est mis sur liste noire. Réponse 200 identique pour un jeton forgé, expiré ou déjà révoqué ; 400 si `refresh` est absent ; limite `logout` de 60/h par IP. `logout-all/` reste authentifié.
- `Retry-After` est exposé aux appels inter-origines (`CORS_EXPOSE_HEADERS`) pour que le front lise les 429.
- `GET /api/v1/marketplace/posts/<uuid>/` renvoie au vendeur authentifié toutes ses offres (pause, vendue, expirée, masquée par la modération, corbeille) ; le public et les tiers ne voient que les offres actives. Les vues du vendeur sur sa propre offre ne sont pas comptées. Une offre masquée porte `is_hidden_by_moderation: true`.
- Limite `logout` par IP : derrière un NAT partagé (opérateur mobile, bureau), plusieurs utilisateurs comptent pour une seule IP et peuvent recevoir un 429. Sans conséquence : le front vide sa session locale de toute façon, seule la mise sur liste noire du refresh est différée (il expire seul au bout de 7 jours).
- `GET /api/v1/marketplace/posts/<uuid>/` renvoie `Cache-Control: private` à un utilisateur authentifié et `Vary: Authorization` dans tous les cas (réponse propre à l'utilisateur : favori, masquage). `is_hidden_by_moderation` n'est présent que dans la réponse au vendeur de l'offre.
- En-têtes de cache : `ApiCacheHeadersMiddleware` pose `Vary: Authorization` sur toute réponse de `/api/v1/` et `Cache-Control: private` si la requête porte un jeton ou si la réponse pose un cookie (`anon_id`).
- Vie privée (L0-10a-a) : aucune réponse d'API n'expose le téléphone ni l'e-mail d'un autre utilisateur (`seller.phone` a disparu de l'offre). Le numéro ne sortira que par l'action de contact (L0-10a-c). `apps/common/tests_privacy.py` parcourt toutes les routes GET (anonyme, tiers, contrepartie, vendeur, modérateur) et échoue à la moindre clé ou valeur `phone`/`email` hors `/api/v1/accounts/me/`.
- Inscription et changement de numéro (`POST register/`, `PATCH me/`) : l'erreur `phone` « déjà utilisé » n'existe plus ; un numéro pris donne la même réponse qu'un code faux (`otp_code : Code invalide ou expiré.`). L'e-mail garde l'erreur d'unicité (dette, ADR 0002) ; limites `register` 20/h par IP et `profile_write` 30/h par utilisateur (60/h par IP).
- Organisations (L0-09g, ADR 0006 §9.2) : `GET /api/v1/accounts/organizations/` remplace `businesses/` (supprimé, 404). Liste publique paginée, filtres `search` (100 caractères au plus), `org_type`, `claim` (ex. `RCCM_VERIFIED`) et `fully_verified=true|false` ; toute valeur invalide donne un 400. Aucune donnée personnelle ni NIF. `POST organizations/` (téléphone de connexion vérifié exigé, 5 créations par jour), `GET organizations/<uuid>/internal/`, `PATCH organizations/<uuid>/`, `POST .../archive/`, `POST .../leave/` et `GET organizations/limits/`. L'en-tête `X-Context` est ignoré sur ces routes.
- `register/` et `me/` n'ont plus de `user_type` ni de `business_profile` (un ancien client qui les envoie encore n'a aucun effet) ; `phone_verified` est exposé en lecture seule.
- Contraction du modèle « compte entreprise » (L0-09 T9-2) : les comptes entreprise ont été convertis en organisations (`identity 0011`, `marketplace 0010`, `visibility 0006`, `reviews 0006`, `moderation 0005`) puis les vestiges retirés (`identity 0012` à `0014`, `marketplace 0011` et `0012`, `visibility 0007` et `0008`). Chaque migration de contraction commence par une garde qui échoue si la conversion n'a pas eu lieu. Leur retour arrière ne recrée que le schéma (tables et colonnes vides) : seule la restauration d'une copie de base restitue les données. Routes `kyc/documents/` (liste, dépôt, suppression) : 404 ; les pièces se déposent par `organizations/<uuid>/kyc/documents/`. `LegacyAccountMapping` et `Organization.legacy_business_profile_id` sont conservés jusqu'à la réinitialisation de fin de projet.

## Chiffrement des soumissions d'appels d'offres (ECA-02, ADR 0013)

Les montants, devises, notes et PDF des soumissions sont chiffrés au repos (AES-256-GCM par enveloppe : une clé de données par soumission, enveloppée par une clé maître versionnée). Les données associées lient chaque chiffré à sa soumission, à son appel et au contexte soumissionnaire : un chiffré recopié sur une autre ligne ne se déchiffre pas.

**Clés.** `TENDER_ENCRYPTION_KEYS` (« v2:<base64>,v1:<base64> ») et `TENDER_ENCRYPTION_ACTIVE` sont obligatoires hors dev/test (contrôle `tenders.E001`). `TENDER_ENCRYPTION_ACTIVE` doit être explicite en production. Générer une clé : `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`. Le contrôle refuse une clé à faible entropie, une clé faite uniquement de caractères imprimables (phrase de passe), deux versions identiques, et toute clé reprise de `SECRET_KEY`, `SOCIAL_TOKEN_KEY` ou `EVENTS_TICKET_SECRET` (valeur brute, décodée en base64 standard ou URL, ou leur SHA-256). En dev et test, sans `TENDER_ENCRYPTION_KEYS`, la clé est dérivée de `SECRET_KEY` : changer `SECRET_KEY` rend les données de développement illisibles. La perte des clés est irrécupérable : les sauvegarder séparément de la base et des fichiers.

**Migration d'une base existante.** `python manage.py migrate tenders 0003`, `python manage.py encrypt_tender_submissions [--dry-run]`, puis `python manage.py migrate`. Les dépôts restent ouverts pendant la fenêtre : les nouveaux dépôts sont chiffrés dès la 0003 ; seules les anciennes soumissions pas encore traitées sont illisibles (voir « Réponses de l'API »). La migration 0004 refuse de supprimer les colonnes en clair s'il reste une ligne non chiffrée, ou une ligne qui a une clé de données mais un contenu chiffré vide (message distinct). Après la 0004 : `VACUUM` sur la base SQLite (`sqlite3 db.sqlite3 "VACUUM;"`, application arrêtée) ; purger les sauvegardes de base antérieures à la migration ; supprimer de façon sécurisée les anciens PDF en clair (le dossier `private_media/documents/bids/` ne doit plus contenir de `.pdf` ; `rotate_tender_keys --report` liste les fichiers qu'aucune soumission ne référence). Retour arrière (dev et test seulement, refusé ailleurs avant toute modification du schéma) : `python manage.py migrate tenders 0003` recrée les colonnes vides, puis `python manage.py encrypt_tender_submissions --reverse --yes`.

**Réponses de l'API.** Une soumission illisible (ligne non chiffrée, clé maître absente ou différente, contenu altéré) n'interrompt pas la lecture : les listes (`/api/v1/tenders/organizations/<org>/tenders/<appel>/submissions/` côté émetteur, `/api/v1/tenders/submissions/mine/` côté soumissionnaire) **et** la consultation d'une seule soumission (`GET /api/v1/tenders/<appel>/my-submission/`) répondent 200 avec `amount`, `currency` et `note` à `null` et `unreadable: true` (`false` sur les lignes saines). Seul le téléchargement du document répond 503 `submission_unreadable`. Le téléchargement accepte `Accept: application/pdf` seul comme `application/pdf, application/json` (jamais de 406) : succès en PDF, erreurs (401, 404, 503) toujours en JSON. La cause (`legacy` : ligne non chiffrée ; `cle` : clé de données non désenveloppable, clé maître absente, différente ou enveloppe altérée ; `etiquette` : contenu ou fichier altéré) n'est écrite que dans le journal d'audit (`TENDER_DECRYPT_FAILED_OWN`, `_RECEIVED` ou `_DOCUMENT`, avec l'acteur ; une entrée au plus par acteur, soumission et usage et par minute), jamais dans l'API.

**Rotation simple.** `python manage.py rotate_tender_keys [--dry-run|--report]` réenveloppe les clés de données sous la clé active sans toucher aux fichiers : suffit pour retirer une ancienne clé maître non compromise. `--report` affiche le décompte par version, puis le nombre et la liste des fichiers de `bids/` qu'aucune soumission ne référence.

**Rotation complète (`--full`, clé maître compromise).** La rotation simple laisserait valable, pour qui détient l'ancienne clé et une ancienne copie des données, la clé de données qu'elle protégeait. Procédure :

1. Générer une nouvelle clé ; déployer `TENDER_ENCRYPTION_KEYS=v2:<nouvelle>,v1:<ancienne>` et `TENDER_ENCRYPTION_ACTIVE=v2` sur **le serveur web (Daphne) et le cron** (même environnement), puis les redémarrer.
2. `python manage.py rotate_tender_keys --full` : nouvelle clé de données par soumission, blob et fichier réécrits. Une soumission remplacée pendant la rotation est laissée telle quelle (« modifiées pendant la rotation » : le nouveau dépôt a déjà sa propre clé de données).
3. Application arrêtée : `VACUUM` sur la base SQLite (`PRAGMA secure_delete` est actif sur toutes les connexions, `VACUUM` reconstruit en plus le fichier), puis redémarrage.
4. Purger les sauvegardes de base et de fichiers antérieures à la rotation : elles contiennent les anciennes clés de données enveloppées par la clé compromise.
5. `rotate_tender_keys --report`, application arrêtée : supprimer de façon sécurisée les `.enc` listés comme non référencés (anciens fichiers dont la suppression après validation a échoué ; elle est journalisée sans interrompre la commande).
6. Retirer l'ancienne clé de l'environnement (web et cron) quand `--report` affiche 0 pour son ancienne version et 0 fichier non référencé.

**Copies temporaires en clair (limite).** La base et le stockage privé ne reçoivent jamais le clair, mais un PDF de plus de 2,5 Mo (`FILE_UPLOAD_MAX_MEMORY_SIZE`, non modifié) transite par un fichier temporaire de Django (`TemporaryFileUploadHandler`, répertoire `FILE_UPLOAD_TEMP_DIR` ou, à défaut, celui du système, `TMPDIR`), effacé en fin de requête sans réécriture, et Nginx peut tamponner le corps de la requête sur disque. Consigne d'exploitation : placer le répertoire temporaire du processus Daphne (`TMPDIR`) et `client_body_temp_path` de Nginx sur un **tmpfs** (mémoire, sans échange sur disque non chiffré). Au téléchargement, le PDF déchiffré est servi avec `X-Accel-Buffering: no` : Nginx le relaie sans l'écrire dans `proxy_temp_path`. Si l'en-tête est ignoré (`proxy_ignore_headers X-Accel-Buffering`, autre proxy), placer aussi `proxy_temp_path` sur tmpfs, ou mettre `proxy_max_temp_file_size 0;` sur la route `/api/v1/tenders/submissions/`. Contrepartie : sans tampon disque, la connexion vers Daphne reste ouverte tant que le client n'a pas tout reçu (un client lent occupe plus longtemps le serveur ; le PDF, 20 Mo au plus, est de toute façon entièrement en mémoire côté application).

## Envois de fichiers et tâches planifiées

- **Taille des envois** : Django borne le corps hors fichiers (`DATA_UPLOAD_MAX_MEMORY_SIZE`, 1 Mo par défaut, réglable par `DATA_UPLOAD_MAX_MEMORY_KB`), le nombre de fichiers par requête (`DATA_UPLOAD_MAX_NUMBER_FILES = 10`) et chaque image (`PROFILE_IMAGE_MAX_MB`, `PROFILE_IMAGE_MAX_PIXELS`, 16 Mpx, mêmes plafonds pour les photos d'offres). Nginx doit aussi borner le corps total avant Django : `client_max_body_size 12m;` (8 photos de 5 Mo ne passent pas d'un seul envoi : le plafond protège le serveur, les photos s'envoient en plusieurs requêtes).
- **Vues uniques** : la commande `purge_offer_views` (quotidienne, voir `cron/crontab`) supprime les vues uniques plus anciennes que la durée réglée dans le back-office (Paramètres de visibilité, 2 jours par défaut ; durée définitive à fixer avec LEG-PRV).
- **Fuseau** : `TIME_ZONE = 'Africa/Kinshasa'`, `USE_TZ = True`. Les dates JSON portent le décalage (`+01:00`).

## Structure des modules (ADR 0002)

Un domaine par app dans `apps/` ; clés UUID (`common.models.BaseModel`) ; aucune clé étrangère entre domaines (sauf vers l'utilisateur) ; un domaine lit un autre uniquement par son `services.py`.

| Module | Contenu |
|---|---|
| `common` | classe abstraite UUID, pagination, utilitaires, contrôle des frontières (pas de modèle concret) |
| `identity` | utilisateur, OTP, fiche entreprise (transitoire), pièces KYC, sessions |
| `catalog` | villes, communes, catégories, produits interdits (référentiels configurables) |
| `marketplace` | offres, photos, favoris, contacts, propositions d'échange |
| `visibility` | compteurs journaliers, vues uniques, réglages du classement (`RankingSettings`) |
| `reviews` | avis après contact (deux notes, preuve de contact), réglages `ReviewSettings` ; ni Trust Score ni `Deal` (retirés par L0-07) |
| `messaging` | conversations et messages |
| `notifications` | notifications |
| `moderation` | signalements, sanctions, journal d'audit (`record_audit`) ; cibles par `target_type` + `target_id` |
| `payments` | gelé (L0-13), refonte en L1-12 |
| `platform_core` | outbox des événements de domaine (`OutboxEvent`, `OutboxDelivery`), registre d'abonnés, diffusion et purge ; ne dépend que de `common` |

**Contrôle des frontières.** `common.tests.DomainBoundariesTests` (analyse `ast`, `common/boundaries.py`) tourne dans `manage.py test apps` et dans la CI : aucun import de modèle d'un autre domaine (imports directs, relatifs, `get_model`, `import_string`), aucune clé étrangère ou many-to-many hors utilisateur, aucune clé générique, aucune dépendance de migration entre domaines hors `identity`. Tout nouveau domaine doit être ajouté à `ALL_DOMAINS` dans ce fichier de tests (un test le rappelle). `import-linter` n'est pas utilisé : il ne voit pas les chargements dynamiques et n'apporte rien de plus.

**Cibles de modération.** `moderation` résout `target_type` (`offer`, `user`, `review`, `message`) via `get_report_labels(ids)` du `services.py` de chaque domaine (registre `TARGET_RESOLVERS`). Un nouveau type signalable ajoute une entrée à ce registre et cette fonction à son domaine.

## Événements de domaine (outbox, ADR 0003)

Un domaine ne modifie pas un autre domaine : il écrit son changement **et** un événement (`platform_core.services.publish_event`, refusé hors `transaction.atomic()`) dans la même transaction. Les abonnés (`apps/<domaine>/events.py`, enregistrés par `AppConfig.ready()`) sont appelés ensuite par `dispatch_outbox`, avec reprise (attente 30 s x 2^n, plafonnée à 1 h, 8 tentatives puis `dead`), exactement une fois par abonné. La diffusion est aussi tentée tout de suite après validation de la transaction (`OUTBOX_INLINE_DISPATCH`, vrai par défaut, faux en test) ; le cron est le filet de sécurité.

| Type d'événement | Émetteur | Abonnés | Contenu de la charge utile |
|---|---|---|---|
| `marketplace.contact_recorded` | marketplace | `messaging.open_contact_conversation`, `notifications.notify_contact` | identifiants (contact, offre, vendeur, expéditeur), `channel` (`MESSAGE`, `CALL`, `WHATSAPP`) et titre public de l'offre ; ni message ni nom |
| `marketplace.exchange_proposed` | marketplace | `messaging.open_exchange_conversation`, `notifications.notify_exchange` | idem (`proposal_id`) |
| `marketplace.offer_expiring_soon` (v2) | marketplace | `notifications.notify_offer_expiration` | offre, titre, contexte vendeur (`seller_context_type/id`), échéance ; destinataires (`offer.edit`) résolus à la livraison |
| `visibility.offer_viewed` | visibility | `marketplace.sync_offer_views` | offre, date |
| `visibility.offer_shared` | visibility | `marketplace.sync_offer_shares` | offre, date |
| `visibility.ranking_settings_changed` | visibility (admin) | `marketplace.refresh_scores_after_ranking_change` | liste des champs modifiés ; recalcul idempotent des scores |
| `reviews.review_posted` (v3) | reviews | `notifications.notify_review_posted` | auteur, contexte vendeur (`seller_context_type/id`), identifiants et titre public de l'offre ; plus de `recipient_id` : destinataires (`review.reply`) résolus à la livraison ; nom de l'auteur et extrait relus à la diffusion |
| `reviews.review_replied` | reviews | `notifications.notify_review_reply` | identifiants, contexte vendeur et titre public de l'offre ; l'auteur de l'avis voit le nom du vendeur (organisation, prestataire, personne), jamais celui du membre |
| `identity.membership_changed` | identity | `notifications.notify_membership_change`, `notifications.purge_context_notifications` | organisation, compte concerné, type de changement, rôles, auteur ; ni nom ni coordonnée ; la révocation supprime les notifications de l'organisation du membre |
| `identity.seller_context_status_changed` | identity | `marketplace.sync_seller_visibility`, `notifications.notify_organization_status` | contexte, motif normalisé, auteur ; propriétaires et administrateurs prévenus (organisation seulement) |
| `identity.organization_verification_changed` | identity | `notifications.notify_kyb_decision` | organisation, type de pièce, décision ; ni motif ni décideur |
| `reviews.crossed_reviews_detected` (v2) | reviews | `moderation.file_crossed_reviews_report` | avis, deux comptes, `reviews_count` (couples auteur-offre), fenêtre en jours |

Ajouter un événement : déclarer le type dans `platform_core/catalog.py`, publier avec `publish_event('<domaine>.<fait>', ...)` (type littéral), écrire l'abonné idempotent dans `events.py` du domaine récepteur (il n'appelle que des `services.py`). Un contrôle Django (`platform_core.E001`/`E002`) et des tests de frontières vérifient le catalogue, les émetteurs et les abonnés. Le `name` d'un abonné est stocké en base : ne jamais le renommer sans migration.

Exploitation : `python manage.py dispatch_outbox --stats` (décomptes ; code de sortie 1 s'il existe une livraison `dead`), `--requeue <id|dead>` (relance journalisée dans l'AuditLog, comme l'action « Relancer » de l'admin Django, qui n'affiche pas les charges utiles). `purge_outbox` supprime les événements traités après 7 jours (`OUTBOX_RETENTION_DAYS`) et en échec définitif après 30 jours (`OUTBOX_DEAD_RETENTION_DAYS`). En test, utiliser `apps.platform_core.testing.dispatch_outbox_now()` pour diffuser de façon synchrone.

**Vérification manuelle de la concurrence** (hors `manage.py test`, la base de test en mémoire n'accepte pas les accès parallèles) : `SECRET_KEY=... NUM_PROXIES=1 python scripts/check_outbox_concurrency.py --events 60 --workers 3`. Elle sème une base SQLite temporaire, lance plusieurs `dispatch_outbox` en parallèle et vérifie l'absence de doublon, de perte et de « database is locked ». À refaire après toute modification de `platform_core/services.py` et avant le passage à MySQL.

Les totaux `views_count` et `shares_count` d'une offre sont recalculés à la source : **les compteurs journaliers de `visibility` sont la seule source** (pas de `max()` avec la valeur stockée ; une valeur divergente est écrasée au prochain événement) : la valeur `shares_count` renvoyée par l'endpoint de partage est « au mieux » (à jour dans le cas normal, sinon le total précédent).

## Avis, notes et réglages (L0-07, ADR 0004)

- **Pas de score de confiance** (règle 4). Les moyennes ne sont jamais stockées : `reviews.services.get_offer_ratings` et `get_seller_ratings` les calculent à la lecture (somme et nombre en base, arrondi à une décimale, demi supérieur) ; une moyenne est `null` sous `ReviewSettings.min_reviews_to_display`, le nombre d'avis reste exact ; un avis masqué sort de toutes les notes. Les offres portent `offer_rating` et `seller_rating` (`{average, count}`), jamais fusionnés.
- **Un avis = un visiteur, une offre** (unicité `(auteur, offre)` en base) ; il note l'offre et son vendeur, après une prise de contact (`marketplace.get_review_contact`, tous canaux). La note vendeur qui compte est la dernière non masquée de chaque auteur pour un même vendeur : drapeau `counts_for_seller` recalculé par `reviews.services.reconcile_seller_flag` (couche service, pas de contrainte conditionnelle).
- **Droit d'avis et garde-fous (L0-10, T3).** `GET /api/v1/interactions/reviews/eligibility/?post=<uuid>` (authentifié, portée `review_eligibility`) renvoie `{can_review, reason, available_at, review_id}` ; `reason` : `own_offer`, `no_contact`, `contact_rejected`, `already_reviewed`, `recently_deleted`, `offer_unavailable`, `too_early` (avec `available_at` = plus ancien contact + `delay_after_contact_hours`, borne incluse). Une offre inconnue ou non publique que l'appelant n'a pas contactée répond le même 404 `offer_not_found`. `POST /reviews/` applique la même évaluation (`reviews.services.assess_eligibility`) : 403 `own_offer`, `not_eligible`, `contact_rejected`, `review_too_early` ; 404 `offer_not_found` (offre inconnue, ou non publique sans contact) ; 409 `already_reviewed`, `review_recently_deleted`, `offer_unavailable` ; 429 `daily_limit` (puis throttle `review`, 429 `throttled`). Les canaux MESSAGE, CALL et WHATSAPP comptent tous comme preuve de contact.
- **Contact fictif.** Le vendeur concerné signale un avis avec `POST /api/v1/moderation/reports/` (`target_type=REVIEW`, `reason=CONTACT_FICTIF`) : 403 `not_seller` pour tout autre appelant, 400 `invalid_reason` hors avis, 409 `duplicate_report` s'il existe un signalement ouvert. Le dépôt est journalisé (`CONTACT_FICTIF_REPORTED`), entre dans la file de modération (statut « en attente », compteur du tableau de bord) et gèle l'avis pour son auteur sans le masquer. Quand le modérateur le « résout » (API ou admin), `moderation.services.apply_resolution` appelle `reviews.services.reject_fictitious_contact` : l'avis est masqué (`REVIEW_HIDDEN`), l'auteur ne peut plus le supprimer ni en écrire un autre pour l'offre (`contact_rejected`). Un rejet laisse l'avis intact. Aucun effet sur le classement (règle 4).
- **Champs du recours (L0-20).** Pour l'auteur de l'avis seulement (`is_mine`), la lecture d'un avis expose `contest_report_id` (signalement « contact fictif » ouvert, sinon `null`), `contest_responded` et `can_delete` (faux si avis masqué, réponse du vendeur reçue ou signalement grave ouvert). `can_edit` reste vrai pendant un signalement ouvert (le verrou ne porte que sur la suppression). Le recours a sa propre portée de débit `report_response` (30/h). Limite connue : le plafond quotidien de signalements n'est pas atomique entre requêtes simultanées. Déploiement : `NUM_PROXIES=1` est obligatoire derrière Nginx (`common.E001`).
- **Recours et garde-fous (corrections d'intégration).** L'auteur d'un avis signalé « contact fictif » est notifié (dépôt, décision) et peut répondre une fois : `POST /api/v1/moderation/reports/{id}/author-response/`. Un signalement grave ouvert interdit la suppression de l'avis, pas sa modification. `ModerationSettings` règle le délai cible (tableau de bord : `overdue_contact_fictif_count`) et le plafond quotidien de signalements « contact fictif » ; un avis déjà rejeté pour ce motif ne peut plus être signalé (`report_already_rejected`). `ReviewSettings.min_account_age_hours` (403 `account_too_new`) et un délai contact-avis d'au moins 1 h. `GET /posts/` est limité (`offer_list`).
- **Réglages en base** (règle 11, modifiés dans l'admin, journalisés dans l'`AuditLog` avec ancienne et nouvelle valeur) : `reviews.ReviewSettings` (seuil d'affichage, limite quotidienne, fenêtre de modification, délai après contact, avis croisés), `marketplace.MarketplaceSettings.duplicate_contact_window_hours`, `visibility.RankingSettings` (poids vues 1, favoris 3, contacts 5, partages 8, demi-vie 72 h, proximité 1,2 / 1,1 / 1,0 ; validation dans `clean()`). Le score stocké sur l'offre est E x R ; la proximité D est appliquée à la lecture (section suivante).
- **Format d'erreur** (`common.exception_handler`) : toute erreur hors champ vaut `{"detail": "<message français>", "code": "<code_machine>"}` ; les erreurs de champs gardent le format DRF.
- **Contextes** : `common/contexts.py` (constantes `USER` / `ORGANIZATION`), `identity.services.acts_for_context` et `public_display_name` sont les coutures que L0-09 étendra aux organisations.

## Classement organique P x E x R x D (L0-08, CDC 3.5, ADR 0004)

- **Stocké** : `Offer.visibility_score = E x R`. E = `1 + ln(1 + w_v.vues + w_f.favoris + w_c.contacts + w_s.partages)`, R = `0,5 ** (âge / demi-vie)`. Aucune note, aucun avis, aucun terme « Sponsorisé » (règles 4 et 5). Tous les poids viennent de `visibility.RankingSettings`.
- **Recalcul** (`marketplace.services.refresh_visibility_score` pour une offre, `refresh_all_scores` en lot), toujours depuis les compteurs sources, donc rejouable : vue ou partage (événements), favori ajouté ou retiré, contact (`create_contact_event`, même transaction), réglages modifiés (événement `visibility.ranking_settings_changed`), récence (commande `refresh_visibility_scores`, cron :15 chaque heure, affiche « N offres mises à jour. »), action d'administration `recalculate_all_scores`. Le lot recompte aussi `likes_count` (depuis `Favorite`) et `contacts_count` (depuis `ContactEvent.is_counted`).
- **Contact compté** : `ContactEvent.is_counted` vaut vrai pour le premier contact d'un expéditeur sur une offre dans la fenêtre `MarketplaceSettings.duplicate_contact_window_hours`, tous canaux confondus ; `count_contacts_by_offer` (graphiques du tableau de bord) et `contacts_count` utilisent ce même filtre.
- **Lecture** : pour le tri par défaut `-visibility_score`, la liste `GET /api/v1/marketplace/posts/` ordonne par `visibility_score x D` dans la requête SQL (`Case/When` + `ExpressionWrapper`, pagination exacte), puis `-created_at`, puis `id` (ordre stable). D = `proximity_same_commune` / `proximity_same_city` / `proximity_default`. Commune de référence : paramètre `near=<uuid commune>` (invalide : ignoré), sinon commune du profil de l'utilisateur connecté, sinon aucune proximité. D n'est jamais exposé. Les autres valeurs de `ordering` ne changent pas. P = 1 (recherche et catégorie sont des filtres stricts).

## Tâches planifiées (cron)

Déclarées dans `cron/crontab` (conteneur `cron`) ; chacune est une commande de gestion testée. Hors Docker, les lancer à la main ou par le cron de la machine.

| Commande | Module | Fréquence | Rôle |
|---|---|---|---|
| `purge_offer_trash` | marketplace | quotidienne, 02:00 | supprime définitivement les offres en corbeille depuis plus de N jours |
| `expire_offers` | marketplace | quotidienne, 02:05 | expire les offres échues, notifie les échéances proches |
| `lift_expired_sanctions` | moderation | quotidienne, 02:10 | lève les suspensions arrivées à échéance (journalisé) |
| `purge_offer_views` | visibility | quotidienne, 02:20 | purge les vues uniques anciennes |
| `purge_otp_codes` | identity | horaire | supprime les OTP expirés |
| `refresh_daily_contacts` | marketplace | horaire (:05) | recalcule les contacts comptés du jour pour les graphiques |
| `refresh_visibility_scores` | marketplace | horaire (:15) | recalcule le score organique E x R (récence, favoris et contacts recomptés) |
| `dispatch_outbox` | platform_core | chaque minute | diffuse les événements de domaine aux abonnés |
| `purge_outbox` | platform_core | quotidienne, 02:30 | supprime les anciens événements (7 j traités, 30 j en échec) |

Anciens noms (reset R3) : `purge_trash`, `expire_posts`, `cleanup_otp_codes`, `refresh_dashboard_aggregates`.

## Rôles

`setup_roles` (idempotent, lancé au démarrage du conteneur) recale les groupes `Modérateur` et `Administrateur` exactement sur les tables de `moderation/management/commands/setup_roles.py` (moindre privilège : pas d'accès aux messages, notifications, OTP ni à `payments`). Il échoue si une permission listée n'existe pas.

### Droits de modération et données personnelles

- L'API `/api/v1/moderation/` exige les droits Django portés par les groupes (`moderation.view_report`, `change_report`, `view_sanction`, `add_sanction`) : un compte `is_staff` sans groupe n'a aucun accès. Suspension, bannissement et leur levée : administrateur seulement. Un signalement est ouvert à tout utilisateur connecté (10 par heure) mais sa réponse reste minimale pour lui.
- **Consigne** : ne jamais écrire de donnée personnelle (e-mail, téléphone, adresse, pièce d'identité) dans les notes de décision, les motifs de sanction (`reason`), les descriptions de signalement ni les `details` du journal d'audit. Ces textes sont libres, conservés et lus par le personnel.
- Le groupe Modérateur a `identity.user view` : l'admin Django lui montre l'e-mail et le téléphone des comptes. Finalité : instruction des vérifications KYC et des signalements. **À valider avec LEG-PRV** (et durée de conservation du journal et des signalements, question ouverte).
- Le Modérateur a `reviews.review change` uniquement pour masquer ou réafficher un avis : `ReviewAdmin` rend tous les autres champs en lecture seule pour lui (seul un super-administrateur réécrit un avis, hors preuve de contact et drapeau calculé, toujours en lecture seule). Les réglages des avis (`reviews.reviewsettings`) relèvent de l'Administrateur.
