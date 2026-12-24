# ADR 0013 — Chiffrement au repos des soumissions d'appels d'offres

Statut : accepté le 23/12/2026 (accord de l'utilisateur) ; complété le 24/12/2026 après relecture et audit (AAD avec le
soumissionnaire, rotation complète, champ `unreadable`, retour arrière de 0004, `secure_delete`, limites)
Date : 2026-12-23
Story : ECA-02 — CDC v1.2 §3.13 et §4.2 ; règles CLAUDE.md §4 : 10 et 12.

## Contexte

Le scellement des soumissions (`apps/tenders`) est aujourd'hui **logique** : `services._ensure_unsealed` refuse de servir
une soumission à l'émetteur avant `closes_at`. Mais `TenderSubmission.amount`, `currency` et `note` sont en clair dans la
base, et le PDF (`document`, stockage privé `PRIVATE_DOCUMENTS_ROOT/bids/`) est en clair sur le disque. Une fuite de
sauvegarde, un accès en lecture à la base ou au disque révèle donc les offres avant l'ouverture, ce qui annule
l'intérêt d'un pli scellé (équité de la mise en concurrence).

État de la bibliothèque : `cryptography` 46.0.5 est déjà importée par `apps/social/crypto.py` (Fernet), mais elle n'est
**pas déclarée dans `backend/requirements.txt`** : elle n'arrive qu'en dépendance transitive (pyHanko). C'est une dette à
corriger quelle que soit la décision.

## Options

1. **Fernet** (déjà utilisé pour les jetons sociaux). Simple, mais AES-128-CBC + HMAC, pas de données associées (AAD),
   jeton entièrement en mémoire, encodage base64 qui gonfle les fichiers de 33 %.
2. **AES-256-GCM** (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`) avec **chiffrement par enveloppe** : une clé de
   données (DEK) aléatoire par soumission, enveloppée par une clé maître versionnée (KEK) issue de l'environnement.
   Authentifie le contexte (AAD = id de soumission + id d'appel + contexte soumissionnaire `TYPE:id` + rôle du champ,
   identifiants sous forme canonique) : un chiffré ne peut pas être recopié sur une autre ligne ni rattaché à un autre
   soumissionnaire.
3. Chiffrement par champ avec une seule clé maître, sans DEK. Plus simple, mais la rotation oblige à réécrire tous les
   fichiers, et un seul nonce-espace pour toute la plateforme.
4. Chiffrement par la base (SQLCipher, TDE MySQL) ou par le disque. Hors périmètre : SQLite standard, protège un disque
   volé mais pas une fuite de sauvegarde logique ni l'accès applicatif ; la couche disque relève de devops.
5. Scellement cryptographique réel (clé libérée à l'échéance par un tiers : escrow, time-lock, chiffrement à clé
   publique de l'émetteur). Hors périmètre V1 : exige un service externe ou une clé gérée par l'émetteur.

## Décision (recommandée)

Option 2 : **AES-256-GCM + chiffrement par enveloppe**, module `apps/tenders/crypto.py` (local au domaine ; une
mutualisation dans `apps/common` est possible plus tard pour les CV et pièces KYC, non décidée ici).

- Chiffré : montant, devise et note (un seul blob JSON), et le contenu du PDF.
- En clair, volontairement : `receipt_reference`, `submitted_at`, identité du soumissionnaire (type et id de contexte),
  `tender`, `document_sha256`. Les contraintes d'unicité et les index existants restent valides.
- Clé : variable d'environnement dédiée `TENDER_ENCRYPTION_KEYS` (liste versionnée) ; contrôle de démarrage
  `tenders.E001` hors `dev`/`test`, sur le modèle de `events.E001`. Pas de repli sur `SECRET_KEY` en production.
- Le déchiffrement n'a **qu'un point d'entrée** (`crypto`/`services`), appelé après contrôle du scellement et
  journalisé ; les colonnes en clair `amount` et `note` sont supprimées du modèle (pas de lecture accidentelle).
- Migration en trois temps : colonnes chiffrées ajoutées, commande idempotente de rechiffrement, puis suppression des
  colonnes en clair une fois le décompte vérifié. La garde de 0004 distingue « ligne non chiffrée » et « clé de données
  présente mais contenu chiffré vide ». **Retour arrière de 0004 limité à dev/test** : refusé ailleurs, et refusé AVANT
  tout DDL (garde en dernière opération, dont l'inverse s'exécute en premier : sous MySQL, le DDL n'est pas
  transactionnel).
- Contrôle `tenders.E001` : clé absente ou mal formée, version active implicite ou inconnue, entropie faible (moins de
  20 octets distincts), clé faite uniquement de caractères ASCII imprimables (phrase de passe), deux versions aux mêmes
  octets, clé reprise de `SECRET_KEY`, `SOCIAL_TOKEN_KEY` ou `EVENTS_TICKET_SECRET` (valeur brute, décodée en base64
  standard ou URL, ou leur SHA-256).
- **Rotation simple** (`rotate_tender_keys`) : réenveloppe les DEK sous la clé active, fichiers et blobs intacts ; suffit
  pour retirer une clé non compromise. **Rotation complète** (`rotate_tender_keys --full`) : nouvelle DEK par soumission,
  blob et fichier réécrits ; obligatoire si une ancienne clé maître est compromise (sinon la DEK qu'elle protégeait reste
  valable pour qui détient une ancienne copie). Procédure après `--full` : nouvelle clé déployée sur le web et le cron →
  `--full` → `VACUUM` application arrêtée → purge des sauvegardes antérieures → suppression des `.enc` non référencés
  (listés par `--report`) → retrait de l'ancienne clé quand `--report` affiche 0. Détail : `backend/README.md`.
- Écriture des fichiers : nom renvoyé par le stockage, `fsync` et relecture avant que la ligne ne référence le fichier ;
  l'ancien fichier n'est effacé qu'après validation, en mode robuste (un échec est journalisé, le fichier devient un
  orphelin listé par `--report`, le nouveau fichier n'est jamais effacé).
- **Soumission illisible** : les listes et la consultation d'une soumission répondent 200 avec `amount`, `currency`,
  `note` à `null` et `unreadable: true` (`false` sinon) ; le téléchargement du document répond 503
  `submission_unreadable`. L'audit (`TENDER_DECRYPT_FAILED_OWN|_RECEIVED|_DOCUMENT`) enregistre l'acteur et une cause
  (`legacy`, `cle`, `etiquette`) jamais renvoyée par l'API ; une entrée au plus par (acteur, soumission, usage) et par
  minute. L'interface sera alignée sur `unreadable` dans une tâche front séparée.
- SQLite : `PRAGMA secure_delete = ON` sur toutes les connexions (récepteur `connection_created` dans `apps/common`,
  sans effet sous MySQL) : le contenu supprimé ou remplacé est écrasé au lieu de rester dans les pages libres.

## Conséquences

- Positives : fuite de base ou de sauvegarde sans la clé = aucune offre lisible ; rotation de clé peu coûteuse
  (réenveloppement des DEK, fichiers intacts) ; suppression d'une soumission = destruction de sa DEK (effacement
  cryptographique) ; chiffré lié à son contexte par l'AAD ; portable MySQL (texte base64, aucune fonction SQL).
- Limites :
  - **Administrateur détenteur de la clé** : le serveur applicatif détient la clé et déchiffre ; un administrateur du
    serveur ayant accès à l'environnement **peut lire les offres avant l'échéance**. Le chiffrement ne remplace pas le
    contrôle d'accès ni la journalisation. Il ne cache ni l'identité des soumissionnaires, ni leur nombre, ni les dates,
    ni l'empreinte du PDF.
  - **Copies temporaires en clair au dépôt** : au-delà de `FILE_UPLOAD_MAX_MEMORY_SIZE` (2,5 Mo, non modifié), Django
    écrit le PDF reçu dans un fichier temporaire (`TemporaryFileUploadHandler`, `FILE_UPLOAD_TEMP_DIR` ou `TMPDIR`),
    effacé en fin de requête sans réécriture ; Nginx peut tamponner le corps sur disque (`client_body_temp_path`).
    Consigne d'exploitation : ces répertoires sur tmpfs (sans échange sur disque non chiffré).
  - **`secure_delete`** couvre les pages de la base, pas le journal de transaction (fichier `-journal` supprimé sans
    réécriture), ni les sauvegardes, ni les blocs déjà réalloués par le système de fichiers ou le SSD (effacement
    matériel non garanti) ; d'où `VACUUM` et la purge des sauvegardes après la migration 0004 et après `--full`.
  - Les fichiers `.enc` remplacés sont supprimés, pas réécrits : leur DEK n'existe plus dans la ligne, ils sont donc
    illisibles (effacement cryptographique), sauf pour qui détient la clé maître ET une ancienne copie de la ligne.
- Perte de la clé = perte définitive des offres ; la sauvegarde de la clé est une procédure d'exploitation (devops).
- Coût : déchiffrement en mémoire (PDF ≤ 20 Mo, plafond `TenderSettings.document_max_mb`) ; plus de tri ni de filtre SQL
  possible sur le montant (aucun n'existe aujourd'hui).
- Dépendance : déclarer `cryptography` (déjà présente) dans `requirements.txt` ; **pas de nouvelle dépendance
  installée**, mais l'ajout au fichier demande l'accord de l'utilisateur.

## Points à valider

1. Déclarer `cryptography` dans `requirements.txt` (version épinglée, celle déjà installée).
2. Garder l'identité des soumissionnaires en clair en base (recommandé) ou la chiffrer aussi (lourd : casse la
   contrainte d'unicité d'un dépôt par contexte).
3. Politique de perte de clé (pas de séquestre applicatif ; sauvegarde de clé hors serveur par l'exploitation).
4. Les soumissions de démonstration existantes sont rechiffrées par la commande, ou la base de démo est recréée.
