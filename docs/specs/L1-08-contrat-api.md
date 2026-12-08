# L1-08 — Web Push et résumé quotidien : contrat d'API

Préfixe : `/api/v1/interactions/`. JWT requis sauf mention contraire. Le front ne dépend de rien d'autre.

## Web Push
- `GET push/vapid-key/` (public) -> `{"public_key": "<base64url>", "enabled": true|false}`. `enabled=false` : ne pas proposer l'abonnement.
- `POST push/devices/` : corps = `PushSubscription.toJSON()` du navigateur
  `{"endpoint": "https://...", "keys": {"p256dh": "...", "auth": "..."}}` (les champs à plat `p256dh`/`auth` sont aussi acceptés).
  201 à la création, 200 si l'endpoint existe déjà (idempotent, rattaché au compte courant). 400 si endpoint non HTTPS.
- `GET push/devices/` -> `[{id, endpoint, user_agent, last_used_at, created_at}]` (les clés ne sont jamais renvoyées).
- `DELETE push/devices/` avec `{"endpoint": "..."}` -> 204 ; ou `DELETE push/devices/<uuid>/` -> 204.

### Charge utile reçue par le service worker (événement `push`, `event.data.json()`)
`{"title": "<libellé du type, ex. Nouveau message>", "body": "Ouvrez Connecte+ pour consulter votre notification.", "url": "/messages", "tag": "<id notification>"}`
Contenu volontairement générique (aucun nom, titre ni extrait). Au clic : ouvrir `url`. Le service worker applique `applicationServerKey = public_key`.

## Préférences
- `GET notification-preferences/` -> `{"preferences": [{"notification_type": "MESSAGE", "push_enabled": true, "mail_enabled": true}, ...], "digest_enabled": true}` (`mail_enabled` = canal e-mail ; un élément par type : COMMENT, CONTACT, EXCHANGE, MESSAGE, EXPIRATION, SYSTEM ; défaut = tout activé).
- `PATCH notification-preferences/` : `{"preferences": [{"notification_type": "MESSAGE", "push_enabled": false}], "digest_enabled": false}` (partiel) -> même forme que GET.

## Résumé quotidien par e-mail
Commande `send_daily_digest` (cron 07:00) : un e-mail par utilisateur ayant des notifications non lues des dernières 24 h
(types dont le canal e-mail n'est pas coupé), si `digest_enabled`. Un seul envoi par utilisateur et par jour.
Le courriel contient un lien et les en-têtes `List-Unsubscribe` (one-click) vers :
- `GET digest/unsubscribe/?token=<jeton signé>` (public) -> page HTML de confirmation (200) ou 400 si jeton invalide.
- `POST digest/unsubscribe/?token=...` -> `{"digest_enabled": false}` ou 400.
Réactivation : `PATCH notification-preferences/` avec `digest_enabled: true`.

## Configuration (env)
`VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_CLAIMS_SUBJECT`, `WEBPUSH_PROVIDER` (`fake` | `pywebpush`), `EMAIL_*`, `DEFAULT_FROM_EMAIL`, `API_PUBLIC_URL`.
