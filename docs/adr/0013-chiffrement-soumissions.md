# ADR 0013 — Chiffrement au repos des soumissions d'appels d'offres

Statut : accepté le 23/12/2026 (accord de l'utilisateur ; corrections de relecture et d'audit en cours d'intégration)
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
   Authentifie le contexte (AAD = id de soumission + id d'appel + rôle du champ) : un chiffré ne peut pas être recopié
   sur une autre ligne.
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
  colonnes en clair une fois le décompte vérifié.

## Conséquences

- Positives : fuite de base ou de sauvegarde sans la clé = aucune offre lisible ; rotation de clé peu coûteuse
  (réenveloppement des DEK, fichiers intacts) ; suppression d'une soumission = destruction de sa DEK (effacement
  cryptographique) ; chiffré lié à son contexte par l'AAD ; portable MySQL (texte base64, aucune fonction SQL).
- Limites : le serveur applicatif détient la clé et déchiffre : un administrateur du serveur ayant accès à l'environnement
  **peut lire les offres avant l'échéance** ; le chiffrement ne remplace pas le contrôle d'accès ni la journalisation.
  Il ne cache ni l'identité des soumissionnaires, ni leur nombre, ni les dates, ni l'empreinte du PDF.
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
