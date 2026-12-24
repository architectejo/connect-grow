# Plan ECA-02 — Chiffrement au repos des soumissions d'appels d'offres

Réf. : CDC v1.2 §3.13, §4.2 ; règles 10 et 12 ; ADR 0013 (décision) ; ADR 0001 (SQLite) ; modèle de contrôle de
démarrage : `apps/events/checks.py` (`events.E001`).

## 1. Ce qui est chiffré

| Donnée | Aujourd'hui | Cible |
|---|---|---|
| `amount` (Decimal 14,2), `currency`, `note` | colonnes en clair | un blob JSON chiffré `payload_enc` (TextField, base64) |
| `document` (PDF, `bids/<uuid>.pdf`) | en clair dans `PRIVATE_DOCUMENTS_ROOT` | fichier chiffré `bids/<uuid>.enc` (même stockage privé) |
| `document_sha256` | en clair | **reste en clair** (empreinte du PDF d'origine, accusé de réception) |
| `receipt_reference`, `submitted_at`, soumissionnaire, `tender` | en clair | **reste en clair** (contraintes, index, comptage de plis scellés, purge) |

Constat : aucune requête SQL ne trie, filtre ou agrège sur `amount`/`note` (vérifié dans `services.py` et `views.py` :
seulement `serialize_own_submissions` et `serialize_received`). Pas d'export existant. La comparaison des offres par
l'émetteur se fait en mémoire après ouverture.

## 2. Algorithme et bibliothèque

- `cryptography` (déjà importée par `apps/social/crypto.py`, v46.0.5 installée, **absente de `requirements.txt`**).
  Aucune nouvelle dépendance ; demande d'accord pour la déclarer et l'épingler dans `requirements.txt`.
- **AES-256-GCM** (`AESGCM`), nonce de 12 octets aléatoire par chiffrement, **chiffrement par enveloppe** :
  - une DEK de 32 octets aléatoire par soumission (régénérée à chaque remplacement du dépôt) ;
  - la DEK est enveloppée (AES-GCM, AAD `b"dek|" + submission_id`) par la KEK de version `key_version` ;
  - le blob et le fichier sont chiffrés par la DEK avec AAD = `submission_id|tender_id|<TYPE:id du soumissionnaire>|<champ>`
    (`payload` ou `document`) ; identifiants sous forme canonique (`str(uuid.UUID(...))`). Un chiffré recopié sur une
    autre ligne, ou rattaché à un autre contexte soumissionnaire, ne se déchiffre pas.
- Format d'un chiffré : `0x01` (version de format) ‖ nonce(12) ‖ texte chiffré ‖ étiquette(16). Les champs texte sont
  encodés en base64 URL-safe ; le fichier est écrit en binaire.
- Le fichier est chiffré en une fois en mémoire (≤ 20 Mo, `document_max_mb` plafonné à 20 par validateur). Si ce plafond
  devait monter, passer à un chiffrement par blocs (hors périmètre).

## 3. Gestion des clés

- Réglage `TENDER_ENCRYPTION_KEYS` (variable d'environnement) : liste `v2:<base64 32 octets>,v1:<base64 32 octets>` ;
  réglage `TENDER_ENCRYPTION_ACTIVE` (ex. `v2`). Générer : `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`.
- Analyse au chargement des réglages dans `settings.py` (format uniquement), contrôle `tenders.E001` dans
  `apps/tenders/checks.py` (importé par `apps.py`, comme `events`) : hors `dev`/`test`, erreur si la liste est absente,
  si une clé ne décode pas en 32 octets exactement, si la version active est implicite ou inconnue, si une clé a moins
  de 20 octets distincts, si ses 32 octets sont tous des caractères ASCII imprimables (phrase de passe), si deux
  versions ont les mêmes octets, si une clé reprend `SECRET_KEY`, `SOCIAL_TOKEN_KEY` ou `EVENTS_TICKET_SECRET` (valeur
  brute, décodée en base64 standard ou URL, ou leur SHA-256).
  En `dev`/`test` : clé dérivée par HKDF-SHA256 de `SECRET_KEY` avec une étiquette `tenders-dev`, jamais en production.
  Ajouter la variable à `.env.example` (sans valeur réelle) et au CI (secret de test dédié, cf. commit c3735cd).
- **Rotation** : ajouter une nouvelle version, la déclarer active ; les nouvelles soumissions l'utilisent. Commande
  `rotate_tender_keys [--dry-run] [--batch 200]` : pour chaque soumission dont `key_version` n'est pas l'active,
  déchiffre la DEK avec l'ancienne KEK, la réenveloppe avec la nouvelle, met à jour `wrapped_dek` et `key_version` ; les
  fichiers et blobs ne sont pas réécrits. Idempotente, reprenable. La commande `--report` donne le décompte par version ;
  une ancienne clé ne se retire de l'environnement que si le décompte est nul ; elle liste aussi les fichiers de `bids/`
  qu'aucune ligne ne référence. Journal : `TENDER_KEYS_ROTATED` (acteur nul, détails : version source, version cible,
  nombre), écrit dans un `finally` dès qu'une ligne a été traitée (`interrompue=oui` si la commande a échoué).
- **Rotation complète** `rotate_tender_keys --full [--batch 200]` (ancienne clé maître compromise) : nouvelle DEK par
  soumission, blob et fichier réécrits sous la clé active. Une ligne modifiée entre la lecture et la mise à jour (dépôt
  remplacé) est laissée telle quelle et comptée « modifiée pendant la rotation ». Procédure : déployer la nouvelle clé
  sur le web ET le cron → `--full` → `VACUUM` application arrêtée → purge des sauvegardes antérieures → suppression des
  `.enc` non référencés (`--report`) → retrait de l'ancienne clé quand `--report` affiche 0 (README backend).
- **Perte de clé** : irrécupérable, par conception (pas de séquestre applicatif). Conséquences : soumissions non ouvertes
  à redéposer par les soumissionnaires (prolonger `closes_at`, seul champ modifiable avec dépôts) ; ouvertes ou
  attribuées perdues. Mesure d'exploitation (devops) : copie de la liste de clés dans un coffre séparé des sauvegardes de
  base et du disque, restauration testée. Une KEK compromise : rotation immédiate, puis réenveloppement.
- Déchiffrement impossible (ligne non chiffrée, clé inconnue, étiquette invalide) : les listes et la consultation d'une
  soumission répondent 200 avec `amount`, `currency`, `note` à `null` et `unreadable: true` (`false` sur les lignes
  saines) ; le téléchargement répond 503 `submission_unreadable` (négociation de contenu propre à la vue : `Accept:
  application/pdf` seul n'entraîne jamais de 406, les erreurs restent en JSON). Audit `TENDER_DECRYPT_FAILED_OWN|_RECEIVED|_DOCUMENT`
  (une action par usage) avec l'acteur et `usage=… cause=legacy|cle|etiquette` (la cause n'est jamais dans l'API) ; une
  entrée au plus par (acteur, soumission, usage) et par minute. Jamais de trace de pile avec des données. Le front sera
  aligné sur `unreadable` dans une tâche séparée.

## 4. Moment et acteurs du déchiffrement

Le chiffrement se fait au dépôt (`services.submit`) ; la clé est dans l'application, donc le « scellement » reste
**contrôlé par le service**, pas par la cryptographie (voir §10). Un seul point d'entrée,
`services.read_submission_content(submission, purpose)`, qui n'est appelé qu'après les contrôles existants :

| Lecteur | Quand | Journal |
|---|---|---|
| Soumissionnaire (contexte autorisé `CAP_MANAGE`) | à tout moment, pour sa propre soumission (accusé, téléchargement) | `TENDER_SUBMISSION_DOWNLOADED` pour le fichier ; lecture de l'accusé non journalisée (bruit) |
| Émetteur (`CAP_MANAGE` sur l'organisation) | après `closes_at` seulement (`_ensure_unsealed`), appel non annulé | `TENDER_SUBMISSIONS_OPENED` (déjà, une fois) + `TENDER_SUBMISSION_DOWNLOADED` par fichier + nouveau `TENDER_SUBMISSIONS_READ` (nombre de plis déchiffrés) |
| Tâche `open_tender_submissions` | n'ouvre qu'un état (`opened_at`) et journalise ; **ne déchiffre rien** | inchangé |
| Back-office / administration | aucun accès (le modèle n'est pas enregistré dans l'admin) | — |

Le déchiffrement est paresseux (à la lecture) : aucune copie en clair n'est écrite en base ni dans le stockage privé.
Au dépôt, le PDF reçu peut en revanche transiter par un fichier temporaire hors de l'application (voir §10). La réponse de
téléchargement sert un flux mémoire (`private_pdf_bytes_response` à ajouter dans `apps/common/private_files.py`, mêmes
en-têtes `Cache-Control: private, no-store`, `nosniff`). Les données en clair ne passent ni dans les journaux ni dans les
événements outbox (l'événement `tenders.submissions_opened` ne contient déjà que des identifiants).

## 5. Modèle et migrations (`apps/tenders`)

Champs ajoutés à `TenderSubmission` :

- `payload_enc` : `TextField(blank=True, default='')` (LONGTEXT sur MySQL) ;
- `wrapped_dek` : `CharField(max_length=200, blank=True, default='')` ;
- `key_version` : `CharField(max_length=20, blank=True, default='', db_index=True)` (étiquette de version, ex. `v2`).

Étapes (une migration par changement logique ; la base n'est pas encore en production, mais la séquence reste sûre) :

1. `0003_submission_encryption_fields` : ajoute les trois champs ; rend `amount` nullable (`null=True`), `currency` et
   `note` déjà tolérants. Inverse : suppression des champs, `amount` redevient non nul (échoue s'il reste des nuls : voir 3).
2. Commande `encrypt_tender_submissions [--dry-run] [--batch 100]` (idempotente) : pour chaque soumission sans
   `wrapped_dek`, lit les colonnes en clair, chiffre le blob, lit le PDF, écrit `bids/<uuid>.enc`, met à jour la ligne et
   **vide** `amount`, `note` ; l'ancien PDF est supprimé après validation de la transaction (`delete_file_after_commit`).
   Écriture du fichier chiffré avant la mise à jour de la ligne ; en cas d'échec, le fichier orphelin est supprimé.
   Sortie : décompte chiffré / restant. Pas dans une migration : traitement de fichiers, long, hors transaction unique.
3. Option `encrypt_tender_submissions --reverse` (dev uniquement, refusée si `DJANGO_ENV=production`) : rétablit les
   colonnes en clair, utilisée pour tester le retour arrière de la migration 0004.
4. `0004_drop_plaintext_bid_columns` : supprime `amount` et `note` (et `currency`, intégré au blob). Pré-condition vérifiée par
   un `RunPython` de garde qui échoue s'il reste une ligne sans `wrapped_dek` (message clair : lancer la commande 2).
   Inverse : recrée les colonnes nullables ; le retour aux valeurs passe par `--reverse` après la migration inverse.
   **Retour arrière limité à dev/test** : la garde `refuse_reverse_in_production` est l'inverse de la première ET de la
   dernière opération ; l'inverse de la dernière s'exécute en premier, donc le refus intervient avant tout DDL (MySQL
   n'a pas de DDL transactionnel). La garde aller distingue « ligne non chiffrée » et « contenu chiffré vide avec clé ».
5. Alternative légitime, si l'accord ADR 0002 est donné (réinitialisation avant production) : réinitialiser la base de
   démonstration à la place des étapes 2 à 4. À trancher par l'utilisateur.

Vérifications SQLite : appliquer `migrate` sur base vierge, puis sur une copie de la base de démonstration avec
soumissions, `makemigrations --check --dry-run`. Aucune contrainte conditionnelle, aucun SQL brut.

## 6. Services (apps/tenders/services.py, nouveau crypto.py)

- `crypto.py` : `seal_payload`, `open_payload`, `seal_file`, `open_file`, `new_dek`, `wrap_dek`, `unwrap_dek`,
  `active_key_version`, `rewrap`. Aucune dépendance à l'ORM ; testable seul.
- `submit` : valide d'abord (inchangé, y compris `validate_pdf` sur le clair et calcul de `document_sha256`), puis dans la
  transaction : nouvelle DEK, blob, fichier chiffré ; remplacement : ancien fichier effacé après commit (existant).
- `read_submission_content(submission, purpose)` : renvoie `{amount, currency, note}` ; `open_document(submission)` renvoie
  des octets. Les sérialiseurs `serialize_own_submissions` et `serialize_received` utilisent ces fonctions ; leur forme
  JSON ne change pas (`amount` en chaîne à 2 décimales, `currency`, `note`).
- `get_document_for_download` : inchangé pour l'autorisation ; la vue renvoie un flux déchiffré.
- `purge_context` : la suppression d'une ligne détruit la DEK (effacement cryptographique) ; le signal `post_delete`
  efface déjà le fichier.
- API : **aucun changement de contrat** (URLs, corps, codes) ; un seul code ajouté : `submission_unreadable` (503).

## 7. Impacts

- Recherche, tri, filtres : aucun (non utilisés sur ces champs). Les listes de soumissions restent triées par
  `submitted_at, id` en clair. Un futur tri par montant se ferait en mémoire après ouverture.
- Export : à produire en mémoire depuis `read_submission_content`, uniquement après ouverture ; journaliser comme
  `TENDER_SUBMISSIONS_READ`. Pas d'export existant à adapter.
- Portabilité MySQL (ADR 0001) : texte base64 en LONGTEXT, `CharField` à longueur explicite, aucun type binaire ni
  fonction de moteur ; la table des soumissions n'a pas besoin de collation particulière pour les champs chiffrés.
- Sauvegardes : base et dossier `private_media/documents/bids/` deviennent illisibles sans les clés ; la clé ne doit
  jamais être dans la même sauvegarde.
- Démo (`apps/common/demo_recruitment.py`) : passe par `services.submit`, donc chiffre automatiquement ; vérifier.

## 8. Tests (dev-backend, `apps/tenders/tests_encryption.py`)

- Aller-retour : montant décimal exact, devise, note (accents, 2000 caractères), PDF identique octet par octet.
- En base : `payload_enc` ne contient ni le montant ni la note ; le fichier sur disque ne commence pas par `%PDF-` et ne
  contient pas la chaîne de la note ; deux chiffrements du même contenu diffèrent (nonce).
- AAD : un blob copié sur une autre soumission échoue au déchiffrement ; un blob altéré d'un octet échoue.
- Scellement inchangé : l'émetteur reçoit `submissions_sealed` avant `closes_at` ; après clôture il lit et l'audit contient
  `TENDER_SUBMISSIONS_READ` ; le soumissionnaire lit sa propre soumission avant clôture.
- Aucun clair dans l'audit, les événements outbox, les messages d'erreur ni les journaux (`assertLogs`).
- Remplacement d'un dépôt : nouvelle DEK, ancien fichier supprimé ; retrait : ligne et fichier supprimés.
- Écriture des fichiers : nom renvoyé par `storage.save`, `fsync` et relecture ; un échec de suppression de l'ancien
  fichier après validation (rappel `on_commit` robuste) ne fait jamais effacer le nouveau (commande de chiffrement,
  `--reverse`, `--full`) ; concurrence de `--full` avec un dépôt remplacé.
- Rotation : après `rotate_tender_keys`, toutes les lignes en `v2`, contenu lisible, fichiers non modifiés (mtime) ; la
  commande est idempotente ; `--report` ; retrait d'une ancienne clé encore utilisée refusé par le contrôle.
- Clé absente/mal formée : `tenders.E001` en production simulée (modèle : `events` tests), silence en `dev`/`test`.
- Clé perdue : lecture → `submission_unreadable` 503 + `TENDER_DECRYPT_FAILED`, sans fuite.
- Migration : base avec soumissions en clair + `encrypt_tender_submissions` : décompte, idempotence, `--dry-run` sans
  écriture, échec fichier manquant sans corruption de la ligne ; garde de la migration 0004 ; retour arrière.
- Régression : `tests.py` et `tests_recette_scelles.py` existants passent sans modification de contrat.
- Suite complète : `python manage.py test apps`, `makemigrations --check --dry-run`.

## 9. Découpage en tâches

| ID | Tâche | Agent | Dépend de |
|---|---|---|---|
| ECA-02a | `crypto.py` + réglages `TENDER_ENCRYPTION_KEYS/ACTIVE`, `tenders.E001`, `.env.example`, secret CI ; déclaration de `cryptography` dans `requirements.txt` (après accord) ; tests unitaires du module | dev-backend | accord utilisateur |
| ECA-02b | Modèle + migration 0003 ; `submit` chiffre ; lecture via `read_submission_content` ; réponse de téléchargement en flux ; sérialiseurs ; audit `TENDER_SUBMISSIONS_READ` / `TENDER_DECRYPT_FAILED` ; tests | dev-backend | 02a |
| ECA-02c | Commandes `encrypt_tender_submissions` (+ `--reverse`) et `rotate_tender_keys` ; migration 0004 avec garde ; tests de migration et de rotation | dev-backend | 02b |
| ECA-02d | Revue sécurité : AAD, nonces, journaux, erreurs, procédure de perte de clé ; relecture de code | auditeur-securite, relecteur-code | 02c |
| ECA-02e | Procédure d'exploitation : sauvegarde séparée des clés, test de restauration, déploiement de la variable | devops | 02d (en fin de projet) |
| ECA-02f | Recette : dépôt, clôture, ouverture, lecture, rotation sur base de démonstration | qa-testeur | 02c |

Séquentiel pour a, b, c (même module et même table) ; d et f en parallèle ensuite. Aucun travail frontend (contrat
d'API inchangé). Mettre `ECA-02` à `En cours` puis `Fait` dans le backlog.

## 10. Risques et limites

- **Ce que le chiffrement ne protège pas** : un administrateur du serveur qui lit l'environnement de l'application (ou
  un attaquant ayant pris le processus) obtient les clés et peut tout déchiffrer, y compris avant l'échéance. Le
  scellement reste une garantie de service et de journalisation, pas une garantie mathématique. Un vrai scellement
  (clé de l'émetteur, séquestre, libération à l'échéance par un tiers) est une évolution hors V1.
- Restent en clair : identité du soumissionnaire, nombre de plis, dates, empreinte du PDF (un PDF connu de l'attaquant
  peut être reconnu par son SHA-256 ; acceptable car l'empreinte est un accusé de réception).
- Perte de clé = perte des offres (exploitation : coffre de clés séparé).
- Perte d'intégrité du fichier chiffré (disque corrompu) : l'étiquette GCM détecte, mais ne répare pas ; la sauvegarde des
  fichiers reste nécessaire.
- Déchiffrement mémoire : 20 Mo par requête de téléchargement ; limiter par le débit (throttle) existant ; surveillance.
- **Copies temporaires en clair au dépôt** : au-delà de 2,5 Mo (`FILE_UPLOAD_MAX_MEMORY_SIZE`, non modifié), Django écrit
  le PDF reçu dans un fichier temporaire (`TemporaryFileUploadHandler`), et Nginx peut tamponner le corps sur disque.
  Consigne d'exploitation : `TMPDIR` de Daphne (ou `FILE_UPLOAD_TEMP_DIR`) et `client_body_temp_path` sur tmpfs.
- **`PRAGMA secure_delete = ON`** sur toutes les connexions SQLite (`apps/common/sqlite_pragmas.py`) : écrase le contenu
  supprimé ou remplacé, mais ni le journal de transaction, ni les sauvegardes, ni les blocs réalloués du support ;
  d'où `VACUUM` et purge des sauvegardes après 0004 et après `--full`.
- Fenêtre de migration : tant que la commande 02c n'est pas exécutée, les anciennes lignes restent en clair en base.
  Pendant la fenêtre 0003 → 0004, les anciennes lignes non encore traitées sont servies avec `unreadable: true` (503 au
  téléchargement) ; il n'y a pas de repli sur les colonnes en clair. Enchaîner 0003, la commande
  `encrypt_tender_submissions`, puis 0004 dans la même maintenance. Retour arrière de 0003 refusé tant qu'il reste des
  lignes chiffrées (refus avant tout DDL).
- Même clé `SECRET_KEY` que les JWT interdite : clé dédiée uniquement (contrôle de démarrage).
- Dette signalée : `cryptography` non déclarée dans `requirements.txt` alors que `apps/social/crypto.py` l'importe ; la
  clé sociale dérivée par SHA-256 de `SECRET_KEY` n'est pas gérée avec versionnement (hors périmètre, suivi à créer).

## 11. Points demandant l'accord de l'utilisateur

1. Déclarer et épingler `cryptography` (déjà installée et utilisée) dans `backend/requirements.txt`.
2. Chiffrement par enveloppe AES-256-GCM, plutôt que Fernet (ADR 0013, option 2).
3. Identité des soumissionnaires laissée en clair en base.
4. Migration : commande de rechiffrement (étapes 1 à 4) ou réinitialisation de la base de démonstration (ADR 0002).
5. Acceptation de la limite : l'administrateur serveur disposant de la clé peut lire les offres ; pas de séquestre.
