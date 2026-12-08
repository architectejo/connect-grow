# L2-10 — Publication automatique sur la page Facebook (contrat d'API, démo)

Fournisseur `fake` par défaut (`SOCIAL_PROVIDER=fake` : journalise et garde en mémoire, aucun appel à Meta). Le
fournisseur `meta` (API Graph, `POST /{page-id}/feed`) est écrit mais NON TESTÉ et jamais activé en démo.

## Règles
- Capacité requise : `org.edit_profile` (propriétaire et administrateurs de l'organisation ; aucune capacité dédiée n'existe). Autorisation d'après l'organisation du chemin (en-tête `X-Context` ignoré). Sinon 403 `DENY_PERMISSION`.
- Le jeton d'accès est écrit seulement (`access_token`), stocké chiffré (Fernet, clé dérivée de `SECRET_KEY`), effacé à la déconnexion, jamais renvoyé.
- Connexion et déconnexion : `AuditLog` `SOCIAL_CONNECTED`, `SOCIAL_DISCONNECTED` (et `SOCIAL_OPTIONS_CHANGED`).
- Réponses `Cache-Control: private, no-store`. Listes paginées (`count`, `next`, `previous`, `results`).

## Endpoints (`/api/v1/social/organizations/{org_id}/`)
| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `connection/` | État et options |
| PUT | `connection/` | Connecter (ou reconnecter) une page |
| PATCH | `connection/` | Changer les options |
| DELETE | `connection/` | Déconnecter (204 ; 404 si aucune page active) |
| GET | `posts/?status=PENDING\|SENT\|FAILED` | Publications (plus récentes d'abord) |
| POST | `posts/{post_id}/retry/` | Relancer un échec (409 `post_not_retryable` si non FAILED ; 409 `page_disconnected`) |

### PUT `connection/` — corps
`{"page_id": "1234567890", "page_name": "Atelier X", "access_token": "EAAB…", "publish_events": true, "publish_campaigns": true, "publish_jobs": true}`
(`page_id` : lettres, chiffres, `_.-`, 64 max ; `access_token` : 10 à 1000 caractères ; options facultatives, vrai par défaut). 400 si invalide.

### Réponse de `connection/` (GET, PUT, PATCH)
```json
{"connected": true, "status": "ACTIVE|DISCONNECTED|NONE",
 "page": {"id": "1234567890", "name": "Atelier X"},
 "options": {"publish_events": true, "publish_campaigns": true, "publish_jobs": true},
 "connected_at": "ISO", "disconnected_at": null}
```
Sans connexion : `{"connected": false, "status": "NONE", "page": null, "options": {…false}}`.

### Publication
```json
{"id": "uuid", "content_type": "EVENT|CAMPAIGN|JOB", "content_id": "uuid", "sponsored": false,
 "status": "PENDING|SENT|FAILED", "attempts": 0, "error": "", "external_id": "", "message": "",
 "sent_at": null, "next_attempt_at": null, "created_at": "ISO"}
```
`message` est renseigné à l'envoi.

## Événements de domaine (outbox)
- `events.event_published` (nouveau, émis par `events.publish`) : `event_id`, `organizer_context_type`, `organizer_context_id`. Seul le contexte `ORGANIZATION` est relayé.
- `campaigns.campaign_published` (nouveau, émis par `campaigns.publish`) : `campaign_id`, `organization_id`.
- `jobs.offer_published` (existant) : `offer_id`, `organization_id`.
Abonnés `social.queue_event_post`, `social.queue_campaign_post`, `social.queue_job_post` : créent un `SocialPost` PENDING si l'organisation a une page ACTIVE dont l'option est cochée (idempotent par contenu). Une clé optionnelle `sponsored: true` dans la charge utile ajoute le préfixe « Sponsorisé - » (aucun émetteur actuel).

## Envoi
Commande `python manage.py publish_social_posts` (cron, toutes les 5 min). Reprise des échecs après `retry_delay_minutes`, jusqu'à `max_attempts` (réglages `SocialSettings` administrables : 5 essais, 15 min, lots de 50). Contenu retiré ou page déconnectée : échec définitif. Texte : titre, date (événement) ou type de contrat (emploi), lien public `SOCIAL_PUBLIC_BASE_URL/{events|campaigns|jobs}/{id}` ; jamais de prix, téléphone, adresse ni donnée personnelle.
