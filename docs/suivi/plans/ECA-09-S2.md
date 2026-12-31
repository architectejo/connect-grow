# Plan — ECA-09-S2 : définir les questions d'une offre

Date : 31/12/2026. Auteur : architecte-technique. Lecture du code seule, aucun test lancé.
Réf. : `docs/suivi/stories/ECA-09.md` (S2, §4 à §9), CDC v1.2 §3.13, `docs/specs/DEMO-E-contrat-api.md` §1.

## 0. Faisabilité

- **S1 est livrée** (ECA-CAP, fusionnée le 29/12/2026) : `jobs/services.py` n'utilise que des capacités `job.*`.
- **S2 peut être développée sans réponse du client.** Seule sa mise en service attend Q-ECA-09-1 (et, pour le parcours complet, Q-ECA-09-2 et 3).
- **L'interrupteur `screening_questions_enabled` reste fermé** jusqu'à la livraison de S3, S4 et S5 et aux trois réponses. S2 seule ne permet pas de répondre.
- Aucun travail S2 trouvé dans le code ni dans les branches.

## 1. Existant vérifié

| Point | Constat |
|---|---|
| Modèles | `JobSettings` (ligne unique), `JobOffer` (avec `lock_seq`), `JobApplication`. Rien sur les questions |
| Migrations | `0001`, `0002` : la suivante est `0003` |
| Écriture | `update_offer` verrouille l'offre (`_lock_offer`), ne revalide que les champs modifiés. `apply` verrouille la même ligne : le gel des questions est donc sérialisé avec la première candidature |
| Présentation | `presenters.serialize_offers` : listes et accueil sans détail ; fiche et gestion avec `application_form` |
| Comptage | `applications_count` exclut les retirées : il ne suffit pas pour le gel |
| Back-office | `JobSettingsAdmin` affiche tous les champs et journalise les changements ; superutilisateur seulement (E4) |
| Front | `JobForm.tsx` (création et modification), `JobDetail.tsx`, `OrganizationJobs.tsx`, `lib/recruitment.ts`, `hooks/use-jobs.ts` |

## 2. Modèle et migration

**Choix** : les questions sont un `JSONField` de l'offre, pas une table. Elles sont lues et écrites en bloc avec l'offre, sans requête de plus sur les listes, et portable MySQL. S3 figera le texte de chaque question sur la candidature : aucune clé étrangère vers une question n'est nécessaire. Aucune recherche n'est faite dans le JSON. Pas d'ADR.

`JobOffer` :

| Champ | Type | Rôle |
|---|---|---|
| `screening_questions` | `JSONField(default=list, blank=True)` | Liste ordonnée de `{id, kind, text, required, options}` |
| `screening_version` | `PositiveIntegerField(default=0)` | +1 à chaque changement de la liste ; utilisé par S3 (`application_form_changed`) |

- `id` : UUID en texte, attribué par le serveur. `kind` : `YES_NO`, `SINGLE_CHOICE`, `SHORT_TEXT`. `options` : liste de textes, vide hors choix unique.
- Aucune autre clé n'est stockée : le service reconstruit chaque objet champ par champ (CA-10).

`JobSettings` (valeurs provisoires ; bornes par validateurs) :

| Champ | Type | Défaut | Bornes |
|---|---|---|---|
| `screening_questions_enabled` | booléen | `False` | |
| `screening_max_questions` | entier | 5 | 1 à 20 |
| `screening_question_max_length` | entier | 200 | 50 à 500 |
| `screening_max_options` | entier | 6 | 2 à 20 |
| `screening_option_max_length` | entier | 80 | 10 à 200 |
| `screening_answer_max_length` | entier | 500 | 50 à 2 000 |
| `screening_forbidden_terms` | texte, un terme par ligne, `blank=True` | liste ci-dessous | vide = aucun contrôle |
| `screening_guidance_text` | texte, `blank=True` | rappel provisoire | |

Liste provisoire, **à faire valider par un juriste** : grossesse, enceinte, état civil, religion, ethnie, tribu, opinion politique, numéro de téléphone, adresse e-mail, adresse du domicile, pièce d'identité, passeport, carte d'électeur.

**Migration `jobs/0003_screening_questions`** : ajouts de colonnes seulement. Les lignes existantes prennent les défauts (offre : zéro question, CA-16). Aucune migration de données. Retour arrière : suppression des colonnes, les questions saisies sont perdues. Aucun index, aucune contrainte.

## 3. Règles de service (`jobs/screening.py`, nouveau, appelé par `services.py`)

1. **Changement ou non.** Comparer la liste normalisée (`kind`, `text`, `required`, `options`, dans l'ordre), sans les `id`. Identique : rien n'est contrôlé ni écrit (CA-8).
2. **Si changement**, sous le verrou de l'offre, dans cet ordre :
   - interrupteur fermé : 409 `screening_disabled` ;
   - `offer.applications.exists()`, retirées comprises : 409 `screening_questions_locked` (CA-7) ;
   - nombre : au plus `max(réglage, nombre actuel)`, pour qu'une baisse de limite ne bloque pas l'existant ;
   - forme : texte non vide, type connu, au moins deux choix pour un choix unique, aucun doublon à la casse près, aucun choix pour les autres types ;
   - longueurs et termes refusés : **seulement sur les questions nouvelles ou modifiées** (CA-6) ;
   - `id` conservé s'il désigne une question existante (et n'est pas répété), sinon nouveau ; `screening_version += 1`.
3. **Normalisation du texte** : espaces et retours à la ligne réduits à un espace. Le HTML n'est pas filtré, React l'affiche en texte brut (CA-13).
4. **Termes refusés** : NFKD sans accents, `casefold`, découpage en mots sur tout ce qui n'est pas alphanumérique ; un terme de plusieurs mots est une suite de mots contigus. Mots entiers : les pluriels et variantes se saisissent dans la liste.
5. **Journal du refus** : `update_offer` valide à l'intérieur d'une transaction, donc un audit écrit là serait annulé. Lever une exception interne, l'attraper **hors** du bloc `atomic`, écrire `JOB_SCREENING_TERM_REFUSED` (contexte organisation, détail : le terme réglé, jamais le texte), puis relever l'erreur 400. L'autorisation est contrôlée avant.
6. `JOB_OFFER_CREATED` et `JOB_OFFER_UPDATED` ajoutent `questions=N` au détail.
7. Aucun événement de domaine nouveau, aucun import d'un autre module. `jobs.offer_published` est inchangé.

## 4. Contrat d'API (à figer)

Préfixe `/api/v1/jobs/`. Erreurs au format habituel. Aucune route publique nouvelle.

### 4.1 Écriture : `POST` et `PATCH organizations/<org_id>/offers/[<offer_id>/]`

```json
{"screening_questions": [
  {"id": "uuid (facultatif)", "kind": "YES_NO", "text": "…", "required": true},
  {"kind": "SINGLE_CHOICE", "text": "…", "required": false, "options": ["…", "…"]},
  {"kind": "SHORT_TEXT", "text": "…", "required": false}
]}
```

- Champ facultatif. Absent : inchangé. `[]` : retire toutes les questions. Sinon la liste remplace l'ancienne.
- `required` vaut `false` par défaut. Toute autre clé est ignorée.
- Permissions : celles de la modification de l'offre, inchangées (`job.publish` à la création, `job.edit` au `PATCH`). Analyste, membre et non-membre : même refus qu'aujourd'hui (CA-12).
- Sérialiseur : liste d'objets, 20 au plus ; le détail est validé par le service.

| Cas | Statut | Corps |
|---|---|---|
| Interrupteur fermé et liste différente | 409 | `code: screening_disabled` |
| Candidature existante et liste différente | 409 | `code: screening_questions_locked` |
| Forme, nombre, longueur ou terme refusé | 400 | `{"screening_questions": ["Question 2 : …"]}` |

Message d'un terme : `Question 2 : le terme « grossesse » n'est pas permis.` En cas d'erreur, rien n'est enregistré, ni l'offre ni ses autres champs.

### 4.2 Lecture

- `GET offers/<id>/` et réponses de gestion (liste comprise) : ajout de `screening_questions: [{id, kind, text, required, options}]`, et dans `application_form` de `screening_version` et `screening_answer_max_length`.
- Sur la fiche publique, `screening_questions` vaut `[]` quand l'interrupteur est fermé. La gestion renvoie ce qui est stocké.
- Réponses de gestion seulement : `questions_locked: bool`, calculé par une annotation `Exists` (aucune requête par offre). `false` à la création.
- `GET offers/` et l'accueil : **inchangés** (CA-11).

### 4.3 Nouveau : `GET organizations/<org_id>/offer-form/`

Le formulaire de création a besoin des réglages avant qu'une offre existe. Capacité : `job.edit` ou `job.publish`. Refus 403 habituel. `Cache-Control: private, no-store`.

```json
{"screening": {"enabled": false, "max_questions": 5, "question_max_length": 200,
               "max_options": 6, "option_max_length": 80, "guidance_text": "…"}}
```

La liste des termes refusés n'est pas exposée.

## 5. Front

- `JobForm.tsx` délègue à un nouveau `components/jobs/ScreeningQuestionsEditor.tsx` : ajout, suppression, monter et descendre par boutons (clavier), rappel et nombre restant, lecture seule expliquée si `questions_locked`, 360 px sans défilement horizontal.
- La section est absente si `enabled` est faux ou si les réglages ne sont pas chargés ; dans ce cas `screening_questions` **n'est pas envoyé**.
- Questions saisies conservées après un échec (CA-15).
- `JobDetail.tsx` : liste des questions avant le bloc de candidature, visible sans connexion (Q-ECA-09-9, défaut).
- `api/types.ts`, `lib/recruitment.ts` (brouillon, corps, deux codes), `hooks/use-jobs.ts` (`useJobOfferForm`), `fr-recruitment.ts`.
- Déploiement : serveur avant front ; l'ancien front n'envoie pas le champ et rien ne change.

## 6. Tranches et agents

| Tranche | Agent | Contenu | Dépend de |
|---|---|---|---|
| S2-D | `designer-ux` | Spécification de l'éditeur et du bloc de la fiche | Contrat §4 |
| S2-B | `dev-backend` | Modèle, `0003`, `screening.py`, services, vues, route, présentation, contrat DEMO-E | |
| S2-F | `dev-frontend` | §5 | Contrat §4, S2-D |
| S2-R | `relecteur-code`, puis `qa-testeur` | CA-1 à CA-16 | S2-B, S2-F |

- S2-B, S2-D et la partie logique de S2-F vont en parallèle.
- Une seule tranche backend `jobs` à la fois (S3, S5 et S6 touchent les mêmes fichiers).
- Pas d'auditeur demandé par la story : aucune donnée de candidat n'est collectée en S2.
- Demande à dev-A : droit du rôle « Administrateur » sur `JobSettings` dans `setup_roles` (E4). Sans blocage.

## 7. Tests à prévoir

**Backend** (`jobs/tests_screening.py`) :
- les trois types, ordre et `id` stable ; offre sans question inchangée ;
- interrupteur : refus, et envoi identique accepté ;
- limites lues au réglage sans redémarrage ; limite abaissée sur une offre existante ;
- chaque forme invalide ; aucune écriture partielle ;
- termes : casse, accents, mot entier, terme de plusieurs mots, terme ajouté après coup, audit présent après un `PATCH` refusé ;
- gel : candidature reçue puis retirée, offre fermée puis rouverte, ajout, suppression et réordre ; formulaire renvoyé à l'identique accepté ;
- ordre entre la première candidature et la modification (modèle de `tests_withdrawal_race.py`) ; le volet `application_form_changed` de CA-9 revient à S3 ;
- clés `score`, `disqualifying`, `expected_answer` jamais stockées ;
- droits par rôle sur les deux écritures et `offer-form/` ;
- nombre de requêtes des listes inchangé (`apps.home.tests_perf`, liste de gestion) ;
- migration sur base vierge, `makemigrations --check`, `seed_demo`.

**Front** : section masquée et champ non envoyé, lecture seule, réordre au clavier, saisie conservée après erreur, texte brut sur la fiche, scan i18n, lint et build.

## 8. Questions et risques

- **Q-ECA-09-1** (client, juriste) : liste définitive des critères et refus ou simple signalement. Bloque la mise en service, pas le code.
- **Chef de projet** : confirmer la route `offer-form/` et le stockage JSON.
- **Limite du filtre** : une question tournée autrement passe ; une offre d'emploi n'est toujours ni signalable ni suspendable (E2), à traiter avant l'ouverture publique.
- **S5** : si la ligne de candidature est conservée après effacement, les questions restent figées. La suppression d'un compte efface la ligne et peut rouvrir la modification ; effet jugé acceptable.
- **S3** : devra relire l'offre sous le verrou et copier le texte des questions sur la candidature.
- **Dette, sans blocage** : `JobApplication.offer` est une clé étrangère interne au module ; les autres références restent des UUID.
