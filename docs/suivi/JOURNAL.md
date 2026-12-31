# Journal — Connecte+

Une entrée par tâche terminée ou décision prise, la plus récente en haut.

## 31/12/2026 (soir) — [cloud] Six branches réunies et testées, lot `dev-cloud/lot1`

- **Où :** machine en ligne, à partir d'une copie du dépôt. Aucun test sur le poste partagé, aucun push, aucune minute GitHub Actions.
- **`integ/cloud`** : `main` (b236f6f) + ECA-08-S4, ECA-08-P, ECA-08-S5, ECA-08-C, ECA-06-S4-F, ECA-09-S2. Seul conflit : `docs/suivi/message.md` (les deux côtés gardés). Deux échecs trouvés et corrigés : un test d'ECA-09-S2 qui n'arrivait pas à envoyer un caractère isolé ; le menu d'un membre de l'équipe reprenait le focus à la fenêtre « Proposer comme administrateur principal » (déjà présent dans `main`).
- **`dev-cloud/lot1`** (basée sur `integ/cloud`) : ECA-CAP-J, ECA-17c (réglages des campagnes et des emplois, répond à B-009), PRIX-CDF, SEC-DJ52-S. Aucune migration.
- **`dev-cloud/lot2`** (basée sur `dev-cloud/lot1`) : ECA-08-B (titre de l'événement, de l'emploi ou de la campagne dans « Mes promotions », une lecture par type) et ECA-08-X (promotion à crédit déjà échue quand la fin de sa cible est traitée : avis et crédit restituable par le personnel). Aucune migration.
- **À savoir :** `manage.py test --parallel` n'est pas fiable ici, car les processus partagent `MEDIA_ROOT` ; lancer plusieurs commandes séparées.
- **Relecture et audit** (relecteur-code, auditeur-securite) : rien de bloquant. Corrigé : session ouverte ou mot de passe imposé malgré une réinitialisation simultanée (antérieurs) ; crédit rendu à tort après une sanction ; textes juridiques des emplois réservés au super-administrateur ; montants de dons incohérents refusés ; une page de réglages n'écrit plus que les champs modifiés, pour tous les réglages ; libellés en français. Noté : PRIX-CDF-b.
- **Reste :** recette, fusion dans `main`, puis `python manage.py setup_roles` sur chaque environnement.

## 31/12/2026 (suite) — ECA-08-C, ECA-08-P, ECA-08-S5 et ECA-09-S2, écrits sans exécuter de test

- **ECA-08-C** (`dev-a/ECA-08-C`) : commune protégée tant qu'une promotion ouverte la vise.
- **ECA-08-P** (`dev-b/ECA-08-P`, basée sur S4) : la suppression définitive d'un événement arrête sa promotion, datée de la mise à la corbeille.
- **ECA-08-S5** (`dev-a/ECA-08-S5`, basée sur ECA-08-P) : promotion d'une campagne de dons, livrée coupée.
- **ECA-09-S2** (`dev-b/ECA-09-S2`) : questions de présélection d'une offre, interrupteur fermé (plan `docs/suivi/plans/ECA-09-S2.md`).
- **Après la coupure de courant :** dépôt et fichiers des branches contrôlés, rien d'abîmé.
- **Non fait :** aucun test, build, lint ni recette ; aucune fusion ni push.

## 31/12/2026 — [dev-A] ECA-08-S4 et [dev-B] ECA-06-S4-F, écrits sans exécuter de test

- **Décision de l'utilisateur :** le poste est partagé avec un autre développement ; on continue à écrire le code sans lancer de test, de build ni de lint jusqu'à nouvel ordre.
- **ECA-08-S4** (branche `dev-a/ECA-08-S4`, dev-paiements, dev-frontend) : offre d'emploi comme cible de promotion, serveur et écrans ; relecture, audit et contre-vérification faits par lecture, corrections appliquées. Interrupteur des promotions coupé : plus de débit au rejeu, confirmation traitée comme non servie ; crédit restituable après disparition de la cible.
- **ECA-06-S4-F** (branche `dev-b/ECA-06-S4-F`, dev-frontend) : écrans « Équipe de contrôle » et « Mes contrôles » ; relecture et audit faits par lecture, corrections appliquées.
- **Non fait :** aucun test (serveur, Vitest), build, tsc, lint ni recette sur ces deux branches ; aucune fusion dans `main`. Le contrôle serveur de `main` (ECA-08-S3, ECA-06-S4) a été interrompu le 30/12 et reste à relancer avant le push.
- **Ensuite :** tests, corrections, fusion, puis push.

## 30/12/2026 — [dev-A] ECA-08-S3 et S3-F : l'événement comme cible de promotion

- **Serveur** : cible `EVENT` (lecture par `events.services.get_promotion_targets`), registre des cibles et surfaces, `GET promotions/targets/event/<id>/`, `surface=events` sur `sponsored/`, suspension à l'annulation (`target_ended`), paiement confirmé sur un événement terminé jamais servi et remboursement à approuver (`target_unavailable`). Aucune migration.
- **Écrans** : `/promote/event/:id`, bouton « Promouvoir » dans la gestion, carte « Sponsorisé » sur la liste des événements à venir.
- **Écart avec S2** : sur les événements, la commune de la cible est comparée à la commune consultée (plan ECA-08 §4.2) ; sur la marketplace, rien ne change.
- **À faire** : relecture, audit (paiement, permissions), recette.

## 09/10/2026 — L0-07, L0-08, L0-10 fusionnés (Trust Score retiré, avis après contact, classement organique)

- **Livré (dev-backend, dev-frontend ; ADR 0004) :** `Review` réécrit (note d'offre + note de vendeur, preuve de contact, un avis par couple auteur-offre) ; `Deal`, `TrustScore`, badge « Vendeur fiable » supprimés ; éligibilité authentifiée, délai contact→avis (≥ 1 h, défaut 24 h), compte ≥ 24 h ; signalement « contact fictif » réservé au vendeur avec recours de l'auteur (notifications, réponse, verrou sur la seule suppression, délai de traitement 72 h) ; score organique E×R stocké, proximité D à la lecture (`near`), recalcul horaire ; réglages en base bornés (règle 11) avec audit. 678 tests backend, 155 front.
- **Décisions du chef de projet :** migrations `0002` à `0004` au lieu de réécrire les `0001` (CLAUDE.md §9) ; deux tables de réglages ; limite quotidienne d'avis en 429 et format d'erreur `{detail, code}` ; événements d'avis en version 2 ; nom d'auteur « prénom + initiale » par défaut (D11, en attente du client) ; verrou de suppression seul pour les motifs graves.
- **Intégration :** T1 corrigé, T2 et T3 fusionnés dans `integ/L0-07-08-10` puis dans `backend` ; conflits résolus par dev-backend en gardant les verrous de T1 et l'éligibilité de T3.
- **Questions LEG-PRV ajoutées :** droit d'information et de contestation de l'auteur d'un avis masqué ; durée de conservation des signalements, de leur description et de la réponse de l'auteur ; consentement pour afficher « prénom + initiale » ; anonymisation des avis à la fermeture d'un compte (`Review.user` en CASCADE).
- **Dettes :** alerte sur les pics d'avis à 5 étoiles ; message réellement échangé comme preuve (L0-10a) ; plafond de signalements non atomique ; tri par pertinence non indexé (à mesurer au passage MySQL) ; badge « Vérifié » sans libellé précis (L1-02).
- **Opération :** `NUM_PROXIES=1` obligatoire derrière Nginx (`.env.example` à 0 pour le développement).

## 09/10/2026 — L0-19 et L0-10a-a fusionnés (fuite du téléphone colmatée)

- **L0-19 :** `logout/` sans access valide, `Retry-After` exposé en CORS, offres non actives lisibles par leur vendeur, filtre `is_verified` ; 516 tests.
- **L0-10a-a (backend + front, 2 allers-retours chacun) :** `phone` retiré de tous les sérialiseurs publics ; test de non-fuite exhaustif (`common/tests_privacy.py`, 6 profils dont modérateur et administrateur, recherche, écritures) ; boutons Appeler/WhatsApp supprimés du front ; `Vary: Authorization` et `Cache-Control: private` sur `/api/` ; cache PWA renommé `api-annonces-v2` ; oracle d'existence du téléphone à l'inscription supprimé (unicité contrôlée après un OTP valide). 539 tests backend, 85 front.
- **Dette tracée :** oracle d'existence d'e-mail à l'inscription (à lever avec une vérification d'e-mail) ; accès des modérateurs aux e-mails/téléphones dans l'admin (LEG-PRV) ; WebSocket non couverts par le test de non-fuite.
- **Écart de contrat front :** plus d'erreur `phone` « déjà utilisé » à l'étape 1 (remplacée par `otp_code` neutre) ; 429 possibles sur `register` et `PATCH me/`.

## 09/10/2026 — F1 et L0-16 fusionnés

- **F1 (dev-frontend, 2 allers-retours) :** ids UUID, erreurs 429 avec `Retry-After`, déconnexion serveur et « tous les appareils », purge des caches PWA et multi-onglets, entreprises paginées, dates Africa/Kinshasa, messagerie en `useQuery` ; 78 tests, lint 0 erreur. Fusionné dans `frontend`.
- **L0-16 (dev-backend, 2 allers-retours) :** outbox `platform_core` (ADR 0003) ; contact, échange, vues, partages, avis, réponse, avis croisés et expiration passent par l'outbox ; 504 tests ; concurrence SQLite vérifiée par script manuel (`scripts/check_outbox_concurrency.py`). Décisions : nom `platform_core` (pas `platform`), diffusion immédiate après commit en plus du cron, compteurs journaliers de `visibility` seule source des totaux, `reputation_changed` non migré (L0-07), rétention 7 jours (traités) et 30 jours (échecs). Audit : plus de données personnelles dans les journaux.
- **Décisions avis/classement/contact :** voir `docs/specs/avis-classement-contact.md` section 6 (suppression de `Deal`, consentement de contact par canal désactivé par défaut, etc.).
- **En cours :** L0-19 (correctifs backend issus de F1). **Ensuite :** L0-10a-a (retrait de `phone`), L0-07/L0-08, L0-10.

## 09/10/2026 — R2 et R3 du reset fusionnés dans `backend`

- **R2 (dev-backend, 2 allers-retours) :** `marketplace` (Offer, `is_deleted`), `visibility`, `reviews` (Deal/TrustScore transitoires), `notifications`, `messaging` ; anciennes apps `interactions`, `reputation`, `ranking` supprimées ; 381 tests. Failles de l'ancien code corrigées : modification d'une offre par n'importe quel connecté, conversation unique partagée par offre, écriture dans toute conversation, réponse d'avis écrite par son auteur. Ajouts : limites de débit sur les écritures, masquage de modération explicite (`is_hidden_by_moderation`), cookie anonyme signé, purge des vues (`VisibilitySettings`), journalisation règle 12, fuseau `Africa/Kinshasa` avec `USE_TZ`.
- **R3 (dev-backend, 2 allers-retours) :** `moderation` par `target_type`/`target_id` sans clé générique ; `payments` aligné structurellement ; cron renommé (`purge_offer_trash`, `expire_offers`, `purge_otp_codes`, `refresh_daily_contacts`) ; `setup_roles` au moindre privilège ; frontières de modules vérifiées par analyse `ast` sur les 9 domaines ; import-linter non ajouté (redondant) ; migrations 0001 finales. 425 tests, `migrate` sur base vierge OK. Audit : fuite d'e-mail/téléphone par la réponse de création d'un signalement corrigée ; permissions de modération par droits et groupes ; machine d'états des signalements ; sanctions liées à la bonne cible.
- **Décision du chef de projet :** fuseau `Africa/Kinshasa`.
- **Contrat front (F1 en cours) :** voir la liste dans le brief F1 ; en plus : réponse de création de signalement minimale pour un non-staff, 409 sur signalement clos ou doublon, 400 sur sanction invalide.
- **Questions LEG-PRV ajoutées :** durée de conservation des messages, contacts, avis, signalements, journal d'audit et vues anonymes ; consentement du cookie anonyme ; finalité de l'accès du Modérateur aux e-mails/téléphones.
- **Points ouverts :** téléphone vendeur (L0-10a) ; affaire déclarable après `mark_sold` (à arbitrer avec L0-10) ; cache de production partagé ; taux de limitation en `settings` (pas administrables) ; Trust Score transitoire (L0-07). Prochaine étape : L0-16 (outbox), L0-07, après fusion de F1.

## 09/10/2026 — R1 du reset fusionné dans `backend` (L0-04, L0-06)

- **Livré (dev-backend, 3 allers-retours) :** `common`, `identity`, `catalog`, UUID, migrations régénérées ; 235 tests verts sans `.env` ni `DEBUG` (relancés par le chef de projet), `migrate` sur base vierge et `makemigrations --check` OK. Relecture et ré-audit sécurité : OK, aucun bloquant.
- **Décisions :** limite de connexion par couple identifiant+IP avec délai croissant (pas de plafond par identifiant seul, pour éviter le verrouillage d'un tiers) ; OTP 3/h par numéro+IP et 10/jour par numéro ; `NUM_PROXIES` obligatoire hors DEBUG (`common.E001`) : à fixer à 1 derrière Nginx ; `backend/scratch/` supprimé.
- **Contrat pour le front (F1) :** réponses 429 avec `Retry-After`, endpoints logout/logout-all, KYC `download_url`, liste d'entreprises paginée à clés restreintes, commune cohérente avec la ville.
- **Points ouverts :** téléphone vendeur public (L0-10a, avec R2), ré-encodage des images d'annonces `.webp` (R2), vérification e-mail, cache partagé de production (DatabaseCache), alerte de bourrage distribué, `NUM_PROXIES` à mentionner à devops, 46 dossiers temporaires de tests anciens à purger. Prochaine étape : R2.

## 09/10/2026 — Vague 1 : ADR 0002 et audit du front

- **Décision (chef de projet, sur délégation de l'utilisateur) :** réinitialisation des migrations (L0-05). ADR 0002 rédigé par architecte-technique et accepté. Choix retenus : noms d'API conservés jusqu'à L0-11 ; `Deal` et Trust Score portés transitoirement dans `reviews` jusqu'à L0-07 ; app `platform` (vérifier la collision de nom dès R1) ; UUID v4 (à revoir en F-01) ; les fichiers `db.sqlite3` et `media/` de dev sont renommés, jamais supprimés.
- **Constat :** les apps mortes `users`, `offers`, `exchanges`, `chat` ne sont plus dans `backend/apps/` ; il reste `backend/scratch/` (L0-04) et `docker-compose.mysql.yml` + `mysql-init` (L0-02).
- **Audit sécurité du front (L0-17) :** aucun point bloquant ; 3 majeurs (jetons JWT dans localStorage, cache PWA de données privées, 21 vulnérabilités npm), 7 mineurs. Correctifs à confier à dev-frontend après le lint. Décision d'architecture sur le stockage des jetons (cookie HttpOnly + CSP) à prendre avec l'utilisateur. Questions juridiques LEG-PRV : téléphone vendeur public, consentement KYC, conservation des pièces.
- **En cours :** L0-01 (devops), L0-03 (dev-temps-reel), lint front (dev-frontend).

## 09/10/2026 — L0-01, L0-02, L0-03 livrés ; R1 et correctifs front en relecture

- **L0-01 (devops) :** dépôt Git unique à la racine, historiques des deux anciens dépôts fusionnés (sauvegardes dans `D:\Projects\cp-git-backup`), branches `main`, `backend`, `frontend`, CI GitHub Actions séparée par dossier. Rien n'est poussé ; remote à désigner. **Autorisation de push :** l'utilisateur autorise les `git push` sans redemander (09/10/2026) ; déploiements et services externes restent soumis à son accord.
- **L0-02 et L0-03 :** SQLite seul, MySQL archivé dans `docs/archive/mysql/`, Redis retiré (code et compose), 98 tests verts (relancés par le chef de projet). Relu (OK sous réserve) ; corrigé : volume `backend_private` pour les pièces KYC, `depends_on` du cron, timeout SQLite à 20 s, README backend. Reste à décider avant déploiement : mode WAL de SQLite.
- **L0-17 front :** lint à 0 erreur, tests réels, build vert, correctifs de l'audit (cache PWA des données privées, purge à la déconnexion, `withCredentials`, dépendances : 21 → 10 vulnérabilités). **Décision :** on accepte que les utilisateurs connectés n'aient plus de cache hors ligne sur les listes d'annonces et d'entreprises (la sécurité prime) ; un cache séparé par utilisateur pourra être étudié plus tard. **Risque accepté :** 5 vulnérabilités hautes restantes dans la chaîne de build Tailwind 3 (`braces`), sans effet à l'exécution ; corrigées par un futur passage à Tailwind 4. **À valider par l'utilisateur :** react-router-dom 7 (avis de redirection ouverte, saut de version majeure).
- **R1 du reset (dev-backend) :** `common`, `identity`, `catalog`, UUID, migrations régénérées, 126 tests verts (relancés par le chef de projet avec `DEBUG=True`). Audit sécurité d'`identity` : 3 bloquantes préexistantes (endpoint public des entreprises qui expose téléphone et e-mail, mot de passe en clair via `PATCH /me/`, liste noire JWT absente), plusieurs majeures (jeton d'accès à 1 h, politique de mot de passe, OTP, pièces KYC, décision KYC, réglages de production). Corrections en cours avant fusion. **Questions juridiques LEG-PRV à poser au client :** téléphone/e-mail vendeur public, consentement et conservation des pièces KYC, rôles habilités à ouvrir une pièce d'identité, contenu de l'AuditLog, sous-traitance SMS.
- **CI backend :** les tests exigent `DEBUG=True` (sinon `SECURE_SSL_REDIRECT` renvoie 301) alors que le workflow fixe `DEBUG=False` : à corriger avec des réglages de test dédiés et un hasheur rapide.

## 06/10/2026 — Décisions de l'utilisateur et lancement de la vague 1

- **Git :** un dépôt unique à la racine pour GitHub (au lieu de `backend` et `connect-grow` séparés), avec deux branches : `feat/front-phases-0-4` (travail front non commité) et `chore/L0-01-ci`. Aucun `git push` sans accord ; le dépôt GitHub cible reste à désigner.
- **Front phases 0 à 4** (design system, accueil, marketplace, fiche, authentification OTP, espace vendeur, PWA, découpage du code) : livrées directement par le chef de projet, hors circuit. Aucune relecture ni audit sécurité à ce jour ; `npm run lint` échoue (6 erreurs : `command.tsx`, `textarea.tsx`, `Messages.tsx`) ; textes des pages en dur. Rattrapage créé : L0-17 (puis L0-18 pour l'i18n).
- **Accord de l'utilisateur** pour L0-17 et pour la suppression du code mort de L0-04 (après vérification par l'architecte).
- **Lancés :** L0-01 (devops), L0-05 (architecte-technique, ADR proposé), L0-17 (audit sécurité du front ; correction du lint à suivre sur la branche front).

## 06/10/2026 — Mise en place de l'organisation par agents

- CDC passé en v1.2 : périmètre V1 aligné sur le brief du client, SQLite seul jusqu'à la fin du projet, lot 0 de mise en conformité.
- Création de `CLAUDE.md`, des 11 agents de `.claude/agents/`, du backlog et de l'ADR 0001.
- État constaté : 98 tests backend verts sur SQLite ; écarts avec la v1.2 listés dans le lot 0.
- Prochaine étape : L0-01 (CI) et L0-02 / L0-03 (SQLite seul, retrait de Redis).

## 2026-10-09 — Recette QA du lot 0 et corrections (L0-21, L0-22)
- qa-testeur : recette refusée (4 majeures : prix négatif, stock négatif/500, e-mail sensible à la casse, levée de suspension qui réactive un banni). Règles 3, 4, 10 OK ; règle 12 OK sauf soft_delete (réversible, voulu).
- dev-backend (L0-21) : toutes corrigées + 429 avec Retry-After, messages en français, LOGGING OTP en DEBUG, offres des comptes inactifs masquées, user_type en lecture seule. 753 tests verts. Migrations marketplace 0004 et identity 0003 (e-mails en minuscules).
- dev-frontend (L0-22) : types alignés, null géré, typecheck au build. 183 tests verts.
- Décisions : prix 0 accepté (« sur devis », à confirmer client) ; stock max 1 000 000 (garde-fou technique) ; pagination plafonnée reportée à L0-11.
- Points ouverts : stats/agrégats comptent encore les offres de comptes suspendus ; profils vendeurs publics de comptes suspendus ; ENTREPRISE sans business_profile ; fichier parasite D:\Projects	sc.out et dossier cp-wt-QAf à supprimer à la main.


## 2026-10-10 — Contact vendeur et consentement (L0-10a-b à d), audit et corrections (L0-23, L0-24)
- **ADR 0005** (architecte) : compte de contact distinct du numéro de connexion, consentement par canal (MESSAGE actif, appel et WhatsApp désactivés par défaut), révélation du numéro uniquement par POST authentifié, limitée, journalisée.
- **T1, T2, T5 fusionnés** (modèles, réglages de contact côté serveur et côté front). **L0-23** : tests au jour local (Africa/Kinshasa), corrige 4 échecs entre 00 h et 01 h.
- **Relecture + audit de T1/T2** : aucun critique. Majeur : course entre vérification et changement de numéro (numéro d'un tiers pouvant être « vérifié ») ; ContactPoint concurrent (500). **L0-24** (dev-backend) corrige : vérification conditionnelle, création concurrente, contrôle de phone_last4 à la révélation, garde SMS « compte neuf » (réglage `CONTACT_SMS_MIN_ACCOUNT_AGE_HOURS`, 24 h), SMS qui nomme son but, codes de contact masqués dans l'admin et purgés après usage. 836 tests.
- **T3 fusionné** (révélation, quotas 15/24 h par compte, 3/24 h compte neuf, 30/h par IP, liste « qui a demandé », signalement automatique après 3 jours de dépassement, réglages configurables). Relecture + audit : aucune fuite du numéro. Corrigés : verrou par visiteur (course), signalement automatique redevient actif après clôture, audit dédoublonné, Retry-After exact, IPv6 sur /64. **903 tests verts** (relancés par le chef de projet), migration marketplace 0006.
- **Décisions du chef de projet** : « compte neuf » = téléphone non vérifié OU inscrit depuis moins de 24 h ; anti-doublon de contact par canal ; fenêtre de 24 h en constante (dette règle 11).
- **Dettes / points ouverts** : consentement valable après changement de version du texte (LEG-PRV-03) ; migration marketplace 0005 mixte ; courses sous MySQL (REPEATABLE READ) ; limite IP en cache mémoire par processus (mono-processus ou cache partagé en prod), `NUM_PROXIES=1` + `X-Forwarded-For $remote_addr` à donner au devops ; CGNAT ; durée de conservation de l'AuditLog et des ContactEvent (LEG-PRV-05), information du visiteur avant le clic, IP dans le cache (LEG-PRV-07).
- **En cours :** T4 (preuve de message remis pour les avis, dev-backend), T6 (boutons de contact et « Qui a demandé », dev-frontend). Ensuite T7 (non-fuite), puis L0-09, L0-11, L0-13, L0-14, L0-18.
## 2026-10-10 — L0-13 : gel de `payments.Transaction` (dev-paiements)
- Constat : sur la branche `backend`, le module `payments` est déjà inerte par construction (R3, ADR 0002) : `urlpatterns = []`, aucune vue, aucun webhook, aucune commande cron, aucun admin. Le `FeatureFlag` annoncé n'existe pas (aucune occurrence dans le code).
- Décision : aucun interrupteur créé, car il ne garderait aucun code (code mort, et un réglage « activable » sans implémentation serait trompeur en matière financière). Le gel est garanti par l'absence de code et verrouillé par des tests (`FrozenModuleTests`). L1-12 livrera le module et son interrupteur (désactivé par défaut) en s'appuyant sur `FeatureFlag` (L0-16), avec journalisation AuditLog.

## 2026-10-10 (suite) — Contact vendeur terminé, branches réunies, lancement de L0-09
- **T4, T6 fusionnés, relus et audités** (aucun bloquant). Corrections L0-25 (délai d'avis compté depuis la remise, nom du visiteur nettoyé), L0-26 (fixture et contrat front, regex WhatsApp, texte d'information du visiteur). **Risque accepté** : un numéro révélé vaut preuve de contact pour un avis (surveiller le ratio avis/révélations).
- **Réunion des branches** : `main` = `backend` + `frontend`. Six conflits sur des copies anciennes (CI, requirements avec Redis, .env.example, ADR 0002 à 0004) : version de `backend` retenue.
- **Recette QA L0-10a : acceptée** (59 tests backend et 24 front ajoutés ; 972/283 tests). Corrigés : notification au nom nettoyé (L0-27), audit du consentement sans chiffres du numéro, `account_too_new` et masque serveur côté front (L0-28).
- **L0-13** : le module `payments` n'a aucune route ; tests de gel ajoutés ; interrupteur et `FeatureFlag` à livrer avec L1-12. Texte marketing « Laxpaie » du front à retirer en L0-18. Statut `HELD` (séquestre) contraire à la règle 9 : à écarter dans la refonte L1-12.
- **L0-09** : analyse (10 stories L0-09a à j, docs/specs/L0-09-compte-contextes.md). Décisions du chef de projet : découpage L0-09/L1-01/L1-02 validé ; éditeur sans droit sur l'identité de l'organisation ; téléphone vérifié exigé pour créer une organisation ; offre conservée par l'organisation ; migration de données (pas de reset) ; rôles en constantes (propriétaire, administrateur, éditeur, analyste) ; 10 organisations max par compte (réglage) ; organisation limitée au canal MESSAGE en intérim. ADR 0006 en cours (architecte). **Questions client Q-CLI1 à Q-CLI8** à poser (rôles, pièces KYB par type, contenu du contexte personnel, nombre d'organisations, consentement d'une organisation, conservation KYB, vérification du prestataire, unicité des noms).
- **L0-14** (backend) lancé : réglage `exchange_enabled`, éteint par défaut.

## 2026-10-10 (fin) — L0-09 compte unique et contextes : avancement
- **ADR 0006** (architecte) + amendements (questions du designer, KYB, API des organisations). Spécifications d'écran (designer-ux, 14 écrans, 11 décisions acceptées) ; équipe réduite en L0-09, gestion complète en L1-01.
- **Fusionnés dans `backend`** : T1 schéma identity (organisations, membres, rôles, capacités), T2 contexte actif `X-Context` + correctifs L0-30 (garde du compte sanctionné, garde-fou de routes), T3 profil prestataire. 1162 tests.
- **Branche d'intégration `integ/L0-09`** (JSON des offres/vendeur qui casse, fusion avec le front en une fois) : T4 pièces KYB et claims précis (1221 tests), T8 API des organisations et inscription sans type de compte (1296 tests). T5a (offres par contexte) en cours.
- **Front** : F1 infrastructure du profil actif fusionnée dans `frontend` (432 tests). F2 (pages) après T5a.
- **Décisions du chef de projet** : lecture KYB permise pour une organisation suspendue ; NIF visible seulement des propriétaires/administrateurs ; noms mêlant plusieurs écritures refusés ; codes de claim alignés sur l'ADR ; fichiers KYB ré-encodés sans EXIF, contenu actif PDF refusé ; verrou de nom dès qu'une pièce est en attente ou validée.
- **Prérequis de production notés (ADR 0006 §18-19)** : antivirus, limite de corps Nginx, cache partagé pour les limites de débit, test de concurrence MySQL, purge KYB (réglage à 0 tant que LEG-PRV n'a pas répondu).
- **Dettes** : chemin de secours pour une organisation sans propriétaire (L1-01), invitation avec acceptation de la cible avant tout ajout de membre exposé, détection de collision de noms avec une organisation vérifiée, motifs de refus codés, `can_reply` N+1 (T5).
- **Incident** : deux agents interrompus par la limite de session API ; travail repris sans perte (états vérifiés dans les worktrees).

## 2026-10-24 — Unification des branches dans `main`
- **Décision de l'utilisateur** : une seule branche durable, `main` ; branches temporaires seulement en cas de besoin, supprimées après fusion. `CLAUDE.md` §9 mis à jour.
- **Fait** : fusion de toutes les lignes de travail (`backend`, `frontend`, intégration L0-09, T1 à T5b, F1, F2, recettes, ADR 0005 et 0006) dans `main`. Conflits : uniquement le journal (deux ajouts en fin de fichier, conservés).
- **Vérifié sur `main`** : backend 1399 tests verts, `makemigrations --check` propre et migrations appliquées sur base vierge ; front lint 0 erreur, 599 tests, build OK, typecheck OK.
- **Nettoyage** : 55 branches supprimées (toutes contenues dans `main`, contrôle `--no-merged` vide) ; 28 dossiers de travail supprimés (liens `node_modules` retirés avant, pour ne pas toucher l'original) ; restes `cp-wt-QAf` et `cp-wt-T1` supprimés. Il ne reste que `main` et le dossier `D:\Projects\cp`.
- **À noter** : `backend/db.sqlite3` du dossier principal est à l'ancien schéma (avant la réinitialisation des migrations UUID) : `makemigrations`/`migrate` y échouent avec `InconsistentMigrationHistory`. À recréer (supprimer puis `migrate`) ; non touchée sans accord (CLAUDE.md §7).
- **Reste de L0-09** : T6 (avis et notifications par contexte, destinataires d'équipe), T7 (contact et messagerie d'organisation), T9 (conversion des anciens comptes entreprise, contraction : retrait de `BusinessProfile`, `user_type`, `Offer.seller`, passerelles `save()`), T10 (recette). Dettes et prérequis de production : ADR 0006 §15, §17-§19.

## 2026-10-24 — L0-09 T6 et T7 fusionnées dans main

- **T6** (avis et notifications par contexte) : réponse à un avis par capacité `review.reply`, `is_post_owner` par lot, événements `review_posted` v3 et `offer_expiring_soon` v2, notifications d'équipe, de statut vendeur et de décision KYB, purge à la révocation, à la rétrogradation et au retour d'un membre, auteurs d'une offre d'organisation pour la modération. Relecture approuvée ; audit sécurité sans critique : un majeur (compte sanctionné qui lisait encore les notifications d'organisation) corrigé. ADR 0006 §19.5.
- **T7** (contact et messagerie d'organisation) : `contact-settings` par contexte, canaux effectifs d'une organisation, révélation via le contact propre de l'organisation, événements contact/échange en v2, conversations côté organisation (acheteur seul participant), messages conservés au départ d'un membre (`Message.sender` SET_NULL, migration 0003), refus d'écriture vers une organisation suspendue ou archivée, révocation des consentements quand l'interrupteur se ferme, acheteur abrégé pour l'équipe. Relecture approuvée ; audit sans critique ni majeur (minors traités). ADR 0006 §19.6.
- **Fusion** : cinq conflits mécaniques résolus par moi (catalogue d'événements, `notify`, import d'événements, garde-fou de routes, ADR). Suite complète sur `main` : **1568 tests OK**, `makemigrations --check` propre. Branches temporaires et dossiers de travail supprimés ; il ne reste que `main`.
- **Dettes** : `messaging.services.get_context_names` doublonne `identity.get_context_names` (à supprimer) ; noms d'organisation dans les titres de notification ; conservation des notifications d'organisation et de l'historique (LEG-PRV) ; `IdentitySettings` fermé par `QuerySet.update()` ne révoque pas les consentements ; vider l'outbox avant déploiement ou tolérer v1 (déjà toléré).
- **Reste de L0-09** : adaptation du front (notifications `context`, `available_channels`, `sender_context`, fixtures), T9 (conversion et contraction), T10 (recette).

## 2026-11-09 — L0-09 : F3, conversion (T9-1) et contraction (T9-2) livrées

- **F3** (front, commits a85a453, 52822e6) : notifications avec contexte, réglages de contact par contexte, messagerie par contexte, fixtures réelles T6/T7. Relue ; 668 tests front.
- **Page blanche** (4ffaac7) : cause réelle non reproduite (accueil OK en dev, en production et dans les tests avec API en panne). Ajout d'un écran de secours racine (`ErrorBoundary`) et par route, rechargement unique d'un fichier de page défaillant. À vérifier chez l'utilisateur : premier lancement lent de Vite, Service Worker obsolète, base de dev à l'ancien schéma.
- **T9-0** (57b1335) : assistant de tests `owner_kwargs`, tests sans `Offer.seller` ni `BusinessProfile`.
- **T9-1** (d442323, 3140664) : migrations de conversion (identity 0011, marketplace 0010, visibility 0006, reviews 0006, moderation 0005). Un propriétaire désactivé ou sous sanction bloquante donne une organisation SUSPENDED ; vérification jamais recopiée ; pièces KYB rattachées ; localisation du compte non reprise. Relecture + audit sécurité : corrigés ; routes `kyc/documents/` historiques retirées ; visibilité d'une organisation conditionnée à un propriétaire actif non sanctionné.
- **T9-2** (67c914a, 72e65d1) : contraction (identity 0012-0014, marketplace 0011-0012, visibility 0007-0008) : retrait de `BusinessProfile*`, `User.user_type`, `KycDocument.business_profile`, `Offer.seller`, `DailyVisibilityCounter.seller`, passerelles ; `setup_roles` (permission `suspend_organization`) ; gardes qui refusent une base non convertie, ordre imposé. Réactivation par le personnel encadrée (pas d'organisation ARCHIVED, conflit d'intérêts), décision KYC refusée sur organisation non active. Tags `pre-L0-09-conversion` et `pre-L0-09-contraction`. Suite : 1626 tests backend, 685 front. Décision de l'utilisateur déléguée (« d'accord avec tes recommandations »).
- **Dettes** : T9-3 (purge d'un compte supprimé, en cours) ; `LegacyAccountMapping` et `legacy_business_profile_id` conservés jusqu'à la réinitialisation de fin de projet (LEG-PRV : durée) ; DDL MySQL non transactionnel à rejouer avant production ; double validation de la rétention KYB ; accès modérateur à `identity.user` ; `scripts/check_outbox_concurrency.py` et `scripts/recette_contrat_http.py` à rejouer contre un serveur ; bandeau d'organisation suspendue (UX-SUSP, spec en cours).

## 2026-11-09 — L0-09 terminée (T9-3, B-SUSP / F-SUSP, T10)

- **T9-3** (7297ea8, 15492ce, 79afd42) : purge des contextes USER et PROVIDER à la suppression d'un compte ou d'un profil prestataire (événement `identity.seller_context_removed`, abonnés marketplace/visibility/reviews, suppression des fichiers d'offres). Suppression de compte refusée (409) sous signalement grave ouvert (compte, offres, avis reçus ou écrits, messages envoyés), sous sanction bloquante en cours, ou comme seul propriétaire d'une organisation active ou suspendue. ORGANIZATION jamais purgée. Index `viewer_key` (visibility 0009).
- **UX-SUSP / B-SUSP / F-SUSP** (35aa69f, 6e3822a, b604e62, 8795e15) : `GET accounts/contexts/` expose `status` et `unavailable` ; vue d'état, section « Organisations indisponibles », alerte « profil perdu » ; notification de statut à toute l'équipe avec lien `/organizations/<id>`.
- **T10 recette** (cca8ec4, a16a516) : 49 tests de recette ajoutés (`common/tests_recette_l009.py`), script `recette_contrat_http.py` rejoué (170 étapes, 0 écart). Anomalies corrigées : annuaire public listant une organisation à propriétaire sanctionné, double soumission de la création d'organisation (réponse idempotente sous 10 s), script de recette périmé, spec `last_owner`.
- **Suites finales sur main** : backend 1739 tests OK, `makemigrations --check` propre ; front 732 tests, lint 0 erreur, build OK.
- **Dettes ouvertes** : questions LEG-PRV (conservation des sanctions, signalements et avis après suppression ; identifiant pseudonymisé des bannis ; sort d'une organisation SUSPENDED sans propriétaire ; `LegacyAccountMapping`) ; Q-SUSP1 (canal de support), Q-SUSP3 (restauration d'une organisation archivée), Q-SUSP5 (prévenir hors application les propriétaires d'organisations converties suspendues) ; TOCTOU de la garde de suppression ; alerte sur livraisons `dead` de l'outbox ; fichiers orphelins après crash ; DDL MySQL non transactionnel à rejouer avant production ; endpoints d'équipe et « supprimer mon compte » avant L1-01 ; réinitialisation des migrations en fin de projet (MySQL).
- **Prochain** : L0-11 (`/api/v1/` et plafond de pagination), L0-18 (i18n finale, « Laxpaie » de la landing), puis Lot 1.

## 2026-11-09 — L0-11 : API versionnée, pagination plafonnée, OpenAPI

- **Backend** (9a50eca, acc660a, 07d5591) : tout sous `/api/v1/` (ancien préfixe : 404, pas de double montage), pagination commune plafonnée (défaut 20, plafond 100, réglages validés au démarrage), middleware de cache aligné, OpenAPI via `drf-spectacular==0.30.0` (`GET /api/v1/schema/` public, structure seulement ; `docs/` Swagger en DEBUG uniquement), 84 chemins documentés, `X-Context` et Bearer décrits. ADR 0007.
- **Front** (bdb89dc, 590d299) : `VITE_API_URL` par défaut en `/api/v1/`, règles de cache du Service Worker (rien de privé cacheable, garde-fous valables pour toute version), le client ne demande jamais plus de 100 par page.
- **Vérifié sur main** : backend 1760 tests OK, `makemigrations --check` propre ; front 739 tests, lint 0 erreur, build OK ; script de recette HTTP rejoué : 170 étapes, 0 écart.
- **Dettes** : 50 type hints OpenAPI manquants et 3 paramètres de chemin non typés ; mise à jour forcée du Service Worker à prévoir dans le runbook de déploiement ; si un `.env` local du front existe, y mettre `/api/v1/`.

## 2026-11-09 — L0-18 terminée ; L1-01 lancée (analyse, ADR 0008, spec d'écran, B1)

- **L0-18** (dev-frontend, relu) : tous les textes visibles de `connect-grow/src` passent par `fr.ts`. Garde-fou `i18n-guard.test.ts` + `src/test/i18n-scan.ts` (renforcé après relecture : mots isolés, attributs en expression, ternaires, `toast`, pluriels seulement avec `count`). Composants shadcn traduits (« Close » → « Fermer ») ; carousel, pagination, breadcrumb et sidebar, jamais importés, supprimés ; `chart.tsx` gardé pour le lot 1. Commits `0686e94`, `5cc045e`, `cd67cf6`, `8e6c303`. Vérifié par le chef de projet : lint 0 erreur, 749 tests, build OK. Texte « Laxpaie » absent du front.
- **Dette L0-18** : clés dynamiques `t(\`x.${y}\`)` vérifiées sur le préfixe seulement ; le scanner reste une heuristique.
- **L1-01 — analyse** (analyste-fonctionnel) : `docs/specs/L1-01-organisations.md`, 12 stories (a à l). Décisions du chef de projet : invitations par lien à usage unique (C1), le personnel n'attribue aucun rôle dans cette tâche (C2) ; revendication et secours (L1-01i, j, l) en attente des réponses du client.
- **L1-01 — plan** (architecte) : ADR 0008 et contrat `docs/specs/L1-01-contrat-api.md` (11 routes). Valeurs de départ validées : invitation 7 jours, 20 en attente, historique 30 jours ; règle `last_effective_owner` liée aux offres actives ; ressaisie du mot de passe pour transfert, promotion vers OWNER et rétrogradation d'un OWNER. Les UUID de comptes internes sont autorisés dans l'audit et l'outbox (règle 12), jamais nom, téléphone, e-mail ni jeton.
- **L1-01 — D1** (designer-ux) : `docs/specs/L1-01-ecrans-equipe.md` (équipe, invitations, page d'acceptation, blocages de suppression).
- **L1-01-B1** (dev-backend) : endpoints d'équipe, commits `0768fee`, `2581cc2`, `4f6577e`. Relecture : un majeur (quota `org_sensitive` consommé par DELETE). Audit sécurité S1 : aucune faille critique ni majeure ; mineures (limiteur d'échecs non atomique, cas « même rôle »). Corrections renvoyées au développeur (aller-retour 2).
- **Dettes et prérequis de production** : cache partagé entre processus (les limiteurs sont par processus avec LocMem) ; un co-propriétaire sanctionné ne peut être ni rétrogradé ni retiré (chemin de secours L1-01j) ; test `PermissionDefaultsTests.test_every_route_refuses_anonymous_unless_explicitly_public` échoué une fois dans un run complet, non reproduit (investigation demandée).
- **Questions client** : regroupées dans `questions.md` à la racine (à tenir à jour). Bloquantes : Q-CLI8, Q-L1-6, Q-L1-8, Q-CLI6.

## 2026-11-09 (suite) — L1-01 : B1 validée, F1 livrée

- **B1 validée** (backend) : corrections de relecture et d'audit (`b2308bc`, `92ba6f4`) : quota `org_sensitive` limité au transfert et aux PATCH sensibles, limiteur d'échecs de ressaisie atomique, cas « même rôle » avant la ressaisie, un seul `owners_changed` par transfert, contrat amendé (UUID de comptes internes autorisés dans l'audit et l'outbox). Vérifié par le chef de projet : 1865 tests backend OK. Le test des routes anonymes qui avait échoué une fois ne s'est pas reproduit (cause probable : fichier modifié par un autre commit pendant le run, non prouvée).
- **F1 livrée** (dev-frontend, relue : approuvée, aucun bloquant ni majeur) : écran Équipe, onglet Membres (changement de rôle, retrait, transfert, ressaisie du mot de passe, 9 codes d'erreur, routes en NetworkOnly dans la PWA). Commits `dd91312`, `74cdeaf`, `2b40281`.
- **Mineures de F1 à reprendre au début de F2** : (1) vider le mot de passe et appeler `mutation.reset()` après échec réseau, 5xx ou erreur de champ ; (2) test `use-organization-team.test.tsx` faible (`every` sur un cache possiblement vide) ; (3) ajouter les tests de non-conservation du mot de passe (stockage, réseau coupé, réouverture) ; (4) invalider `organizationKeys.internal` sur `DENY_OBJECT_STATE` et `DENY_SECURITY` ; (5) annonce lecteur d'écran en double (toast + région `aria-live`), à surveiller en recette ; (6) ligne retirée visible tant que le rechargement n'est pas fini.
- **À faire en F2** : prop `dismissible` de `ResponsiveDialog`, onglet Invitations, bouton « Inviter une personne ». **À vérifier en recette** : focus au clavier et Drawer mobile dans un vrai navigateur.
- **Dette de recette** : la base locale `backend/db.sqlite3` est à l'ancien schéma (décision de l'utilisateur en attente avant de la recréer).

## 2026-11-09 (suite 2) — L1-01 : backend terminé (B2a, B2b, B4), F2 lancée

- **B2a** (868bcb3, 5f82d76) : `OrganizationInvitation` + `INVITABLE_ROLES`, migrations identity 0015 et 0016 (réversibles, vérifiées sur base vierge), réglages (7 jours, 20 en attente, 30 jours d'historique, provisoires), commande `expire_invitations` + cron, type d'événement, 4 throttles. Relue : approuvée.
- **B4** (8af0e35) : `GET me/account-deletion-blockers/`, décision unique partagée avec `assert_account_removable` (T9-3 inchangée), throttle `account_blockers`. Relue : approuvée.
- **B2b** (950c4b5, 2770cf3, d89dc4f) : services d'invitation (jeton haché, usage unique, mises à jour conditionnelles sous verrou d'organisation), vues, événement `organization_invitation_changed`, abonné `notify_invitation_outcome`, clé `via`, balayage de l'inviteur, drapeaux provisoires du catalogue retirés avec test d'engagement inversé. **Audit S2 : aucune faille critique** ; majeur corrigé (quota d'organisation compté après l'autorisation, plus de déni de service par un non-membre) ; `decline` aligné sur le contrat (404 uniforme si organisation inactive) ; rôle invité revérifié à l'acceptation ; compteur d'échecs limité aux jetons mal formés ou inconnus ; étiquette sans caractères de contrôle ni bidi. ADR 0008 et contrat §2 amendés.
- **Vérifié par le chef de projet** : suite backend complète 1998 tests OK sur d89dc4f.
- **Mineures facultatives restantes (B2b)** : étiquette : refuser aussi U+200B, U+061C, U+2060, U+00AD, U+206A-206F et écrire les caractères en échappements ; ADR §5.1 : ajouter `role_not_invitable` aux raisons d'audit et à l'aperçu ; documenter que le quota d'organisation est consommé avant la validation du rôle (borné à 20/h par compte) ; scinder la ligne longue de `invitations.py` (≈ l.371). À traiter dans un lot unique de fin de L1-01.
- **Registre MySQL créé** : `docs/suivi/RECETTE_MYSQL.md` (8 cas, dont deux acceptations simultanées du même jeton, acceptation contre révocation, deux derniers propriétaires). À rejouer en F-01.
- **Questions client ajoutées** (`questions.md`) : LEG-PRV-invit-1 à 3 (conservation des invitations, étiquette libre, lien porteur transmis à un tiers).
- **Dettes** : cache partagé entre processus en production (limiteurs par processus avec LocMem) ; `NUM_PROXIES` et `X-Forwarded-For` réécrit par Nginx ; `public_display_name` à déplacer dans un module de bas niveau (import tardif) ; 4xx des invitations sans `no-store` explicite (sans secret).
- **En cours** : F2 (front des invitations, avec reprise des six mineures de F1). Ensuite F3, relecture, audit sécurité front unique (jeton), recette L1-01.

## 2026-11-25 — Réponses du client (Q1 à Q36) et décisions de l'utilisateur

- **Réponses du client** reçues : `docs/client/ConnectePlus_Reponses_Consolidees_Q1-Q36.md` (Q1-Q35 verrouillées, Q36 troc : proposition de l'équipe attendue). Analyse d'impact (analyste-fonctionnel) : `docs/specs/impact-reponses-client-Q1-Q36.md` : 15 contradictions (dont 10 avec du code livré), 18 ajustements, aucune règle verrouillée de CLAUDE.md §4 contredite.
- **Décisions de l'utilisateur (25/11/2026)** : (1) tout intégrer au lot 1 (suppression de compte, passes et Premium, Aide et Support, périmètres par branche, vérification du prestataire selon le risque) ; (2) invitation comme Administrateur autorisée, avec confirmation par l'émetteur avant ouverture des droits ; (3) nomination d'un Administrateur principal : acceptation de la personne promue, notification de tous les administrateurs principaux, ressaisie du mot de passe, revue Connecte+ seulement pour les organisations à vérification renforcée.
- **Décisions du chef de projet** : libellé « Propriétaire » remplacé par « Administrateur principal » (code technique `OWNER` conservé) ; plafond de 10 organisations remplacé par de l'anti-abus ; L1-01i/j/l sortis de L1-01 vers L1-02 ; F3 (blocages de suppression dans Paramètres) en pause jusqu'à l'ADR de fermeture de compte.
- **Lancé** : ADR 0010 (gouvernance des organisations) par l'architecte. F2 : corrections livrées (9adc9dd, 8deb5ae, 818dc32), vérification et relecture en cours.
- **Dépôt GitHub** : remote `origin` = https://github.com/architectejo/connect-grow.git (historique distant = ancêtre du nôtre, avance rapide possible). **Push refusé (403)** : le compte connecté `anicetboendock-collab` n'a pas le droit d'écriture. En attente d'accès.
- **Travail d'une autre session** non commité : ADR 0009 et specs L1-11/L1-12 (12/11), `backend/apps/common/locking.py`, `tests_c0.py`, modifications de réglages ; `connect-grow/vitest.config.ts` et `src/test/setup.ts`. Non touchés.

## 2026-11-25 (suite) — L1-01-F2 validée, D2 et B5 livrées

- **F2** (dev-frontend, 3 allers-retours) : onglet Invitations, dialogue avec lien affiché une fois, page publique `/organization-invitation`, jeton en fragment puis `sessionStorage` (daté 60 min, lié au compte, effacé en fin de session), session expirée → « Lien incomplet ». Relue (approuvée au 3e tour), audit sécurité front OK sous réserve. Vérifié par le chef de projet : lint 0 erreur, 1032 tests, build OK. Tests instables identifiés et stabilisés (premiers rendus à froid de `App.resilience` et `SellerProfile`).
- **Prérequis de déploiement (audit front)** : en-têtes Nginx `Content-Security-Policy: frame-ancestors 'none'`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`. Risque accepté : l'URL d'invitation reste dans l'historique global du navigateur (ADR 0008).
- **D2** : `docs/specs/L1-01-ecrans-gouvernance.md` (13 composants, ~150 clés). Décisions : pas de lien d'aide tant que le module Aide n'existe pas ; pas d'historique des nominations closes en V1 ; pas d'alerte de nomination sur l'aperçu.
- **B5** (10e5b00) : « Administrateur principal » dans tous les textes backend, code `OWNER` et codes d'erreur inchangés, migration 0017 cosmétique (no-op). Relue : approuvée. Suggestions reportées à B6 (balayage de test non vide, schémas OpenAPI, harmonisation du contrat §1-§5).
- **Environnement** : l'interpréteur du projet est `D:\Projects\cp\.env\Scripts\python.exe` (le `python` du PATH pointe ailleurs). À préciser dans CLAUDE.md §7.

## 2026-11-25 (suite 2) — DEV-01 : dossier du front renommé `connect-grow/` → `frontend/`

- **Livré (devops)** : `git mv connect-grow frontend` (historique conservé, `node_modules/` et `dist/` déplacés avec le dossier). Chemins mis à jour dans `CLAUDE.md`, les agents (`designer-ux`, `dev-frontend`, `devops`, `qa-testeur`), `.github/workflows/frontend-ci.yml` (filtres `paths`, `working-directory`, cache npm), `.gitignore`, le README du front, le CDC (deux exports), les ADR 0004 et 0006, les specs, et les chemins du front cités par les tests de recette backend (`common/tests_recette_contact.py`, `tests_recette_lot0.py`) et `backend/scripts/recette_contrat_http.py`.
- **Inchangé** : nom du paquet npm, textes d'interface, URL du dépôt GitHub `architectejo/connect-grow`. Les entrées passées de ce journal gardent l'ancien chemin `connect-grow/` (historique).
- **Pour les développeurs** : fermer les terminaux et serveurs Vite ouverts sur l'ancien dossier ; travailler désormais depuis `frontend/`.

## 2026-11-25 (suite 3) — B6, F1-bis, FVERIF validées et poussées ; B7 lancée

- **B6** (34552a1, 0dbadff, 5db4cb4, af31aca, b8aae3b) : rôle « Membre » (`org.view_internal`, `org.leave`), périmètre sur l'appartenance (ORGANIZATION seul actif), migration 0018. Audit : un Membre lisait les offres non publiques (corrigé) ; périmètre désormais fermé par défaut à tous les points d'autorisation et dans les invitations. Décisions : `scope` absent = inchangé, changements de périmètre journalisés ; détail des pièces KYB et motifs de refus réservés à `org.verification_submit` (éditeur, analyste et membre ne voient que l'état agrégé). Vérifié : 2091 tests backend.
- **F1-bis** (9b4f727, e1f6237) : « Administrateur principal » dans tout le front, rôle Membre, périmètre affiché, tableau de bord explicite sans `stats.view`. Écart accepté : Membre déjà attribuable par « Changer le rôle ». Vérifié : 1055 tests.
- **FVERIF** (10bb6aa, 08cb27a) : page Vérification sans requête `kyc/documents/` pour les rôles sans `org.verification_submit`. Vérifié : 1061 tests.
- **Poussé sur GitHub** : `main` jusqu'à 49cb8c8 puis jusqu'à cette entrée.
- **Lancé** : B7 (invitations v2 : Administrateur avec confirmation par l'émetteur, Membre invitable, aperçu enrichi), audit S3 à suivre.
- **Dettes** : tests de conversion legacy liés au schéma 0011 (à rendre indépendants avant B8) ; fixture `verification_mixed_restricted` écrite à la main ; 159 avertissements OpenAPI hors L1-01 ; suite front fragile sous charge (fichiers `vitest.config.ts` et `setup.ts` d'une autre session à reprendre) ; hiérarchie des titres des composants communs ; textes provisoires jusqu'à F5.

## 2026-11-26 — L1-01-B7 validée ; ADR 0011 et specs L1-17

- **B7** (9963966, 48f4492, 6adf9d9, 98cdbbd ; 3 allers-retours) : invitations v2. Rôles invitables Administrateur, Éditeur, Analyste, Membre selon `can_delegate` ; acceptation d'une invitation Administrateur en deux temps (202, aucun droit avant confirmation). **QG-2 tranché par l'audit S3 : code de rattachement** à 6 chiffres (empreinte HMAC, temps constant, 5 essais puis rejet, régénérable par la personne), en plus du nom abrégé et de l'indice de téléphone ; transmission **de vive voix uniquement**. Rejets automatiques des attentes quand l'émetteur est retiré, désactivé (y compris par l'admin Django) ou sanctionné, avec filet dans `expire_invitations`. Une seule notification à la confirmation. Migrations 0019 et 0020 réversibles avec gardes. Vérifié par le chef de projet : 2176 tests backend.
- **ADR 0011** (cycle de vie et restrictions des organisations) + contrat L1-17 amendé (A-L17, D-L17), stories `docs/specs/L1-17-cycle-de-vie-organisations.md`, écrans `docs/specs/L1-17-ecrans-cycle-de-vie.md`. Décisions : `DENY_RESTRICTION` réservé aux membres (acheteur : refus neutre), `org.confirm_activity`, `restricted_capabilities`, table de compatibilité mesures/actions, archivage « par Connecte+ » visible. Questions client QC-1 à QC-9 ajoutées.
- **Dettes** : erreur 500 possible sous SQLite en concurrence (`database is locked`) à traiter avec le verrou commun de l'ADR 0009 ; la future clôture de compte (ADR 0012) doit passer par `set_account_active`.
- **En cours** : F2-bis (front des invitations v2), puis B8.

## 2026-11-27 — L1-01-B8 et F2-bis validées

- **B8** (6f99449, a50bb13, 0de029f ; 3 allers-retours) : fin du plafond de 10 organisations (Q22). Revue de création à la 5e création sur 30 jours (organisation invisible du public jusqu'à la levée), 3 revues en attente au plus par créateur, plafond technique caché de 200 appartenances (toutes appartenances actives, quel que soit le statut), `org_create_burst` (2/h, créations effectives) et `org_create` (5/jour, tentatives), refus neutre `409 account_review_required` journalisé, invitations bloquées pendant la revue (`409 organization_under_review`). Groupe « Vérification » créé, seul détenteur de la levée (séparation des fonctions). Tests de conversion legacy rendus indépendants du schéma courant. Migrations 0021 et 0022. Audit S5 : majeures levées. Vérifié : 2219 tests backend.
- **F2-bis** (8e68024, 56b2e94, cff406b, 0a44b51 ; 3 allers-retours) : front des invitations v2 (invitation Administrateur ou Membre, code de rattachement affiché une seule fois et jamais conservé, file à confirmer, nouveau code, avertissement d'autorité, aperçu enrichi). Audit front : gestionnaire de mots de passe neutralisé, code effacé de façon synchrone à `pagehide`, réponse 202 perdue gérée. Vérifié : 1167 tests front.
- **Incident** : coupures de session pendant l'écriture → fichiers remplis d'octets nuls (un test front, puis l'ADR 0010 et le contrat L1-01 dans a50bb13). Restaurés depuis le commit parent et réappliqués (0de029f). Contrôle des octets nuls ajouté avant chaque push.
- **Reportés à B9** : seuils de revue modifiables par le seul groupe Vérification (l'Administrateur peut aujourd'hui les assouplir, journalisé) ; journalisation du refus au plafond à la confirmation et à `add_member` ; file de revue dédiée au groupe Vérification.
- **Dettes** : taux de `org_create_burst` en valeur de repli tant que `settings.py` (modifications de l'autre session) n'est pas repris ; seuil de revue déductible (question client QG-1bis) ; renommage sans nouvelle revue (L1-02g).

## 2026-12-05 — L1-01-B9 et F4 validées ; F5 livrée ; B10 lancée

- **B9** (4468752, cd5c7b3, f076660, bf64f1e ; 3 allers-retours) : nomination d'un Administrateur principal (ressaisie, acceptation, notification de tous, revue « Vérification » en organisation renforcée, retrait possible de l'acceptation pendant la revue), niveau d'assurance, D7, retrait de `transfer-ownership/` et de `PATCH role=OWNER`, migration 0023. **Audit S4 : majeure corrigée** (retrait d'une catégorie sensible qui sortait l'organisation de la vérification renforcée) : niveau protégé par un service unique, signaux et queryset ; commande `persist_assurance_levels` lancée par `docker-entrypoint.sh`. Superutilisateur : doit être dans le groupe Vérification. Suite backend complète verte.
- **F4** (3aa58fd, 4643031, d317e44) : création sans plafond, bannière et badge « en cours d'examen », invitations bloquées pendant la revue. Vérifié avec F5 : 1284 tests, lint 0 erreur, build OK.
- **F5** (86f5956, 622f9e4) : nominations côté front à la place du transfert ; relue (approuvée avec remarques), corrections en cours.
- **Reportés à B10** : levée de la revue de création encore ouverte à un superutilisateur hors groupe Vérification (`organizations.py` `_ensure_creation_review_permission`) ; notification « refusée » envoyée même après un retrait d'acceptation ; `bulk_create(update_conflicts=True)` non protégé sur `HighAssuranceCategory` ; contrat §7.3.5 (conflit d'intérêts plus large que décrit).
- **À noter** : le commit `cd5c7b3` embarque la suppression d'un fichier front et ne compile pas côté front seul (réparé par `86f5956`).
- **Prérequis de production** : `persist_assurance_levels` ; taux `org_create_burst`, `nomination_create_org`, `staff_review` à déclarer dans `settings.py`.

## 2026-12-05 (suite) — L1-01-B10 et F6 validées : le développement de L1-01 est terminé

- **B10** (9a1efdb, b2fdf45 ; 2 lots) : état « administration à régulariser » (`primary_admin_state`, `primary_admin_missing_since`), commande horaire idempotente `sync_organization_governance`, organisation MISSING invisible du public, cumul avec la suspension, aucune promotion automatique ; migration 0024. Notifications d'entrée et de sortie limitées aux OWNER et ADMIN ; bannière servie à tous les rôles. Reprises de B9 : levée de revue réservée au groupe Vérification, texte `declined` neutre, `bulk_create(update_conflicts)` refusé sur les catégories sensibles. Audit : OK sous réserve, aucune critique ni majeure. Vérifié : 2323 tests backend.
- **F6** (a775186, eb6bdf5, 22eeb8b) : bannière et badge « administration à régulariser » sans lien d'aide ni promesse de promotion, enfants d'`OrganizationPage` remontés à chaque changement d'organisation (fenêtres et saisies ne survivent plus), 14 mutations sensibles en `networkMode: "always"`. Vérifié : 1326 tests front, lint 0 erreur, build OK.
- **Dettes** : erreur 500 possible sous SQLite en concurrence (verrou commun ADR 0009) ; fenêtre MySQL du cas MYSQL-09 ; bannière MISSING non affichée sur une organisation suspendue (contrat : `governance` absent de `unavailable`, à traiter en L1-17) ; taux des throttles `org_create_burst`, `nomination_create_org`, `staff_review` à déclarer dans `settings.py` ; `D:\tmp_f6.log` et `D:\tmp_b4.sqlite3` à supprimer à la main.
- **Suite** : recette de L1-01 par qa-testeur, puis L1-17 (cycle de vie des organisations, spécifié).

## 2026-12-05 (fin) — Recette L1-01 validée

- **qa-testeur** : 8 scénarios exécutés sur un serveur réel et une base SQLite temporaire (21 comptes fictifs) : création et revue, équipe et rôle Membre, invitations avec code de rattachement, nominations, état « administration à régulariser », blocages de suppression, absence de fuites (196 entrées d'audit, 201 événements, 84 notifications). Aucune anomalie bloquante ni majeure. Rapport : `docs/suivi/RECETTE_L1-01.md`.
- **Anomalies** : (mineure) le 429 de `org_create_burst` révèle la durée de la fenêtre, reporté en C0-429 car `exception_handler.py` appartient à une autre session non commitée ; (cosmétiques) contrat §7.6 et §7.3.4 alignés sur le comportement par le chef de projet.
- **Cas navigateur seul** (focus, drawer mobile, lecteurs d'écran, bfcache, copie du lien) et MySQL : listés dans le rapport, à rejouer avant production.
- **L1-01 est clôturée** (hors F3, en pause). Suite : L1-17.

## 2026-12-07 — Première vague de la démonstration client

Consigne de l'utilisateur : développeurs seuls jusqu'à la démo ; relecture, audit, recette et design formel reportés.

- **L1-17-B1** (dev-backend) : cycle de vie et suspension totale des organisations, migrations 0025-0026, retour arrière rejoué.
- **DEMO-A** : page publique d'organisation, suivi, publications (app `follows`, front).
- **DEMO-B** : « Sur devis », type de vendeur, recherche et tris, partage.
- **DEMO-C** (dev-paiements, dev-frontend) : plans, paiements avec faux fournisseur, promotions « Sponsorisé ». `payments.Transaction` supprimé (migration 0002, refusée si la table n'est pas vide).
- **Données de démo** : `seed_demo`, guide `docs/DEMO.md`.
- **Vérifié** : 2557 tests backend (agent d'intégration), 447 relancés par le chef de projet (payments, follows, common), 1438 tests front, lint sans erreur, build ; achat de promotion joué sur un serveur réel (succès puis échec).
- Les modifications non commitées de l'autre session (`settings*.py`, `.env.example`, `locking.py`, `exception_handler.py`, `openapi.py`, `tests_c0.py`, ADR 0009) sont commitées ici : le code en dépend.

### À faire après la démo (obligatoire avant tout paiement réel ou mise en ligne)
- Audit sécurité : paiements, suivi et publications, cycle de vie (dont lecture des pièces de vérification sous suspension).
- Relecture de tout le lot, dont l'exception au test de frontières (`identity.0025` dépend de `moderation.0005`) et le lien WhatsApp `api.whatsapp.com`.
- Recette QA, essais en navigateur, aperçus de partage côté serveur, quotas des plans non appliqués, ADR 0009 toujours « proposé ».

## 2026-12-07 (suite) — Deuxième vague de la démonstration

Développeurs seuls (relecture, audit, recette et design formel reportés après la démo, sur instruction de l'utilisateur).

- **DEMO-D** (dev-paiements, dev-frontend) : événements, calendrier par ville, `.ics`, billets QR signés, contrôle d'entrée, annulation avec demandes de remboursement (approbation manuelle). Le faux fournisseur simule le reversement direct ; le garde reste actif pour tout autre fournisseur. Dépendance front ajoutée : `qrcode-generator` (MIT, 7,7 ko).
- **DEMO-E** : offres d'emploi, candidatures (CV PDF en stockage privé), appels d'offres à soumissions scellées. Dette : pas de chiffrement au repos (CDC §4.2).
- **DEMO-F** (dev-temps-reel) : messagerie et notifications en direct (WebSocket, jeton envoyé dans la première trame, jamais dans l'URL), boîte d'équipe, repli HTTP.
- **DEMO-G** : statistiques par offre, profil et promotion, export CSV, comptage des affichages « Sponsorisé » avec anti-gonflage.
- **DEMO-H** : campagnes ONG et dons, abonnements aux services (renouvellement par nouveau paiement, aucun prélèvement automatique).
- **Vérifié par le chef de projet** : backend hors `identity` (1538 tests : 217 + 557 + 764) ; front : 1644 tests, lint sans erreur, build OK.
- **Écarts à trancher** : validation des campagnes par la modération avant publication (CDC §3.12) non faite ; capacités `event.*` et « recruteur » absentes (réutilisation de `offer.*`) ; pas de liste nominative de participants (contrat §6) ; aucun lien vers les formules d'abonnement depuis la page d'une organisation.
- **Questions juridiques ouvertes** : LEG-NPO-02 (dons en ligne en RDC), LEG-NPO-06 (reçu fiscal), LEG-PAY-01/02/08 (reversement direct), LEG-TAX-01.
- **Après la démo** : audits (paiements, billets, CV, appels d'offres scellés, messagerie), relecture, recette, aperçus de partage côté serveur.

## 2026-12-07 (fin) — Restrictions ciblées (L1-19-B2) et liens d'accès

- **L1-19-B2** (dev-backend) : sept mesures ciblées et refus `DENY_RESTRICTION` (réservé aux membres détenant la capacité), route `restrictions/` avec divulgation limitée, admin complet et catégories configurables, restrictions système pour B3 et B4, événement et notifications, AuditLog sans donnée personnelle. Aucune migration. Champ `status` dérivé conservé (retrait après le front du cycle de vie).
- **DEMO-LIENS** (dev-frontend) : menu « Découvrir », liens depuis la page d'organisation, le profil vendeur et l'accueil, entrée « Statistiques ».
- **Vérifié par le chef de projet** : `identity` 1284 tests, backend hors identity 1538 tests, front 1644 tests, lint sans erreur, build OK.
- **À trancher** (B2) : `PROFILE_EDIT_BLOCK` et `PUBLICATION_BLOCK` bloquent aussi des actions de `campaigns`, `payments`, `events`, `jobs`, `subscriptions` ; `mark_offer_sold` reste bloquée sous `PUBLICATION_BLOCK` ; `MESSAGING_BLOCK` refuse aussi contact et échange ; groupe « Vérification » sans levée des restrictions `restoration` (B4).
- **Reste du cycle de vie** : B3 (fermeture, dormance), B4 (restauration), B5 (changement de nom), front F-L17-1 à 4, audit S-L17-2.

## 2026-12-07 (soir) — L1-17-B3 : fermeture, dormance, orpheline, reprise

- **B3** (dev-backend) : `closure/` (POST, DELETE), registre d'obligations (vide en V1, échec fermé), finalisation par `process_organization_lifecycle`, dormance et `resume/`, étape orpheline (restriction système puis archivage), archivage par le personnel, notifications ; `archive/` supprimée ; migration 0027, retour arrière rejoué.
- **Vérifié** : 2736 tests (agent), 236 relancés par le chef de projet ; `makemigrations --check` propre.
- **À trancher avec le client (QO-8)** : durées de dormance, de restriction et d'archivage d'une organisation sans administrateur principal.
- **Dette** : aucun module ne s'est encore inscrit au registre d'obligations (billets, paiements, campagnes, abonnements).

## 2026-12-08 — L1-17-B4, L1-20-B5 et front du cycle de vie

- **B4** (dev-backend) : restauration d'une organisation archivée par demande, double contrôle, revérification (restriction système), expiration, notifications ; migration 0028. Aucune route : administration seulement.
- **B5** (dev-backend) : changement de nom contrôlé (`legal_name`, historique, demandes, pièces justificatives exclues des badges, revue du groupe « Vérification ») ; migration 0029, retour arrière rejoué.
- **F-L17-1 à 3** (dev-frontend) : écran « Restrictions », vue indisponible par axe, bannières, fermeture avec mot de passe, annulation, reprise après dormance (1746 tests front).
- **À trancher avec le client** : durées de restauration (30 jours) et de demande de nom (60 jours) provisoires ; remise à zéro des pièces à un simple changement de nom d'affichage.
- **Audits reportés après la démo** : S-L17-2 à S-L17-4 (restrictions, restauration, changement de nom).

- **F-L17-4** (dev-frontend) : demande de modification du nom (formulaire, justificatifs, suivi, annulation), `legal_name` dans le profil, message du nom verrouillé.
- **Vérifié par le chef de projet (08/12)** : `identity` 1480 tests, modération + notifications + common + marketplace 860 tests, front 1771 tests, lint sans erreur, build OK ; `makemigrations --check` propre.
- **Cycle de vie des organisations (L1-17, L1-19, L1-20)** : développement terminé (B1 à B5, F-L17-1 à 4). Reste : audits S-L17-1 à S-L17-4, relecture, recette, valeurs des durées (QO-8).

## 08/12/2026 — Lot démo : localisation, push, KYB précis, Facebook, back-office

- **L1-10** (dev-backend, dev-frontend) : app `geo` (consentement, positions arrondies à 500 m, filtre « près de moi », distance arrondie, provenance avec seuil 10 configurable). Visiteur anonyme : 403 `geo_consent_required`.
- **L1-08** (dev-temps-reel, dev-frontend) : abonnements Web Push (fournisseur factice par défaut, `pywebpush` non installé), préférences par type, résumé quotidien `send_daily_digest` (cron 07:00), désabonnement en un clic.
- **L1-02** (dev-backend, dev-frontend) : badges précis (code, portée, date, expiration), type NIF, historique des décisions `KycDecision`, `GET .../badges/` public ; badge global « Organisation vérifiée » retiré du front (`verification_summary` reste côté API, à trancher avec le client).
- **L2-10** (dev-backend, dev-frontend) : app `social`, jeton de page chiffré, publication automatique événements/campagnes/emplois (fournisseur factice ; Meta non testé), commande `publish_social_posts` (cron 5 min).
- **L1-15** (dev-backend, dev-frontend) : interrupteurs de fonctionnalités (middleware central, 403 `feature_disabled`), tableau finance et exports CSV, step-up OTP du personnel ; pages `/admin/features` et `/admin/finance`.
- **Vérifié** : lots backend verts (504 puis 898 tests), `makemigrations --check` propre, lint 0 erreur, build OK.
- **Points ouverts** : SMS réel pour le step-up, droits du personnel non exposés au front, pas de relecture ni audit (géolocalisation, push, KYB, Facebook, step-up, middleware d'interrupteurs) avant la démo, durées et textes de portée à valider par le client.

## 09/12/2026 — Aide et Support, filtre par organisation, correctif 429

- **L1-21** (dev-backend, dev-frontend) : app `support` (centre d'aide modifiable en admin, demandes de support connecté ou visiteur avec jeton, groupe « Support », notifications), pages `/aide`.
- **DEMO-3** (dev-backend, dev-frontend) : `?organization=` sur événements, campagnes, emplois, appels d'offres ; onglets sur la page publique d'une organisation.
- **C0-429** : plus aucune durée dans le corps des 429, `Retry-After` arrondi à la minute.
- **Vérifié** : lot backend 582 tests OK, `makemigrations --check` propre, lint 0 erreur, build OK.
- **Points ouverts** : aucun e-mail de support (jeton visiteur à conserver), corps d'article en texte brut, relecture/audit après la démo.

## 09/12/2026 (suite) — Profil vendeur, fermeture de compte, aperçus de partage

- **L1-04** : profil vendeur complété (ville, commune, catégorie, abonnés, ancienneté ; suivre, avis par contexte).
- **F3** : section « Fermer mon compte » (blocages) ; la fermeture elle-même passe par le support, aucun endpoint de fermeture en V1 à ce stade.
- **L1-12-OG** : pages `GET /api/v1/share/<kind>/<id>/` avec balises Open Graph ; le bouton « Partager » copie cette URL (offres, vendeurs, organisations ; événements/emplois/campagnes sans bouton). HTTPS et réglage Nginx requis en production.
- **À trancher avec le client** : horaires et zone de service (aucun champ), ville du prestataire, TROC-01, fermeture de compte en libre-service.

## 09/12/2026 (fin) — Passage de démonstration sur serveur réel

- Base temporaire (migrate, `setup_roles`, `seed_demo`) et `runserver` réel : 33 appels publics, connectés et d'organisation. Tous répondent comme attendu : 200 sur les listes, pages publiques, badges, notifications, push, consentement géo, blocages de suppression, connexion Facebook, historique KYB et support ; 403 pour le personnel sur le back-office (compte non habilité) ; 404 neutre sur un aperçu de partage inconnu ; 403 `geo_consent_required` sans consentement.
- Suites complètes : backend 3149 tests (1 échec de `Retry-After` corrigé, fichier relancé OK), front 1849/1851 puis les 2 échecs i18n corrigés (46 tests ciblés OK).
- Non fait : parcours dans un navigateur réel (interface), à faire par un humain avant la démo ; relectures, audits et recettes après la démo.

## 09/12/2026 (soir) — Données de démonstration, droits du personnel, finitions

- **DEMO-4** (dev-backend) : `seed_demo` crée aussi positions géo, page Facebook fictive et publications, demandes de support, abonnement push, pièces KYB validées, interrupteurs allumés et comptes `support`, `finance`, `verif` ; `docs/DEMO.md` avec un scénario par module.
- **DEMO-5** (dev-backend, dev-frontend) : bloc `staff` sur `GET accounts/me/` ; `/admin/*` protégé côté front, lien « Administration » pour le personnel habilité ; calendrier filtrable par organisation ; garde UUID sur campagnes, emplois et appels d'offres.
- **DEMO-6** (dev-backend) : `identity.set_requirement_validity` ; badges de démonstration avec échéances (base neuve requise pour les voir).
- **F-DEMO-4** (dev-frontend) : partage sur événements, emplois, campagnes ; lien Aide dans la barre mobile ; Markdown sûr pour les articles d'aide.
- **Vérifié** : backend 580 tests OK, `makemigrations --check` propre ; front 1881/1882 puis le test fautif corrigé (UUID invalide dans le test), lint 0 erreur, build OK.

## 09/12/2026 (nuit) — Parcours navigateur et corrections

- **Parcours dans Chrome** (agent polyvalent, base temporaire, aucun fichier du dépôt modifié) : fil principal de la démo OK ; anomalies relevées puis corrigées : nom masqué par le bandeau de couverture (empilement puis lisibilité en thème clair), pluriels, statuts finance en clés brutes, avertissement React, heure coupée de la messagerie, accents des images, notification redondante, compte `demo.admin` manquant pour `/admin/features`, contact depuis une fiche non gouverné par l'interrupteur « Messagerie ».
- **Revérifié dans Chrome** : page organisation et prestataire (thèmes clair et sombre), messagerie, Facebook, statistiques, finance, `/admin/features` avec step-up.
- **Non vérifié** : affichage mobile (viewport non redimensionnable par l'outil), « Près de moi » avec position autorisée, achat d'abonnement, don, scan d'un vrai billet, changement de nom avec nom verrouillé, messagerie en direct entre deux fenêtres.
- **Vérifié** : front 1887 tests OK, lint 0 erreur, build OK ; backend lots verts.

## 14/12/2026 — Retours de démonstration, relectures et audits

- **Retours client** : calendrier des événements public, achat de billets ouvert à tous avec inscription obligatoire avant l'achat, plusieurs billets par achat ; les pages sont lentes (REM-1, PERF-1 au backlog).
- **REM-1** (dev-frontend) : le visiteur choisit type et quantité (boutons − et +), puis crée un compte ou se connecte ; retour sur la fiche avec sa sélection, aucun achat automatique ; bloc Billets avant la description sur mobile ; « Événements » dans la barre du bas pour les visiteurs ; texte sous le QR.
- **UX-FIX-1** (dev-frontend) : audit UX (designer-ux) ; dix correctifs mobile (détail d'un post, mentions vérifiées en entier, onglets d'organisation, bouton Suivre, double rangée d'onglets, « Mes billets », zones tactiles de 44 px).
- **PERF-2** (dev-frontend) : bibliothèque de formulaires sortie du premier chargement, préchargement des pages au survol, galerie paresseuse. Gain modeste côté navigateur ; la lenteur est à chercher côté API (PERF-1, rapport non rendu : agent interrompu).
- **R-FRONT-1** : abonnement push retiré à la déconnexion (bloquant de relecture) ; code de suivi invité effacé.
- **R-BACK-1** (dev-paiements) : faux 409 à l'annulation d'un achat, comparaison des montants avec frais, cas de rapprochement pour paiement sans service rendu, CSV finance neutralisé, motifs de remboursement fermés, webhook (signature avant limite), annulation d'événement vendu réservée au propriétaire ou à l'administrateur, fenêtre de scan, cache partagé (`createcachetable`), groupe « Modération financière ».
- **R-BACK-2** (dev-backend) : double publication Facebook (prise en charge `SENDING`), verrous `lock_row` sur jobs, tenders, social, obligations de fermeture d'organisation, push différé (`send_push` chaque minute), SSRF du push fermé (liste blanche), tri de `geo.nearby`.
- **S-DONNÉES-1** (dev-backend) : en partie livré avant interruption (voir backlog) ; reprise à contrôler.
- **Recette QA lot 2** : 7 parcours sur 7 sans anomalie bloquante ni majeure (13 tests).
- **À trancher avec le client** : plafond de 5 billets, plafond par compte, billets nominatifs, validation des ONG avant collecte (ECA-01), CGU et confidentialité, précision de la géolocalisation, durées de conservation, agrégateur Mobile Money.

## 15/12/2026 — REM-2 (partie personnel) : vérifier l'authenticité d'un billet

- **Livré** (dev-backend, dev-frontend) : `POST /api/v1/events/manage/<id>/verify/`, lecture seule, réservé au personnel (même droit que le check-in). Réponses `authentic` / `used` / `cancelled` / `not_recognized` (identique pour faux, autre événement, inconnu), sans donnée de l'acheteur, avec `event_status`. Saisie du jeton ou du code court `TKT-…`. Quota par compte configurable (`verify_per_hour_per_account`, 600 par défaut), 429 avec Retry-After. Audit `TICKET_VERIFIED` (sans jeton) et `TICKET_VERIFY_THROTTLED`. Index `AuditLog (actor, action, created_at)`. Front : bouton « Vérifier le billet », bandeau de mode vérification, teinte distincte de « Entrée valide ».
- **Contrôles** : audit sécurité (aucun bloquant ; 4 corrections mineures faites), relecture (aucun bloquant ; confusion vérifier/valider traitée), recette QA (8 scénarios verts), tests events + moderation verts.
- **Décisions** : course du quota acceptée et documentée ; le scan caméra valide l'entrée par défaut, une case bascule en mode vérification seule.
- **Points ouverts** : page publique de vérification (porteur, tiers) en attente du client ; durée de conservation de l'AuditLog ; toute purge future doit garder 1 h d'historique ; caméra et mobile réels non testés ; suite backend complète non relancée après REM-2.

## 17/12/2026 — ECA-04 : CGU et politique de confidentialité

- **Textes** (chef de projet) : `backend/apps/identity/legal_texts/cgu.md` et `confidentialite.md`, version `2026-12-v1`, rédigés d'après le CDC §2.1 et les règles verrouillées ; passages « À valider par un juriste » et champs « [À compléter] » (raison sociale, RCCM, contacts, durées de conservation). Relus contre le code réel (fermeture de compte par le support, avis après contact seulement, signalement réservé aux connectés, corbeille limitée aux offres).
- **Backend** (dev-backend) : `GET /api/v1/accounts/legal/`, `legal/<kind>/` (limite 300/h par IP), `me/legal/` ; champs obligatoires `accepted_terms_version` et `accepted_privacy_version` à l'inscription, contrôlés avant l'OTP ; modèle `LegalAcceptance` (document, version, date, source ; ni IP ni agent) créé dans la transaction de création du compte ; admin en lecture seule ; comptes de démo avec acceptation (`source='seed'`). Migration `identity 0032`.
- **Frontend** (dev-frontend) : pages `/cgu` et `/confidentialite` (Markdown sûr étendu aux tableaux et encadrés), liens dans la case d'inscription, le pied de page et Paramètres > Sécurité (« Documents acceptés »).
- **Contrôles** : relecture (aucun bloquant ; textes corrigés), audit sécurité (défaut moyen corrigé : suppression admin d'un compte bloquée par la cascade). Backend : suite complète 3268 OK puis `identity` + `common` 1825 OK après corrections ; `makemigrations --check` propre. Front : lint 0 erreur, build OK, tests concernés verts ; 6 tests échouent déjà sur HEAD (Stats, use-jobs-tenders, MembersPanel, OrganizationNameChange, OrganizationRestrictions, geo), hors périmètre.
- **Points ouverts** : validation juridique (Code du numérique, ordonnance-loi 23/010) ; conservation de la preuve après suppression du compte ; réacceptation (ECA-04b) ; empreinte du texte accepté ; `ContactConsentAdmin` (ECA-04c).

## 24/12/2026 — [dev-B] BUG-PDF : téléchargements refusés en 406

- **Défaut** : le front demandait `application/pdf` ou `text/csv` seul. DRF n'a pas de rendu pour ces types et répondait 406 avant d'exécuter la vue, à tous les utilisateurs. Touchés : CV des candidatures, documents de soumission, exports CSV des statistiques et de la finance.
- **Livré** (dev-frontend) : `application/json` ajouté à l'en-tête `Accept` dans `lib/recruitment.ts`, `lib/stats.ts` et `lib/backoffice.ts`. L'erreur d'un téléchargement PDF est relue en JSON : le refus des soumissions encore scellées a son propre message. Droits d'accès inchangés, aucun changement côté serveur.
- **Contrôles** : relecture approuvée avec remarques, aucune bloquante. `apps.jobs` : 14 tests OK. Tests existants des exports (`platform_core.tests_backoffice`, `visibility.tests_stats` : 46 OK) et des appels d'offres (`tenders.tests` : 12 OK) rejoués avec l'en-tête exact du front, sans fichier modifié. Front : eslint, 41 tests ciblés et build OK.
- **Non fait** : suites complètes backend et Vitest (ni migration ni réglage dans ce correctif) ; essai dans un navigateur. `use-jobs-tenders.test.tsx` garde son échec déjà connu (voir ECA-04).
- **Points ouverts** : BUG-PDF-b au backlog.

## 25/12/2026 — [dev-B] Lot ECA-17, ECA-04b, ECA-04c, ECA-07, ECA-06-S3, BUG-EVT-AVIS

- **ECA-17** (dev-backend) : `EventsSettings.default_max_per_order` (5 par défaut, de 1 à 100), appliqué aux nouveaux types de billets et ramené au maximum par commande. Migration `events 0004`, types existants inchangés. Baisser le maximum ne bloque plus les autres modifications d'un type. Nom d'un type limité à 60 caractères à l'écran, comme dans l'API.
- **ECA-04b** (dev-backend, dev-frontend) : `POST accounts/me/legal/`, `GET accounts/legal/<kind>/versions/`, `?version=` ; empreinte de chaque texte publié, contrôlée par un test. Bandeau non bloquant et Paramètres : l'accord est lié aux versions affichées, le lien ouvre la version exacte. Une requête n'est plus rejouée si le compte connecté a changé (`api/client.ts`).
- **ECA-04c** (dev-backend) : un compte avec des consentements de contact est de nouveau supprimable par l'admin ; un prestataire ne l'est pas tant que ses obligations ne sont pas contrôlées (ECA-04d). Droit vérifié avant la garde. 401 au lieu de 500 au rafraîchissement du jeton d'un compte supprimé.
- **ECA-07** (dev-frontend) : onglet Abonnements sur la page d'organisation, onglet Campagnes réservé aux ONG, onglet dans l'adresse (`?tab=`), « Retour » d'une formule vers la page de l'organisation.
- **ECA-06-S3** (dev-backend, dev-frontend) : capacités `event.*` propres aux événements, sans changement de droit (matrice de 252 appels identique avant et après). Déployer le serveur avant le front ; retour arrière sur le front seulement (ADR 0006 §22.2).
- **BUG-EVT-AVIS** (dev-backend) : un détenteur de billet au compte supprimé n'empêche plus les autres d'être prévenus d'une annulation ou d'un report.
- **Relectures et audits** : aucune remarque bloquante restante. Audit de sécurité favorable pour ECA-04b, ECA-04c et ECA-06-S3. Recette : six stories validées ; écrans d'ECA-04b et d'ECA-06-S3 et toute l'ECA-07 vérifiés par lecture du code et par leurs tests, pas à l'écran.
- **Contrôles backend** : suite complète, 3 330 tests, 2 échecs. Le premier venait du lot (une route d'ECA-04b sans déclaration de contexte) : corrigé, ses tests et ceux de `common` passent (63), la suite entière n'a pas été relancée après cette ligne. Le second est un test fragile de `common` (score arrondi, horloge non figée), sans rapport avec le lot, signalé à dev-A (B-006). `makemigrations --check` : aucun changement.
- **Contrôles front** : lint 0 erreur, build réussi, suite complète de 2 044 tests en 8 tranches. Deux échecs restants, dans des modules de dev-A non touchés par le lot (`geo.test.tsx`, `Stats.test.tsx`) : le test attend 1 s alors que l'écran relance la lecture après 1 s ; signalés (B-007). Même défaut corrigé dans `use-jobs-tenders`, `OrganizationNameChange` et `OrganizationRestrictions`. Les autres échecs de la première passe étaient des délais dépassés sur une machine saturée : fichiers relancés seuls, tous verts.
- **Points ouverts** : ECA-04d, ECA-04e, ECA-04f, ECA-06-F (décision du client), ECA-07b, ECA-17b, ECA-17c, BUG-NOTIF-COMPTE. L'écran principal de `/messages` n'affiche pas le bandeau des CGU. Aucun essai dans un navigateur ni sur téléphone.

## 25/12/2026 — [dev-B] Analyses ECA-09 et ECA-11, contrat des droits emplois et campagnes

- **ECA-09** (analyste-fonctionnel) : `docs/suivi/stories/ECA-09.md`, stories S1 à S6, 9 questions au client. Les questions de présélection seront livrées fermées tant que trois réponses manquent (critères interdits, durée de conservation, texte de consentement).
- **ECA-11** (analyste-fonctionnel) : `docs/suivi/stories/ECA-11.md`, stories S0 à S6, 12 questions au client. Vidéo : lien sortant ouvert au clic recommandé, sans lecteur intégré.
- **ECA-CAP** (architecte-technique) : `docs/suivi/plans/CAPACITES-JOB-CAMPAIGN.md`, ADR 0006 §23 et 0011 §19. Première étape sans changement de droit.
- **Décision du chef de projet** : fermer, dépublier ou supprimer une offre d'emploi restera permis quand la publication est bloquée (ECA-CAP-J). Le classement des campagnes (ECA-CAP-C) attend l'utilisateur.
- **Points ouverts** : BUG-PHOTO et BUG-JOB-VERROU, constats de lecture à reproduire. Aucun code dans cette entrée, aucun test lancé.

## 25/12/2026 — [dev-A] PERF-1b, ECA-02, ECA-05-P ; ECA-03 Q1 validé

- **PERF-1b** (dev-backend, dev-frontend) : l'accueil se charge en un appel `GET /api/v1/home/` (cache par bloc, invalidation, budget SQL), avec repli sur les anciens appels. Relecture en 3 tours (approuvé avec remarques), recette QA validée avec réserves. Suites dans PERF-1c (taille du cache `shared`, port de l'en-tête `Host`, budget SQL par bloc).
- **ECA-02** (dev-backend) : chiffrement au repos des soumissions d'appels d'offres (AES-256-GCM par enveloppe). Relecture en 3 tours, contre-audit OK sous réserve (`X-Accel-Buffering` et `sensitive_post_parameters` corrigés), recette QA 9/9 (25 tests). Écrans ECA-02-F (dev-frontend) : soumission illisible signalée, bouton « Attribuer » désactivé. Suites ECA-02b ; questions d'exploitation et juridiques ECA-02-Q pour l'utilisateur.
- **ECA-05-P** (dev-paiements) : `payments.services.get_refund_summary` et `get_refund_summaries`, en lecture seule, pour ECA-05 de dev-B. Audit OK sous réserve, relecture approuvée avec remarques, corrections faites. Consignes d'appel transmises à dev-B (contrôle du demandeur, minimisation côté organisateur).
- **Contrôles** : suite complète sur `8f11015` (PERF-1b, ECA-02, ECA-02-F) : 3 417 tests en 2 h 34, 1 échec et 1 erreur dus à la charge de la machine (`RatingsDoNotRankTests`, dépendant de l'horloge ; `NumProxiesCheckTests`, `manage.py check` en sous-processus au-delà de 120 s), qui repassent seuls (7 OK). ECA-05-P : `apps.payments` 170 OK. Après rebase sur le lot de dev-B (conflits de fusion sans logique métier dans `api/types.ts` et le backlog) : tests croisés `home`, `events`, `identity`, `common`, `tenders`, `payments`, plus `makemigrations --check`, lint et contrôle des types du front, avant le push.
- **ECA-03 Q1** (dev-backend) : noyau des quotas des plans et réglages à ligne unique. Relecture en 3 tours (approuvé avec remarques), audit OK sous réserve, recette QA validée avec réserves (33 tests de recette). Rebasé, fusion prévue avec SEC-DJ42 après une suite complète.
- **Décision du chef de projet** (délégation de l'utilisateur) : exemptions de l'ADR 0012 D5 validées. La levée d'un masquage de modération et les actions du personnel ne sont pas soumises au quota.
- **Lancés en parallèle** : ECA-03 Q2 (offres), Q3 (équipe) et ECA-03-S. ECA-03-S couvre la commande de réparation (acteur obligatoire, contrôle des droits, bascules sensibles), les anomalies de recette A1 à A3 et le droit d'ajout d'une ligne de réglages (signalé par dev-B). Q4 (crédits) et F1 (front) viendront après ECA-03-S.
- **SEC-DJ42** (devops) : Django 4.2.0 → 4.2.30, sans changement de code, prêt sur sa branche. Suite complète en 4.2.30 puis push ; mise à jour des environnements partagés coordonnée avec dev-B.
- **Points ouverts** : SEC-DJ52 (Django 5.2 LTS, accord de l'utilisateur attendu) ; Q-GEO-1 ; ECA-02-Q ; demandes de dev-B (B-007) : tests d'écrans `geo.test.tsx` et `Stats.test.tsx`, signalement des emplois et des campagnes, `features.py`, `demo_giving.py`.
- **Après rebase sur le lot de dev-B** : tests croisés, 2 275 tests, 1 échec dû à l'horloge. Corrigés par le chef de projet (tests seulement) : ce test (horloge figée) et deux délais de tests d'écrans (`geo`, `Stats`) ; 4 tests backend et 47 tests front relancés, OK.

## 25/12/2026 — [dev-B] Lot événements, photos, comptes et session

- **ECA-06-S1a** (dev-backend, dev-frontend) : catégories d'événements (référentiel du back-office, filtre public, choix de l'organisateur). Migration `events 0006` ; lancer `seed_event_categories` une fois par environnement. La fiche ne propose plus l'achat quand la billetterie est coupée.
- **ECA-06-S7** (dev-backend) : corbeille des événements (mise à la corbeille, restauration, suppression définitive, purge à 30 jours, cron de 2 h 12), migration `events 0007` (vider la corbeille avant un retour arrière). Les écrans restent à faire (S7-F).
- **Décision du chef de projet** : un événement déjà publié une fois ne se supprime plus immédiatement (409 `event_was_published`) ; il reste en corbeille jusqu'à la purge. Raison (audit) : un faux événement pouvait être effacé aussitôt après une fraude, et un éditeur pouvait tout vider. Les brouillons restent supprimables tout de suite. L'audit garde le titre et les dates.
- **ECA-05a** (dev-backend, dev-frontend) : billets en PDF avec QR, par billet et par commande, 60 par heure et par compte. Nouvelle dépendance ReportLab 4.5.1 (accord de l'utilisateur), avec `charset-normalizer` 3.5.3 : installer `requirements.txt` avant de démarrer.
- **ECA-17b, ECA-17c** : la fiche annonce la quantité que l'achat accepte ; réglages de la billetterie en français, modifiables par un administrateur (migration `events 0005`), plafond par défaut annoncé à l'organisateur.
- **BUG-PHOTO, ECA-11-S0** : photo trop lourde ou illisible refusée en 400 (événements, campagnes, publications, profil), ancien fichier effacé, retrait à l'écran.
- **BUG-JOB-VERROU, BUG-EVT-AVIS-b, BUG-NOTIF-COMPTE** : statut de candidature verrouillé ; avis exacts pour un acheteur remboursé ; un compte supprimé ne bloque plus les avis aux autres.
- **SEC-SESSION** (dev-frontend) : un onglet n'agit plus avec un autre compte que celui affiché ; déconnexion immédiate.
- **SEC-ADMIN-COMPTE** (dev-backend) : l'administration n'écrit plus un compte en entier ; purge des pièces d'organisation planifiée (2 h 35).
- **Relectures et audits** : aucune remarque bloquante restante ; audits de sécurité favorables.
- **Contrôles** : suite backend complète, 3 700 tests, 3 échecs : un venait du lot (un test de `marketplace` appelait l'administration des comptes avec un formulaire simplifié), corrigé et rejoué avec les tests voisins (226 verts) ; la suite entière n'a pas été relancée après. Les deux autres sont des tests d'audit de dev-A sensibles à l'horodatage, verts rejoués seuls. `makemigrations --check` : aucun changement. Front : suite complète de 2 223 tests en 8 tranches, 5 échecs : le garde-fou i18n venait du lot (corrigé, fichiers touchés rejoués) ; deux tests de l'accueil passent seuls (charge) ; deux tests de soumissions de dev-A échouent aussi sur `main` sans le lot. Lint sans erreur, types et build réussis
- **Points ouverts** : L1-24-KYC (bloquant avant production), ECA-06-S7-F, ECA-06-S7-H, ECA-05-R, MOD-EVT, BUG-PHOTO-b2, SEC-ADMIN-b. Aucun essai dans un navigateur, sur téléphone ni sur MySQL.

## 26/12/2026 — [dev-A] Migration Django 5.2 LTS approuvée ; ECA-03 en intégration

- **Décision de l'utilisateur** : migration vers Django 5.2 LTS approuvée (ADR 0014), après la fusion d'ECA-03, avec les quatre points de l'ADR.
- **ECA-03** : Q1, Q2, Q3 et les suites de relecture (ECA-03-S) assemblés avec Django 4.2.30 sur la branche `integ/ECA-03`, sans conflit. Suite complète en cours, relancée application par application après deux coupures. Q4 (crédits de promotion) et F1 (écrans) lancés en parallèle.

## 28/12/2026 — [dev-A] ECA-03 (quotas des plans) fusionné en local

- **Demande de l'utilisateur** : travailler en local, sans push ; recommandations acceptées.
- **Livré** : ECA-03 Q1 à Q4, ECA-03-S, écrans F1, Django 4.2.30.
- **Décision** : au remboursement total d'une formule, les promotions payées avec ses crédits sont suspendues sans restitution (ECA-03-R1, dev-paiements). La relecture et l'audit ont fait ajouter : sanction du personnel conservée, remboursement traité avant l'activation (plan et promotion à l'unité, ECA-03-R2).
- **Correctif** : le code d'erreur d'un téléchargement refusé se lit sans `Blob.text` (deux tests d'écrans d'ECA-02).
- **Contrôles** : suite backend complète, 37 lots, 4 050 tests verts ; paiements 353 tests verts après R1 et R2 ; front en 8 tranches, les échecs rejoués puis corrigés.
- **Points ouverts** : recette de Q2 à F1, R1 et R2 ; ECA-03-R1-F, ECA-03-R3, ECA-03-S2, ECA-03-S3 ; conditions de vente (LEG-PAY-05).

## 29/12/2026 — [dev-B] Droits emplois et campagnes, corbeille, accueil, catégorie obligatoire

- ECA-CAP (droits `job.*` et `campaign.*`), ECA-06-S7-F (écrans de la corbeille), ECA-06-S7-H avec D1 et D2 (événement retiré de l’accueil, catégories semées et droits).
- ECA-06-S1b : la catégorie est désormais obligatoire pour publier un événement ; lancer `seed_event_categories` avant toute publication sur un nouvel environnement.

## 30/12/2026 — [dev-A et dev-B] Ciblage par commune, partage LinkedIn, message de limitation

- **ECA-08-S2** (dev-paiements) : promotions ciblées par commune ; une promotion n'est servie que si la ville et la catégorie de la cible correspondent à la consultation ; un ciblage jamais diffusable est refusé à l'achat, sans débit. Relecture, audit et contre-audit faits ; recette à faire.
- **ECA-14** (dev-frontend) : partage LinkedIn et « Publier aussi sur mes réseaux », relu.
- **C0-429** : le correctif était déjà en place ; test et backlog complétés.
- **Contrôles** : front en 8 tranches, build et types ; les deux échecs (un test de partage à mettre à jour, un délai dépassé sous charge) ont été repris ; 188 tests serveur touchés, aucune migration oubliée. La suite serveur complète n'a pas été relancée.
- **Points ouverts** : ECA-08-C, ECA-08-T, ECA-08-V (remboursement ou report : question au client, LEG-PAY) ; report des deux nouvelles règles du CDC dans le Claude Doc partagé.
