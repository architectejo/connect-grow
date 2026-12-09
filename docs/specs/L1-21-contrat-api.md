# L1-21 — Aide et Support minimal : contrat d'API (`/api/v1/support/`)

Corps JSON ; listes paginées (`count`, `next`, `previous`, `results`). Erreurs : `{detail, code}` ou erreurs par champ (400).
Demandes en `Cache-Control: private, no-store`. Statuts : `OPEN` (Ouverte), `IN_PROGRESS` (En cours), `RESOLVED` (Résolue), `CLOSED` (Fermée).
Catégories de demande : `ACCOUNT`, `ORGANIZATION`, `VERIFICATION`, `PAYMENT`, `TECHNICAL`, `OTHER`.

## Public (lecture)
- `GET config/` -> `{ticket_categories:[{code,label}], safety_notice, message_max_length}`. `safety_notice` (réglable en back-office) doit être affiché sur le formulaire : jamais de mot de passe, de code SMS ni de pièce d'identité.
- `GET help/categories/` -> `[{slug,name,article_count}]` (catégories actives, articles publiés comptés).
- `GET help/articles/?category=<slug>&q=<texte>&faq=1` -> page de `{slug,title,summary,is_faq,category:{slug,name}}`.
- `GET help/articles/<slug>/` -> idem + `body`, `updated_at`. 404 si non publié.

Contenu édité dans l'admin Django (`HelpCategory`, `HelpArticle`, réglages `SupportSettings`).

## Demandeur
- `POST tickets/` (connecté ou visiteur) : `{subject(150), category, body, context?(255), error_reference?(64), email?}`. `email` obligatoire pour un visiteur. 201 -> `{id, reference:"SUP-XXXXXXXX", subject, category, status, last_activity_at, created_at, context, error_reference, messages:[…]}` ; pour un visiteur, `access_token` (affiché une seule fois, à conserver).
  Erreurs : 400 validation ; 429 `support_too_many_open` (plafonds réglables : 5 par compte, 3 par e-mail) ; 429 throttling IP (10/heure).
- `GET tickets/mine/` (connecté) : mes demandes, sans messages ni e-mail.
- `GET tickets/<id>/` : détail + `messages:[{id,from_staff,body,created_at}]`. 404 pour la demande d'autrui.
- `POST tickets/<id>/messages/` `{body}` : 201. Une demande `RESOLVED` repasse `OPEN`. 409 `support_ticket_closed`, 409 `support_too_many_messages`.
- `POST tickets/<id>/close/` : ferme sa demande.
- Visiteur : `GET tickets/guest/<id>/` et `POST tickets/guest/<id>/messages/` avec l'en-tête `X-Support-Token: <access_token>` ; 404 si le jeton est faux.

## Personnel (groupe « Support » de `setup_roles`, droits Django ; 403 sinon, 401 si anonyme)
- `GET staff/tickets/?status=&category=&q=` : liste (sans données personnelles).
- `GET staff/tickets/<id>/` : détail ; `requester` = `member`|`guest` ; `guest_email` seulement pour un visiteur.
- `POST staff/tickets/<id>/messages/` `{body}` : réponse (OPEN -> IN_PROGRESS), AuditLog `SUPPORT_REPLIED`.
- `POST staff/tickets/<id>/status/` `{status}` : AuditLog `SUPPORT_STATUS_CHANGED`.
Réponse et changement de statut publient `support.ticket_updated` (outbox) ; l'abonné `support.notify_requester` crée une notification `SYSTEM` (sans texte du message) avec le lien `/aide/demandes/<id>`. Pas de notification pour un visiteur.
