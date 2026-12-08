# L1-02 — Vérification KYB d'organisation et badges précis : contrat d'API

Base : `/api/v1/accounts/` (module identity). Toutes les erreurs ont le format DRF habituel (`detail` ou erreurs par champ), messages en français.
Règles : la vérification ne s'achète jamais (aucun plan ni prix n'entre dans le calcul) ; un badge énonce ce qui a été vérifié ; aucun score ; aucun numéro ni fichier dans les réponses publiques.

## Déjà existant (L0-09d, ADR 0006) — inchangé sauf mention

| Méthode et chemin | Accès | Rôle |
|---|---|---|
| `GET organizations/<org>/verification/` | membre, `org.view_internal` | État : `verified_claims[]`, `summary`, `requirements[]` (`document_type`, `document_type_label`, `claim_code`, `claim_label`, `status` dont `MANQUANTE`, `rejection_reason` réservé à `org.verification_submit`) |
| `GET organizations/<org>/kyc/documents/` | `org.verification_submit` (propriétaire, administrateur) | Pièces déposées, paginé |
| `POST organizations/<org>/kyc/documents/` | idem | Dépôt `multipart` (`document_type`, `file`) ; 201 ; remplace une pièce en attente ou refusée ; 409 `document_already_validated` ; 400 `document_type_not_required` |
| `DELETE organizations/<org>/kyc/documents/<id>/` | idem | 204 ; 409 si validée |
| `GET kyc/review-queue/` | personnel avec `identity.review_kycdocument` | File des pièces en attente |
| `POST kyc/documents/<id>/decision/` | idem | `{decision: VALIDE|REFUSE, reason}` ; motif obligatoire pour REFUSE (révocation d'une pièce validée = REFUSE avec motif) ; 403 si conflit d'intérêts ; 409 si organisation inactive ou pièce déjà décidée |
| `GET kyc/documents/<id>/download/` | idem | Téléchargement journalisé (`KYC_DOWNLOAD_DENIED` en cas de refus) |

Pièces en stockage privé hors `MEDIA_ROOT`. Chaque dépôt, remplacement, suppression, validation, refus, révocation et consultation admin écrit un `AuditLog` (`KYC_SUBMITTED`, `KYC_REPLACED`, `KYC_DELETED`, `KYC_VALIDE`, `KYC_REFUSE`, `KYC_REVOKED`, `KYC_ADMIN_VIEWED`). Chaque décision publie l'événement `identity.organization_verification_changed`, qui notifie les propriétaires et administrateurs de l'organisation (sans le motif ni le nom du décideur).

Types de pièces (`document_type`) : `RCCM`, `ID_NATIONALE`, `PIECE_GERANT`, `ARRETE_ONG`, `NIF` (nouveau). Les pièces exigées par type d'organisation se configurent dans l'admin (`OrganizationDocumentRequirement`, avec durée de validité) ; `NIF` n'est exigé nulle part par défaut.

## Ajouts L1-02

### Claim (badge précis) — forme étendue
Présent dans `verification.verified_claims` (interne), `verified_claims` de la liste publique `GET organizations/` et de la fiche vendeur :
```json
{ "code": "RCCM_VERIFIED", "label": "Existence juridique vérifiée (RCCM)",
  "scope": "L'existence légale de l'organisation a été contrôlée sur son extrait du registre du commerce (RCCM).",
  "verified_at": "2026-12-01T10:00:00Z", "expires_at": null }
```
Codes et libellés : `RCCM_VERIFIED` « Existence juridique vérifiée (RCCM) » ; `NIF_VERIFIED` « Identifiant fiscal vérifié (NIF) » ; `NATIONAL_ID_VERIFIED` « Identification nationale vérifiée (Id.Nat.) » ; `REPRESENTATIVE_VERIFIED` « Représentant légal vérifié » ; `NGO_DECREE_VERIFIED` « Arrêté d'enregistrement de l'ONG vérifié ». `expires_at` est nul sans expiration ; un badge expiré disparaît des claims, de la synthèse et des filtres `claim` / `fully_verified`.
Le front se repose sur `code` (i18n) et utilise `label` et `scope` en repli.
Note : `verification_summary` (`{complete, label: "Organisation vérifiée"}`) existe toujours (toutes les pièces exigées validées) ; il se lit avec la liste des claims. Le front ne doit pas le présenter comme badge global ; point ouvert pour le client.

### `GET organizations/<org>/badges/` — public (sans authentification)
200 :
```json
{ "organization_id": "<uuid>", "badges": [ <Claim>, ... ] }
```
Liste éventuellement vide. 404 `Organisation introuvable.` si l'organisation est inconnue ou non publique (mêmes règles que l'annuaire : active, visible, propriétaire actif). Jamais de numéro (NIF, RCCM), de pièce, de nom de décideur ni de score.

### `GET organizations/<org>/verification/history/` — historique des décisions
Accès : `org.verification_submit` (propriétaire, administrateur) ; 401 anonyme ; 403 pour les autres rôles et non-membres. Paginé (`count`, `next`, `previous`, `results`), du plus récent au plus ancien, `Cache-Control: private, no-store`.
```json
{ "id": "<uuid>", "document_type": "RCCM", "document_type_label": "RCCM",
  "decision": "VALIDE" , "reason": "", "decided_at": "...", "expires_at": null }
```
`decision` : `VALIDE`, `REFUSE`, `REVOQUE`. `reason` : motif visible du demandeur (sans donnée personnelle). L'historique survit au remplacement de la pièce.

### Pièce (`GET/POST organizations/<org>/kyc/documents/`)
Nouveau champ `expires_at` (date de fin de validité du badge, nul si non validée ou sans expiration).

### Back-office (admin Django)
- `OrganizationDocumentRequirement` : types de pièces exigés, position, `validity_months` (durée de validité du badge en mois, vide = sans expiration). Modifications journalisées (`DOC_REQUIREMENT_CHANGED`).
- `KycDocument` : lecture seule ; `KycDecision` : historique en lecture seule ; réservés à `identity.review_kycdocument` (groupes Modérateur et Administrateur via `setup_roles`).
