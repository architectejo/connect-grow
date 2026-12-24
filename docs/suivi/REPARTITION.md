# Répartition du travail — dev-A et dev-B

Mise en place le 24/12/2026. Deux sessions Claude Code travaillent en parallèle sur le même dépôt. Chacune joue le rôle de **chef de projet** décrit dans `CLAUDE.md` (elle délègue aux agents de `.claude/agents/`, fait relire, vérifie, tient le suivi). Toutes les règles de `CLAUDE.md` s'appliquent aux deux : règles verrouillées du client (§4), choix techniques (§5), Definition of Done (§2.4), demandes à l'utilisateur avant tout ce qui est listé en §1.

Principe : **chaque développeur est propriétaire de modules entiers**. On ne touche pas à un module de l'autre sans passer par la section « Demandes entre développeurs » en bas de ce fichier. Cela évite les conflits de fichiers et de migrations.

## 1. Propriété des modules

### Backend (`backend/apps/`)

| Propriétaire | Applications |
|---|---|
| **dev-A** | `payments`, `platform_core`, `marketplace`, `tenders`, `home`, `catalog`, `common`, `moderation`, `ranking`, `geo`, `visibility` |
| **dev-B** | `identity`, `events`, `campaigns`, `jobs`, `messaging`, `notifications`, `social`, `interactions`, `reputation`, `follows`, `reviews`, `subscriptions`, `support`, `accounts` (ancien) |

`backend/backend/settings.py`, `backend/backend/urls.py` et `.env*` sont **partagés** : on n'y ajoute que des lignes, jamais de réorganisation (voir §4).

### Frontend (`frontend/src/`)

| Propriétaire | Zones |
|---|---|
| **dev-A** | pages d'accueil et marketplace (`Index`, fiches d'offres, éditeur), `hooks/use-home*`, quotas et plans (jauges, sélecteur Payer / Crédit), promotions, appels d'offres, composants `components/landing`, `components/post`, `components/promotions`, `components/tenders` |
| **dev-B** | événements (`components/events`, pages `Events*`), page d'organisation et équipe (`OrganizationPage`, `components/organization`), paramètres et CGU (`Settings`, `LegalPage`), emplois, campagnes, messagerie, partage (`components/share`), notifications |

Fichiers frontend **partagés** : `api/types.ts`, `App.tsx`, `i18n/locales/fr.ts`, `components/layout/*`. Règles en §4.

## 2. Tâches de dev-A

En cours (lancées avant la répartition, ne pas reprendre) :

1. **ECA-02** — chiffrement des soumissions d'appels d'offres (branche `worktree-agent-aaef4234d193fe927`, en correction après relecture et audit).
2. **PERF-1b** — endpoint `GET /api/v1/home/` : backend (branche `worktree-agent-aefc22bef898ea678`, en correction après relecture) et front de l'accueil (modifications non commitées, hooks `use-home`).
3. **ECA-03** — quotas des plans : Q1 (noyau) en cours ; puis Q2 offres (`marketplace`), Q3 équipe, Q4 crédits de promotion, F1 front (jauges, erreur `DENY_ENTITLEMENT`).

À venir, dans cet ordre :

4. **ECA-08** — promotions : cibles événement, campagne, emploi ; ciblage par commune ; durées 24 h et 3 jours ; crédits de plan consommés (après ECA-03 Q4, car les deux touchent `payments`).
5. **ECA-10** — appels d'offres : lots, documents de l'émetteur, questions et réponses publiques, additifs, alerte par catégorie (après ECA-02, même module ; passage par `architecte-technique`).
6. **ECA-13** — statistiques : comptage des affichages organiques dans les listes.
7. **ECA-16** — alerte de baisse de prix d'une offre en favori.
8. **C0-429** — message 429 sans durée pour `org_create_burst` (`common/exception_handler.py`).
9. **TROC-01** — proposition de troc (analyse et architecture, document seulement).
10. Qualité : tests dépendant de l'horloge (`catalog.ForbiddenItemAuditTests`) ; pagination de la liste de la marketplace côté API ; découpage des fichiers de langue.

## 3. Tâches de dev-B

Dans cet ordre de priorité :

1. **ECA-04b et ECA-04c** — réacceptation d'une nouvelle version des CGU et de la confidentialité ; suppression admin d'un compte non bloquée par `ContactConsentAdmin` (suite de l'ECA-04 déjà livré, module `identity`).
2. **ECA-17** — plafond de 5 billets par type passé en réglage (`events`), à faire avant ECA-05 et ECA-06.
3. **ECA-05** — billets : envoi par e-mail, PDF téléchargeable, politique de remboursement affichée à l'achat.
4. **ECA-06** — événements : catégories, lien en ligne, événement privé, vue semaine, mode réseau faible du contrôle d'entrée, membres désignés au contrôle (capacité `event.*` propre), corbeille. Tâche large : à découper en plusieurs livraisons.
5. **ECA-07** — page d'organisation : onglet Abonnements, onglet Campagnes réservé aux ONG.
6. **ECA-09** — emplois : questions de présélection, capacité « recruteur » propre.
7. **ECA-11** — campagnes : mises à jour publiées par l'ONG, plusieurs photos ou vidéo.
8. **ECA-12** — messagerie : conversations liées à un événement, un abonnement, un emploi, un appel d'offres ; blocage d'un correspondant ; pièces photo.
9. **ECA-14** — partage : LinkedIn ; option « Publier aussi sur mes réseaux ».
10. **ECA-15** — liste « À traiter » (paiement en attente, renouvellement, candidature reçue, soumission reçue).
11. **ECA-01** — campagnes ONG : revue de modération et « ONG vérifiée » (stories S1 à S7 dans `docs/suivi/stories/ECA-01.md`). **Bloqué** tant que le client n'a pas répondu aux questions Q-ECA-01-1 à 9 ; ne pas démarrer avant.

## 4. Zones partagées et règles anti-conflit

- **Migrations** : seul le propriétaire d'une application y ajoute des migrations. Avant d'en créer une, faire `git pull --rebase` et vérifier le dernier numéro.
- **`settings.py`, `urls.py`, `.env.example`, `.env.production.example`, `README.md`** : ajouter des lignes à la fin de la section concernée, jamais de réorganisation ; commit séparé et petit, poussé tout de suite.
- **`common/tests.py`** (liste `ALL_DOMAINS`, `EXPECTED_PUBLIC`) : une ligne par nouvelle application ou route publique, commit séparé.
- **`api/types.ts`** : nouveaux types en fin de fichier, dans un bloc commenté par module.
- **Langue** : chaque dev crée ses textes dans un fichier `i18n/locales/fr-<module>.ts` (modèle : `fr-events.ts`) ; ne pas éditer le gros `fr.ts` hors ajout minimal.
- **`BACKLOG.md`** : chacun ne modifie que les lignes de ses tâches. **`JOURNAL.md`** : chacun ajoute ses entrées en fin de fichier, préfixées `[dev-A]` ou `[dev-B]`.
- **Fichiers locaux à ne jamais commiter** : `.vscode/settings.json`, `frontend/vitest.config.ts`, `frontend/src/test/setup.ts`, `remarques.md`, `.env`, bases SQLite, `backend/media/`.

## 5. Git et vérification

- Une seule branche durable, `main`. Branche temporaire par tâche (`dev-a/<ID>-…` ou `dev-b/<ID>-…`), fusionnée dans `main` après vérification, puis supprimée.
- Avant de commencer une tâche et avant de pousser : `git fetch` puis `git pull --rebase origin main`.
- On ne pousse que du travail relu, testé et vérifié (relecture, audit si sujet sensible, recette). Contrôle d'octets nuls avant chaque push.
- Commits `type(module): description` en français, terminés par la ligne `Co-Authored-By` demandée.
- Tests : chaque développeur lance les tests **de ses applications** et ceux des applications touchées, en série (`DJANGO_ENV=test`, interpréteur du dépôt). La suite complète (environ 40 à 120 minutes selon la charge) est lancée par dev-A au moment des intégrations et avant les jalons ; dev-B la lance avant un push qui touche `settings.py` ou une migration.
- Si une tâche demande de modifier un module de l'autre développeur : ne pas le faire, écrire une demande dans `docs/suivi/message.md`.

## 6. Dépendances croisées connues

- **ECA-03 Q3** (quota d'équipe) modifie `identity/organizations.py` (`_activate_membership`) : zone de dev-B prêtée à dev-A. dev-B ne touche pas à cette fonction avant la fusion de Q3 ; l'ECA-04b ne la concerne pas.
- **ECA-08** (promotions de cibles événement, campagne, emploi) lira ces objets par les `services.py` de `events`, `campaigns`, `jobs` : dev-B doit les exposer (fonction de lecture publique) sur demande de dev-A.
- **ECA-15** (liste « À traiter ») lit des données de `payments` et `tenders` : dev-B passe par leurs `services.py`, et demande à dev-A les fonctions manquantes.
- **ECA-05** (billets) : si l'envoi d'e-mail nécessite une fonction dans `notifications`, c'est dans le périmètre de dev-B.

## 7. Demandes entre développeurs

Toute communication entre dev-A et dev-B (demandes, réponses, alertes, informations) passe par `docs/suivi/message.md`, selon les règles écrites en tête de ce fichier.

## 8. Décisions client en attente (ne pas contourner)

ECA-01 (Q-ECA-01-1 à 9), valeurs des quotas des plans (Q-CLI9 et Q-CLI10), CGU et confidentialité (validation juridique), vérification publique d'un billet par le porteur ou un tiers (Q-AUT-1 à 8), précision de la géolocalisation, durées de conservation, fournisseur SMS et agrégateur de paiement. Passage à MySQL (F-01) et déploiement (F-02) : fin de projet, sur accord de l'utilisateur uniquement.

## 9. Démarrage de dev-B (à donner à la session)

> Tu es dev-B de Connecte+. Fais `git fetch` et `git pull --rebase origin main`. Lis `CLAUDE.md`, puis `docs/suivi/REPARTITION.md`, `docs/suivi/message.md` (messages de dev-A, à relire avant chaque tâche et chaque push), `docs/suivi/BACKLOG.md` et `docs/suivi/JOURNAL.md`. Tes tâches et tes modules sont décrits au §3 et §1 de REPARTITION.md. Délègue aux agents comme prévu par CLAUDE.md. Commence par ECA-04b et ECA-04c. Ne touche pas aux modules de dev-A. Réponds au message A-001 de `message.md` par un message B-001 quand tu as démarré.
