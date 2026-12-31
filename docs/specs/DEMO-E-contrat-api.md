# DEMO-E — Contrat d'API : offres d'emploi, candidatures, appels d'offres scellés (L2-07, L2-08)

Backend : apps `jobs` et `tenders`. Réf. CDC v1.2 §3.13, JOB-001, JOB-003, JOB-004.

## 0. Règles communes

- Préfixes : `/api/v1/jobs/` et `/api/v1/tenders/`. Authentification : `Authorization: Bearer <accès>`.
- Erreurs : `{"detail": "...", "code": "..."}` ; erreurs de champ : `{"champ": ["message"]}`.
- Listes paginées (`?page=`, `?page_size=`) : `{count, next, previous, results}`.
- Dates : ISO 8601 avec décalage. Identifiants : UUID.
- Envois de fichiers : `multipart/form-data`. Fichiers acceptés : **PDF seulement**, contenu vérifié, sans JavaScript
  ni pièce embarquée. Aucune URL publique : les champs `*_url` sont des chemins d'API à appeler **avec le jeton**
  (le front télécharge en blob).
- Droits dans une organisation (rôle réel dans l'organisation du chemin ou de l'objet, jamais l'en-tête `X-Context`) :

| Action | Capacité | Rôles |
| --- | --- | --- |
| Voir la liste de gestion des offres | `job.view_internal` | OWNER, ADMIN, EDITOR, ANALYST |
| Créer une offre d'emploi | `job.publish` | OWNER, ADMIN, EDITOR |
| Lire les réglages du formulaire d'offre (`offer-form/`) | `job.edit` ou `job.publish` | OWNER, ADMIN, EDITOR |
| Modifier une offre d'emploi (publier, rouvrir ou fermer un brouillon : `job.edit` **et** `job.publish`) | `job.edit` | OWNER, ADMIN, EDITOR |
| Fermer ou dépublier (statut envoyé seul), supprimer une offre d'emploi | `job.withdraw` | OWNER, ADMIN, EDITOR |
| Lire les candidatures, télécharger les CV | `job.view_applications` | OWNER, ADMIN |
| Changer le statut d'une candidature | `job.manage_applications` | OWNER, ADMIN |
| Voir la liste de gestion des appels d'offres (avec le nombre de soumissions) | `offer.view_internal` | OWNER, ADMIN, EDITOR, ANALYST |
| Créer, modifier, annuler, attribuer un appel d'offres ; lire les soumissions après clôture | `contact.manage_channels` | OWNER, ADMIN |
| Déposer, lire, retirer une soumission au nom d'une organisation | `contact.manage_channels` | OWNER, ADMIN |

Objets communs :

```json
"organization": {"id": "uuid", "name": "…", "logo": "http://…/media/… | null"}
"city": {"id": "uuid", "name": "Kinshasa"}          // ou null
"category": {"id": "uuid", "name": "Services"}      // ou null
```

## 1. Offres d'emploi

`contract_type` : `CDI`, `CDD`, `STAGE`, `FREELANCE`, `TEMPORAIRE`, `BENEVOLAT` (libellé dans `contract_type_label`).
`status` d'une offre : `DRAFT`, `PUBLISHED`, `CLOSED`. `is_open` = publiée et date limite non dépassée.

### 1.1. Public (sans jeton)

**`GET jobs/offers/`** — offres ouvertes des organisations publiques.
Filtres : `search` (intitulé et description), `contract_type`, `city_id`, `organization_id`.

```json
{"id": "uuid", "title": "…", "contract_type": "CDI", "contract_type_label": "CDI",
 "organization": {...}, "city": {...}, "deadline": "…", "status": "PUBLISHED", "is_open": true,
 "published_at": "…"}
```

**`GET jobs/offers/<offer_id>/`** — l'élément ci-dessus, plus :

```json
{"description": "…", "requirements_essential": "…", "requirements_preferred": "…", "salary_text": "…",
 "application_form": {"cv_max_mb": 5, "message_max_length": 4000,
                      "consent_version": "2026-12", "consent_text": "…",
                      "screening_version": 0, "screening_answer_max_length": 500},
 "screening_questions": [{"id": "uuid", "kind": "YES_NO", "text": "…", "required": true, "options": []}]}
```

Questions de présélection (ECA-09-S2) : `kind` vaut `YES_NO`, `SINGLE_CHOICE` ou `SHORT_TEXT` ; `options` est vide
hors choix unique. Sur la fiche publique, `screening_questions` vaut `[]` quand l'interrupteur
`screening_questions_enabled` est fermé ; les réponses de gestion renvoient ce qui est stocké. La liste publique
(`GET jobs/offers/`) ne contient pas les questions. `screening_version` augmente à chaque changement de la liste.

Offre en brouillon, supprimée, d'une organisation non publique ou inconnue : `404 offer_not_found`.
Une offre fermée reste consultable (`is_open: false`).

### 1.2. Candidat (jeton)

**`POST jobs/offers/<offer_id>/apply/`** — multipart : `cv` (PDF, obligatoire), `message` (facultatif),
`consent` (`true` obligatoire). Réponse `201` : candidature (voir ci-dessous).

Refus : `404 offer_not_found` ; `409 offer_closed` ; `409 already_applied` ; `400 cannot_apply_own_organization` ;
`403 account_restricted` ; `429 application_limit_reached` ; champs `cv`, `message`, `consent`.
Après un retrait, on peut postuler de nouveau.

**`GET jobs/offers/<offer_id>/my-application/`** — ma candidature à cette offre ; `404 application_not_found` sinon.

**`GET jobs/applications/mine/`** — mes candidatures (paginé, plus récentes d'abord).

```json
{"id": "uuid",
 "offer": {"id": "uuid", "title": "…", "organization": {...}, "deadline": "…", "is_open": true},
 "status": "RECEIVED", "status_label": "Reçue", "message": "…",
 "created_at": "…", "status_changed_at": "… | null",
 "cv_url": "/api/v1/jobs/applications/<id>/cv/ | null"}
```

`status` : `RECEIVED` (Reçue), `SHORTLISTED` (Présélectionnée), `INTERVIEW` (Entretien), `SELECTED` (Retenue),
`REJECTED` (Non retenue), `WITHDRAWN` (Retirée ; `cv_url: null`, message effacé).

**`POST jobs/applications/<id>/withdraw/`** — retire la candidature et efface le CV. `200` : candidature.
Refus : `404 application_not_found`.

**`GET jobs/applications/<id>/cv/`** — `application/pdf` en pièce jointe. Réservé au candidat et aux membres
autorisés de l'organisation ; tout autre compte : `404 application_not_found`. Le téléchargement par
l'organisation est journalisé.

### 1.3. Organisation (jeton)

**`GET jobs/organizations/<org_id>/offers/`** — toutes les offres (hors supprimées). Élément de détail (1.1), plus
`applications_count`, `created_at`, `updated_at`, `questions_locked` (vrai dès qu'une candidature existe, retirée
comprise ; `false` à la création).

**`GET jobs/organizations/<org_id>/offer-form/`** — réglages du formulaire d'offre, avant qu'une offre existe
(`Cache-Control: private, no-store`). Refus : `403`. La liste des termes refusés n'est pas exposée.

```json
{"screening": {"enabled": false, "max_questions": 5, "question_max_length": 200,
               "max_options": 6, "option_max_length": 80, "guidance_text": "…"}}
```

**`POST jobs/organizations/<org_id>/offers/`** — JSON. Obligatoires : `title` (5 à 150), `contract_type`,
`description`, `deadline` (future). Facultatifs : `city_id`, `requirements_essential`, `requirements_preferred`,
`salary_text` (120), `status` (`PUBLISHED` par défaut, ou `DRAFT`). `201`.
Refus : `409 open_offer_limit_reached`.

`screening_questions` (facultatif, `POST` et `PATCH`) : liste de `{id?, kind, text, required, options?}`, 20 au plus.
Absent : inchangé. `[]` : retire tout. Sinon la liste remplace l'ancienne ; `required` vaut `false` par défaut, toute
autre clé est ignorée. Une liste identique n'est ni contrôlée ni écrite. Si elle diffère : `409 screening_disabled`
(interrupteur fermé) ; `409 screening_questions_locked` (une candidature existe, retirée comprise) ; forme, nombre,
longueur, caractère non permis ou terme refusé : `400` sur `screening_questions` (« Question 2 : … »). En cas
d'erreur, rien n'est enregistré.

**`GET | PATCH | DELETE jobs/organizations/<org_id>/offers/<offer_id>/`** — `PATCH` : mêmes champs, `status` parmi
`DRAFT`, `PUBLISHED`, `CLOSED`. Publier exige une date limite future (champ `deadline`). Repasser en brouillon une
offre qui a des candidatures : `409 offer_has_applications`. `DELETE` : `204` (corbeille ; les candidats gardent
l'historique).

**`GET jobs/organizations/<org_id>/offers/<offer_id>/applications/`** — candidatures non retirées (paginé), filtre
`status`.

```json
{"id": "uuid", "candidate_name": "…", "message": "…", "status": "RECEIVED", "status_label": "Reçue",
 "created_at": "…", "status_changed_at": null, "cv_url": "/api/v1/jobs/applications/<id>/cv/"}
```

Aucun téléphone ni e-mail du candidat n'est renvoyé.

**`PATCH jobs/applications/<id>/`** — `{"status": "SHORTLISTED"}` (`RECEIVED`, `SHORTLISTED`, `INTERVIEW`,
`SELECTED`, `REJECTED`). `200` : élément ci-dessus. Journalisé. Refus : `404 application_not_found` ;
`409 application_withdrawn`.

## 2. Appels d'offres

`status` : `PUBLISHED`, `CLOSED` (date limite passée), `AWARDED`, `CANCELLED`. `is_open` = `PUBLISHED` seulement.
`submission_mode` : `ONLINE` (dépôt sur la plateforme) ou `OFFLINE` (instructions).

**Scellement** : avant `closes_at`, l'organisation émettrice (et l'administration) ne voit que le **nombre** de
soumissions : ni soumissionnaire, ni montant, ni note, ni document. Un appel annulé avant ouverture reste scellé.
L'ouverture est journalisée (à la première lecture après la clôture, ou par la tâche planifiée).

### 2.1. Public (sans jeton)

**`GET tenders/`** — appels ouverts des organisations publiques ; `?include_closed=true` ajoute les clos et
attribués. Filtres : `search` (référence, objet, description), `category_id`, `city_id`, `organization_id`.

```json
{"id": "uuid", "reference": "AO-2026-001", "title": "…", "organization": {...}, "category": {...},
 "city": {...}, "closes_at": "…", "status": "PUBLISHED", "is_open": true, "submission_mode": "ONLINE",
 "published_at": "…"}
```

**`GET tenders/<tender_id>/`** — l'élément, plus :

```json
{"description": "…", "conditions": "…", "offline_instructions": "…", "awarded_to": "Nom | null",
 "submission_form": {"document_max_mb": 10, "note_max_length": 2000, "currencies": ["USD", "CDF"]}}
```

Refus : `404 tender_not_found`. Le nombre de soumissions n'est jamais public.

### 2.2. Soumissionnaire (jeton + `X-Context`)

Le soumissionnaire est le **contexte actif** : `X-Context: ORGANIZATION:<uuid>` ou `PROVIDER:<uuid>`. Contexte
personnel : `400 bidder_context_required`.

**`POST tenders/<tender_id>/submissions/`** — multipart : `amount` (> 0, 2 décimales), `currency` (`USD`, `CDF`),
`document` (PDF, obligatoire), `note` (facultatif). `201` à la première soumission, `200` si elle **remplace** la
précédente (possible jusqu'à la clôture).

Refus : `404 tender_not_found` ; `409 tender_closed` ; `409 tender_cancelled` ; `409 offline_submission_only` ;
`400 own_tender` (le compte est membre de l'organisation émettrice) ; `400 bidder_context_required` ; champs.

Réponse (accusé de réception) :

```json
{"id": "uuid", "receipt_reference": "SOU-3F9A1C2B7D",
 "tender": {"id": "uuid", "reference": "…", "title": "…", "organization": {...}, "closes_at": "…",
            "status": "PUBLISHED"},
 "amount": "4500.00", "currency": "USD", "note": "…", "submitted_at": "…",
 "document_sha256": "…64 caractères…", "document_url": "/api/v1/tenders/submissions/<id>/document/",
 "is_awarded": false}
```

**`GET tenders/<tender_id>/my-submission/`** — la soumission du contexte actif ; `404 submission_not_found`.

**`DELETE tenders/<tender_id>/my-submission/`** — retrait avant la clôture : `204`. Après : `409 tender_closed`.

**`GET tenders/submissions/mine/`** — soumissions du contexte actif (paginé).

**`GET tenders/submissions/<id>/document/`** — PDF. Soumissionnaire : toujours. Organisation émettrice : après la
clôture seulement (`403 submissions_sealed` avant), journalisé. Autres : `404 submission_not_found`.

### 2.3. Organisation émettrice (jeton)

**`GET tenders/organizations/<org_id>/tenders/`** — tous les appels. Élément de détail (2.1), plus
`submissions_count`, `sealed` (booléen), `opened_at`, `created_at`.

**`POST tenders/organizations/<org_id>/tenders/`** — JSON, publication immédiate. Obligatoires : `reference` (50,
unique dans l'organisation, mise en majuscules), `title` (5 à 150), `description`, `closes_at` (au moins le délai
minimal réglé dans l'administration, 60 minutes par défaut). Facultatifs : `category_id`, `city_id`, `conditions`,
`submission_mode`, `offline_instructions` (obligatoire si `OFFLINE`). `201`. Refus : `409 reference_taken`.

**`GET | PATCH tenders/organizations/<org_id>/tenders/<tender_id>/`** — `PATCH` tant que l'appel est ouvert
(`409 tender_closed` sinon). `closes_at` ne peut qu'être **repoussée**. Dès qu'une soumission existe, seule la date
limite peut changer (`409 tender_has_submissions`). Aucune suppression.

**`POST …/<tender_id>/cancel/`** — `200`. Refus : `409 tender_already_awarded`, `409 tender_cancelled`.

**`GET …/<tender_id>/submissions/`** — avant la clôture :

```json
HTTP 403
{"detail": "Les soumissions sont scellées jusqu'à la clôture.", "code": "submissions_sealed",
 "submissions_count": 3, "closes_at": "…"}
```

Après la clôture (paginé, par ordre de dépôt, sans classement) :

```json
{"id": "uuid", "receipt_reference": "…",
 "bidder": {"context_type": "ORGANIZATION", "context_id": "uuid", "name": "…"},
 "amount": "4500.00", "currency": "USD", "note": "…", "submitted_at": "…",
 "document_sha256": "…", "document_url": "…", "is_awarded": false}
```

Appel annulé avant ouverture : `409 tender_cancelled`.

**`POST …/<tender_id>/award/`** — `{"submission_id": "uuid", "publish_winner": true}`. `200` : appel (gestion).
Refus : `409 tender_not_closed`, `409 tender_cancelled`, `409 tender_already_awarded`,
`404 submission_not_found`.
