# Plan — Capacités `job.*` et `campaign.*` (ECA-09-S1, ECA-11-S1)

Date : 25/12/2026. Auteur : architecte-technique. Aucun test lancé : lecture du code et des documents.
Réf. : `docs/suivi/stories/ECA-09.md` (S1, C6, E5), `docs/suivi/stories/ECA-11.md` (S1, C6), ADR 0006 §22 et §23, ADR 0011 §4.2, §18 et §19, règles 2, 10 et 12. Modèle suivi : ECA-06-S3 (`docs/suivi/plans/ECA-06-S1-S3-S4-S7.md` §1). Ce plan remplace les tableaux de capacités des deux stories là où ils diffèrent (§8).

## 0. Résumé

| Étape | Contenu | Droits des personnes | Accord nécessaire |
|---|---|---|---|
| **É1** | Onze capacités propres, `jobs` et `campaigns` ensemble | **Identiques**, mesures comprises | Aucun |
| **É2-J** | Fermer, dépublier ou supprimer une offre d'emploi permis sous `PUBLICATION_BLOCK` | Élargis pour une organisation sous mesure | Chef de projet |
| **É2-C** | Campagnes soumises à `PUBLICATION_BLOCK`, et plus à `PROFILE_EDIT_BLOCK` | Changés dans les deux sens pour une ONG sous mesure | Chef de projet |

- É1 livre seule. É2-J et É2-C s'acceptent et se livrent séparément.
- Aucune migration, aucune route, aucun champ JSON nouveau, dans les trois.
- L'essentiel d'É2 se réduit à déplacer des lignes dans deux tables de `capabilities.py`, parce qu'É1 donne déjà un nom à chaque geste.

## 1. É1 — Les onze capacités

Classement hérité de la capacité remplacée. `PB` = `PUBLICATION_BLOCK`, `PEB` = `PROFILE_EDIT_BLOCK`, « libre » = `UNRESTRICTABLE_CAPABILITIES`.

| Capacité | Rôles | Remplace | Mesure en É1 | Mesure après É2 | `CLOSING` | Constante |
|---|---|---|---|---|---|---|
| `job.view_internal` | `_NOT_MEMBER` | `offer.view_internal` | libre | libre | permise | `CAP_VIEW` |
| `job.publish` | `_NOT_ANALYST` | `offer.publish`, `offer.edit` | PB | PB | refusée | `CAP_CREATE` |
| `job.edit` | `_NOT_ANALYST` | `offer.edit` | PB | PB | refusée | `CAP_EDIT` |
| `job.withdraw` | `_NOT_ANALYST` | `offer.edit` | PB | **libre** | refusée | `CAP_WITHDRAW` |
| `job.view_applications` | `_OWNER_ADMIN` | `contact.manage_channels` | libre | libre | refusée | `CAP_VIEW_APPLICATIONS` |
| `job.manage_applications` | `_OWNER_ADMIN` | `contact.manage_channels` | libre | libre | refusée | `CAP_MANAGE_APPLICATIONS` |
| `campaign.view_internal` | `_NOT_MEMBER` | `offer.view_internal` | libre | libre | permise | `CAP_VIEW` |
| `campaign.publish` | `_OWNER_ADMIN` | `org.edit_profile` | PEB | **PB** | refusée | `CAP_CREATE` |
| `campaign.edit` | `_OWNER_ADMIN` | `org.edit_profile` | PEB | **PB** | refusée | `CAP_EDIT` |
| `campaign.withdraw` | `_OWNER_ADMIN` | `org.edit_profile` | PEB | **libre** | refusée | `CAP_WITHDRAW` |
| `campaign.view_donors` | `_OWNER_ADMIN` | `org.edit_profile` | PEB | **libre** | refusée | `CAP_VIEW_DONORS` |

- `CAPABILITIES_BY_LIFECYCLE[CLOSING]` reçoit `job.view_internal` et `campaign.view_internal`, rien d'autre. `CAPABILITIES_UNDER_SUSPENSION` et `ARCHIVED` ne changent pas.
- `offer.*`, `org.edit_profile` et `contact.manage_channels` restent en place pour leurs autres usages (annonces, profil, Facebook, promotions, moyens de contact, appels d'offres).
- `job.manage_recruiters` arrive avec ECA-09-S6, pas avant, et suivra le classement d'`event.manage_staff` (`TEAM_CHANGES_BLOCK`).
- Contextes `USER` et `PROVIDER` : les onze capacités y entrent d'office (`PERSONAL_CAPABILITIES`). **Ne pas les exclure** : `create_donation()` contrôle l'état du compte avec `CAP_VIEW` en contexte `USER`. Aucun droit ouvert : `jobs` n'autorise que sur `ORGANIZATION`, `campaigns` exige en plus une ONG.
- La matrice dépend du rôle, pas du type : une boutique a donc `campaign.*` dans ses listes. Le serveur refuse toujours (`403 ngo_required`) ; le front ne l'affiche pas (§5).

## 2. É1 — Points d'appel

### 2.1 `jobs/services.py` (routes sous `/api/v1/jobs/`)
| Route | Fonction | Aujourd'hui | É1 |
|---|---|---|---|
| `GET organizations/<org>/offers/` | `organization_offers` | `CAP_LIST` | `CAP_VIEW` |
| `GET organizations/<org>/offers/<id>/` | `get_organization_offer` | `CAP_LIST` | `CAP_VIEW` |
| `POST organizations/<org>/offers/` | `create_offer` (deux contrôles) | `CAP_CREATE` | `CAP_CREATE` |
| `PATCH organizations/<org>/offers/<id>/` | `update_offer`, `_lock_offer` | `CAP_EDIT` | selon le geste, §2.3 |
| `DELETE organizations/<org>/offers/<id>/` | `delete_offer`, `_lock_offer` | `CAP_EDIT` | `CAP_WITHDRAW` |
| `GET organizations/<org>/offers/<id>/applications/` | `offer_applications` | `CAP_APPLICATIONS` | `CAP_VIEW_APPLICATIONS` |
| `GET applications/<id>/cv/` | `get_cv_for_download`, `_recruiter_application` | `CAP_APPLICATIONS` | `CAP_VIEW_APPLICATIONS` |
| `PATCH applications/<id>/` | `set_application_status`, `_recruiter_application` (deux contrôles) | `CAP_APPLICATIONS` | `CAP_MANAGE_APPLICATIONS` |

- `_recruiter_application` reçoit la capacité en paramètre obligatoire ; `_lock_offer`, celles dont une suffit (§2.3). Le 404 uniforme des candidatures est conservé. Routes du candidat et routes publiques : inchangées.
- `update_offer` finit aujourd'hui par `get_organization_offer`, qui refait une autorisation **après** l'écriture. La remplacer par une relecture sans autorisation : sinon, une personne privée de la seule lecture verrait un 403 alors que sa modification est enregistrée.

### 2.2 `campaigns/services.py` et `views.py` (routes sous `/api/v1/campaigns/`)
| Route | Contrôles | Aujourd'hui | É1 |
|---|---|---|---|
| `GET manage/` (`X-Context`) | vue | `CAP_VIEW` | `CAP_VIEW` |
| `POST manage/` (`X-Context`) | `create_campaign`, deux fois | `CAP_MANAGE` | `CAP_CREATE` |
| `GET manage/<id>/` | vue | `CAP_VIEW` | `CAP_VIEW` |
| `PATCH manage/<id>/` | vue avant validation, puis `update_campaign` sous verrou | `CAP_MANAGE` | selon le geste, §2.3 |
| `POST manage/<id>/publish/` | vue, puis `publish` | `CAP_MANAGE` | `CAP_CREATE` |
| `POST manage/<id>/close/` | vue, puis `close` | `CAP_MANAGE` | `CAP_WITHDRAW` |
| `GET manage/<id>/donations/` | vue | `CAP_MANAGE` | `CAP_VIEW_DONORS` |
| `POST <id>/donations/` (donateur) | `create_donation`, contexte `USER` | `CAP_VIEW` | `CAP_VIEW` |

`CAP_MANAGE` disparaît. Routes `staff/` : droit Django, inchangées.

### 2.3 Quelle capacité pour un `PATCH`
Un `PATCH` peut réduire l'exposition ou l'augmenter. La capacité dépend donc du geste. Règle fermée : tout ce qui n'est pas reconnu comme un retrait demande `*.edit`.

**Emplois.** Décidé sous le verrou, avec le statut **relu** de l'offre :

| Corps validé | Statut actuel → demandé | Capacités exigées |
|---|---|---|
| `status` **seul** | `PUBLISHED` ou `CLOSED` → `CLOSED` ou `DRAFT` | `job.withdraw` |
| toute forme | vers `PUBLISHED` depuis un autre statut, ou `DRAFT` → `CLOSED` | `job.edit` **et** `job.publish` |
| tout le reste | — | `job.edit` |

`DRAFT` → `CLOSED` n'est **pas** un retrait : `get_public_offer()` sert aussi les offres `CLOSED`. Un brouillon « fermé » devient donc lisible par son adresse. Traité comme un retrait, ce geste contournerait `PUBLICATION_BLOCK` en É2-J.

**Campagnes.** Décidé sur le corps validé : `campaign.withdraw` si le corps n'est pas vide, ne contient que `donations_enabled` ou `image`, et si `donations_enabled` vaut `false` et `image` vaut `null` quand ils sont présents. Sinon `campaign.edit`.

**Ordre des refus, à conserver.**

- Contrôle d'entrée du `PATCH` : au moins une capacité parmi `*.edit` et `*.withdraw`, sinon le refus de la première. `campaigns` le fait avant la validation du corps (403 avant 400), `jobs` avant le verrou.
- Contrôle précis sous le verrou, avant toute règle métier (400 ou 409).
- En É1, `*.edit`, `*.withdraw` et `*.publish` ont les mêmes rôles et la même mesure dans chaque module : le résultat est donc le même qu'aujourd'hui.

## 3. Effet de chaque état et de chaque mesure

| État ou mesure | É1 (= aujourd'hui) | Après É2 |
|---|---|---|
| `ACTIVE`, `DORMANT` | toutes, selon le rôle | identique |
| `CLOSING` | `*.view_internal` seulement ; le reste `DENY_OBJECT_STATE` | identique |
| `ARCHIVED` / `ERASED` | `DENY_OBJECT_STATE` / `DENY_RELATION` | identique |
| `FULL_SUSPENSION` | toutes `DENY_SECURITY` | identique |
| `PUBLICATION_BLOCK` | `job.publish`, `job.edit`, `job.withdraw` retirées ; `campaign.*` intactes | `job.publish`, `job.edit`, `campaign.publish`, `campaign.edit` retirées |
| `PROFILE_EDIT_BLOCK` | `campaign.publish`, `edit`, `withdraw`, `view_donors` retirées ; `job.*` intactes | aucun effet |
| Les cinq autres mesures | aucun sur les capacités (`PUBLIC_VISIBILITY_HIDDEN` : publier une campagne répond déjà `409 organization_not_public`) | identique |

- Liste des campagnes en `CLOSING` : `GET manage/` passe par `X-Context`, donc `403 DENY_OBJECT_STATE`. Seule la fiche répond 200. La liste des emplois répond 200, car l'organisation est dans le chemin. Candidatures en `CLOSING` : liste `403 DENY_OBJECT_STATE` ; CV et statut 404.

## 4. É2 — Ce qui change, et pourquoi

### 4.1 É2-J : réduire l'exposition d'un emploi sous `PUBLICATION_BLOCK`
- **Changement** : `job.withdraw` passe de `PUBLICATION_BLOCK` à « libre ». Publier, modifier et rouvrir restent refusés.
- **Conforme à l'ADR 0011.** §4.2 : « réduire l'exposition est toujours permis ». §4.4 : le personnel peut demander `REMOVE_CONTENT` sous cette mesure, action qui doit être réalisable ; pour un emploi, elle ne l'est pas aujourd'hui. L'état actuel est un écart hérité de l'emprunt, pas une décision.
- **Pour l'organisation sous mesure** : elle peut fermer, dépublier ou supprimer. Elle ne peut pas rouvrir avant la levée ; la confirmation à l'écran le dit. Une offre supprimée ne se restaure pas (ECA-09 E1), mais sa ligne reste en base, avec ses candidatures.

### 4.2 É2-C : les campagnes suivent le blocage de publication
| Mesure sur l'ONG | Geste | Aujourd'hui et É1 | Après É2-C |
|---|---|---|---|
| `PUBLICATION_BLOCK` | créer, publier, modifier, prolonger, rouvrir les dons | permis | **refusé** |
| `PUBLICATION_BLOCK` | clôturer, mettre en pause, retirer la photo, lire les dons | permis | permis |
| `PROFILE_EDIT_BLOCK` | tous ces gestes | refusé | **permis** |
| les deux | créer, publier, modifier | refusé (`measure` = `PROFILE_EDIT_BLOCK`) | refusé (`measure` = `PUBLICATION_BLOCK`) |
| les deux | clôturer, mettre en pause, retirer la photo, lire les dons | refusé | **permis** |

- **Conforme à l'ADR 0011** : chaque mesure n'a que l'effet que son nom annonce. Le blocage de gouvernance (D6 a) pose `PUBLICATION_BLOCK` sur une organisation sans Administrateur principal ; aujourd'hui, une telle ONG peut encore lancer une collecte.
- **Conforme aux règles verrouillées** : 2 (aucun plan lu), 7 et 9 (aucun don ni paiement touché), 10 (`campaign.view_donors` garde ses deux rôles, un don anonyme le reste), 12 (codes d'audit existants).
- **Ce que la mesure ne fait pas** : une campagne déjà active reste en ligne et **continue de recevoir des dons**. Pour arrêter la collecte, le personnel suspend la campagne (`staff_suspend`) ou masque l'organisation.
- **Risque** : une ONG sous `PROFILE_EDIT_BLOCK` seul retrouve le droit de lever des fonds. L'ADR 0011 (§14, L1-02e) prévoit cette mesure pendant un conflit d'autorité. Aucune ONG réelle n'est concernée aujourd'hui : rien n'est déployé.
- **Parades** : avant la mise en service, le personnel relit les restrictions en vigueur (back-office, filtre « mesure ») et ajoute `PUBLICATION_BLOCK` aux ONG qui ne doivent pas collecter. Aucune conversion automatique : l'ADR 0011 D6 l'interdit. Ensuite, dans un conflit d'autorité, poser aussi `PUBLICATION_BLOCK`.
- **Option écartée** : faire bloquer les campagnes par les deux mesures. Personne ne regagnerait un droit, mais « Modification du profil bloquée » garderait un effet non annoncé.
- **À ajouter dans É2-C** : un retrait n'appelle plus `_check_content`. Aujourd'hui, un terme interdit **ajouté après coup** empêcherait de mettre les dons en pause (400 sur `title`).
- Pour un `PATCH` au corps invalide sous `PUBLICATION_BLOCK`, la réponse devient 400 au lieu de 403 : la personne garde le droit de retrait.

## 5. Contrat pour le front

**Listes renvoyées** (ordre alphabétique, clés inchangées) :

| Source | `capabilities` | `restricted_capabilities` |
|---|---|---|
| `accounts/contexts/` (`results`) | exerçables : mesures déjà déduites | retirées par une mesure |
| `accounts/organizations/<id>/internal/` | celles du **rôle**, mesures non déduites | idem |
| aperçu d'invitation | celles du rôle proposé | absente |

Exemples pour un éditeur sous `PUBLICATION_BLOCK`, `restricted_capabilities` : É1 `["event.edit", "event.publish", "job.edit", "job.publish", "job.withdraw", "offer.edit", "offer.publish"]` ; É2 : la même liste sans `job.withdraw`. Un propriétaire y a en plus, après É2, `campaign.edit` et `campaign.publish`.

**Écrans, É1 (affichage identique)**

| Fichier | Aujourd'hui | Devient |
|---|---|---|
| `components/organizations/OrganizationPage.tsx` | `offer.view_internal` ouvre deux onglets | Emplois : `job.view_internal` ; Appels d'offres : **reste** `offer.view_internal` |
| `pages/OrganizationJobs.tsx` | `offer.*`, `contact.manage_channels` | page `job.view_internal` ; nouvelle offre `job.publish` ; modifier `job.edit` ; publier et rouvrir `job.edit` et `job.publish` ; fermer `job.withdraw` ; candidatures `job.view_applications` |
| `pages/OrganizationJobApplications.tsx` | `contact.manage_channels` | page et CV `job.view_applications` ; liste des statuts `job.manage_applications` |
| `lib/giving.ts` (`campaignAccess`) | rôles en dur | `{canView, canPublish, canEdit, canWithdraw, canSeeDonors}`, d'après les capacités ; le contrôle « type ONG » reste |
| `pages/CampaignsManage.tsx`, `CampaignEditor.tsx` | `canWrite` | créer et publier `canPublish` ; formulaire `canEdit` ; clôturer `canWithdraw` ; liste des dons `canSeeDonors` |
| `contexts/ActiveContextContext.tsx` | sans les capacités restreintes | ajoute `restrictedCapabilities: string[]` |
| `lib/role-access.ts`, `lib/organization-form.ts`, `i18n/locales/fr.ts` | — | thèmes `jobs` et `campaigns`, onze libellés, résumé « Ce que vous pouvez faire » |

- `campaignAccess` lit `capabilities` **et** `restrictedCapabilities`. Sinon, sous une mesure, les boutons disparaîtraient et l'écran dirait « Votre rôle permet de consulter », ce qui serait faux. Le bouton reste donc visible et le refus donne le texte de la mesure, comme aujourd'hui. Capacités non confirmées : rien n'est masqué.
- Organisation qui n'est pas une ONG : retirer les codes `campaign.*` **avant** le regroupement, dans l'aperçu d'invitation et le résumé. Ils ne sont ni affichés ni comptés dans « et N autres accès ». Le type d'organisation est déjà dans les deux réponses.
- Libellés : voir / créer et publier / modifier / fermer, dépublier et supprimer des offres d'emploi ; lire les candidatures et les CV ; changer le statut des candidatures ; voir / créer et publier / modifier / clôturer, mettre en pause et retirer la photo des campagnes ; voir les dons reçus.

**Écrans, É2**

- É2-J : phrase ajoutée à la confirmation de fermeture si `job.edit` est restreinte. L'ancien front marche déjà : il envoie `{"status": "CLOSED"}` seul.
- É2-C : bouton « Mettre les dons en pause », qui envoie `{"donations_enabled": false}` **seul**. Le formulaire actuel envoie toute la fiche : sous `PUBLICATION_BLOCK`, il sera refusé. Reprise des dons : `campaign.edit`.
- Textes de `PUBLICATION_BLOCK` dans `fr.ts` (effet et refus) : ils ne parlent que d'offres. Les rédiger pour toutes les publications, à la première des deux étapes É2 livrée, avec les tableaux de `docs/specs/L1-17-*.md`.

**Déploiement** : serveur, puis front. Retour arrière : front, puis serveur.

| Situation | Effet |
|---|---|
| É1, nouveau serveur, ancien front (cache PWA compris) | tout fonctionne ; seul l'aperçu d'invitation compte des codes inconnus |
| É1, ancien serveur, nouveau front | **à éviter** : onglets et boutons d'emplois et de campagnes disparaissent, aucun droit ouvert |
| É2-C, nouveau serveur, ancien front | sous `PUBLICATION_BLOCK`, la pause par le formulaire est refusée ; la clôture reste possible. Livrer le front à la suite |
| Retour arrière d'É2 | remettre les lignes de classement ; rien à convertir. Une campagne publiée entre-temps reste publiée |

## 6. Preuve attendue

### 6.1 Le témoin : `jobs/tests_capabilities.py` et `campaigns/tests_capabilities.py`
- Écrits et verts **avant** le renommage, dans un commit séparé, puis inchangés pendant toute É1.
- **Uniquement par HTTP**, sans `CAP_*` ni nom de capacité : les constantes changent de nom et de nombre. Attentes écrites à la main. Points de sauvegarde annulés, sur le modèle d'`events/tests_capabilities.py`.
- Acteurs : cinq rôles, un étranger (pour `campaigns` : membre d'une autre ONG), un anonyme (401 partout).

`O` permis, `P` `DENY_PERMISSION`, `R` `DENY_RESTRICTION`, `E` `DENY_OBJECT_STATE`, `L` `DENY_RELATION`, `404`. CV et statut d'une candidature : 404 pour **tout** refus. Colonnes : propriétaire, administrateur, éditeur, analyste, membre, étranger.

| Actions | `ACTIVE` | `PUBLICATION_BLOCK` | `PROFILE_EDIT_BLOCK` | `CLOSING` |
|---|---|---|---|---|
| Emplois : liste, fiche gérée | O O O O P L | identique | identique | O O O O P L |
| Emplois : créer, modifier, publier, rouvrir, `DRAFT` → `CLOSED` | O O O P P L | R R R P P L | identique | E E E E E L |
| Emplois : fermer, dépublier, supprimer | O O O P P L | R R R P P L ; **É2-J** O O O P P L | identique | E E E E E L |
| Emplois : liste des candidatures | O O P P P L | identique | identique | E E E E E L |
| Emplois : CV, statut | O O puis 404 | identique | identique | 404 partout |
| Campagnes : liste | O O O O P L | identique | identique | E E E E E L |
| Campagnes : fiche gérée | O O O O P 404 | identique | identique | O O O O P 404 |
| Campagnes : créer | O O P P P L | identique ; **É2-C** R R P P P L | R R P P P L ; **É2-C** O O P P P L | E E E E E L |
| Campagnes : modifier, publier | O O P P P 404 | identique ; **É2-C** R R P P P 404 | R R P P P 404 ; **É2-C** O O P P P 404 | E E E E E 404 |
| Campagnes : clôturer, pause seule, photo retirée seule, dons reçus | O O P P P 404 | identique | R R P P P 404 ; **É2-C** O O P P P 404 | E E E E E 404 |

- « Identique » : comme `ACTIVE`. `R` vérifie aussi la valeur de `measure`. Autres états, une action par ligne : `DORMANT`, `ARCHIVED`, `ERASED`, `FULL_SUSPENSION`, les cinq autres mesures, `PUBLICATION_BLOCK` + `PROFILE_EDIT_BLOCK`, `CLOSING` + `PUBLICATION_BLOCK`. Compte sanctionné : `DENY_SECURITY`, don personnel compris ; sinon un don sans organisation répond 201.
- En É2, le témoin change dans **son propre commit** : son diff est la liste exacte des comportements modifiés.

### 6.2 Tests ajoutés avec le renommage : `tests_capability_names.py` dans chaque module
1. **Retirer une seule capacité.** Pour chacune des onze, vider ses rôles (`mock.patch.dict(CAPABILITIES, …)`) et rejouer toutes les actions en propriétaire : seules les siennes passent au refus de rôle, les autres ne bougent pas. Correspondance écrite à la main ; « publier par `PATCH` » dépend de deux capacités.
2. **N'en donner qu'une.** Donner à `MEMBER` la lecture et `job.withdraw` seule : fermer passe ; modifier le titre, publier et `DRAFT` → `CLOSED` sont refusés. Même test avec `campaign.withdraw` : un corps mixte est refusé.
3. Constantes exactes. Aucune capacité `offer.`, `org.` ou `contact.` dans le code du module, hors tests.
4. Capacités de chaque rôle identiques sans plan et avec le plan le plus élevé (règle 2).
5. Cohérence : les rôles de `*.edit` sont dans ceux de `*.withdraw`, ceux de `job.manage_applications` dans ceux de `job.view_applications`, et tous dans ceux de `*.view_internal`.

### 6.3 Tests existants à compléter
- `identity/tests_organizations.py` (`EXPECTED_MATRIX`), `tests_lifecycle_restrictions.py` (`CLOSING_ALLOWED`, listes exactes), `tests_restrictions.py` (`BLOCKED`, deux listes exactes).
- Front : `lib/giving.test.ts`, `role-access.test.ts`, `organization-form.test.ts`, `giving-screens.test.tsx`, `OrganizationInvitation.test.tsx`, tests des pages d'emplois. Un test par action, et un test « les capacités `offer.*` n'ouvrent plus rien ».
- É2-J : une offre `DRAFT` reste en 404 public après une tentative `DRAFT` → `CLOSED` sous `PUBLICATION_BLOCK`.

## 7. Découpage, ordre et conflits

**Une seule livraison pour É1, pas deux** : `capabilities.py`, les trois tests d'`identity`, `role-access.ts` et `fr.ts` sont communs. Deux stories parallèles se heurteraient sur les mêmes listes. Commits : témoins, puis serveur, puis front.

| Tâche | Agent | Dépend de | En parallèle |
|---|---|---|---|
| T1. É1 serveur, avec DEMO-E, DEMO-H et le §0 de `L1-17-contrat-api.md` | `dev-backend` | base ci-dessous | T2 |
| T2. É1 écrans | `dev-frontend` | contrat §5 ; fusion après T1 | T1 |
| T3. Relecture et audit (droits, CV, donateurs) | `relecteur-code`, `auditeur-securite` | T1, T2 | entre eux |
| T4. Vérification des critères | `qa-testeur` | T3 | — |
| T5. É2-J puis É2-C, un commit chacune, serveur puis écrans | `dev-backend`, `dev-frontend` | accord, T4 | — |

- **Base** : il faut ECA-06-S3 (serveur et écrans) **et** PERF-1b. Au 25/12, `main` n'a pas la première et `dev-b/lot-1` n'a pas la seconde (`jobs/presenters.py`, ajouts à `jobs/services.py` et `campaigns/services.py`). Fusionner d'abord.
- **`events`** : la story en cours n'entre en conflit que si elle ajoute une capacité (S7 `event.delete`, S4 `event.manage_staff`). Une seule branche à la fois sur `capabilities.py` ; É1 de préférence avant S7.
- **ECA-11-S0** réécrit aussi `update_campaign` : la faire après É1. Elle réutilise la règle de retrait du §2.3. **ECA-09-S2 à S6** et **ECA-11-S2a et suivantes** partent aussi après É1.

**Demandes à dev-A** (aucune n'est bloquante)

1. `common/demo_giving.py`, l. 114 : remplacer `'org.edit_profile'` par `campaigns_services.CAP_CREATE`. Sans effet aujourd'hui.
2. ECA-08 (promouvoir un emploi ou une campagne) : autoriser avec `job.publish` et `campaign.publish`, pas avec `offer.edit` ni `org.edit_profile`.
3. ECA-10 : les appels d'offres gardent `offer.view_internal` et `contact.manage_channels`. Des capacités `tender.*` passeraient par `capabilities.py`, donc par dev-B.
4. Pour information : `mark_offer_sold` (`marketplace`) reste refusé sous `PUBLICATION_BLOCK`, même question qu'É2-J. Rien n'est imposé.

## 8. Écarts avec les stories, et points signalés

| Story | Écart | Raison |
|---|---|---|
| ECA-09-S1 | `job.withdraw` ajoutée ; publier et rouvrir exigent aussi `job.publish` | sans elles, `job.publish` se contourne par un `PATCH`, et É2-J demanderait un cas particulier |
| ECA-11-S1 CA-2, CA-4 | déplacés dans É2-C | ils changent un comportement |
| ECA-11-S1 CA-3 | déjà vrai sous `PUBLICATION_BLOCK` ; É2-C le conserve | — |
| ECA-11-S1 CA-5 | vrai pour la fiche, pas pour la liste (403) | contrôle strict de `X-Context`, inchangé |

Signalés, non traités :

- Un brouillon d'emploi passé à `CLOSED` devient lisible par son adresse (lu dans le code, non reproduit).
- Une ONG en fermeture ne peut plus clôturer sa campagne, alors qu'une campagne active empêche la fermeture d'aboutir. Issues : échéance, clôture par le personnel, ou annulation de la fermeture.
