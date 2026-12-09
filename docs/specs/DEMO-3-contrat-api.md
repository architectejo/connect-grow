# DEMO-3 — Amendement au contrat d'API : filtre par organisation

Listes publiques concernées : `GET /api/v1/events/`, `/campaigns/`, `/tenders/`, `/jobs/offers/`.

- Nouveau paramètre optionnel `?organization=<uuid>` : organisation émettrice (organisatrice pour les événements).
- Valeur non UUID : `400` (`{"organization": ["Identifiant invalide."]}`).
- Les règles de visibilité publique restent appliquées (brouillons, annulés, organisations suspendues exclus).
- `tenders` et `jobs/offers` acceptent aussi l'ancien alias `organization_id` ; `events` garde `organizer_type`/`organizer_id`.
- Aucun champ de réponse modifié.

## C0-429 — réponses 429

- Corps : `{"detail": "Requête ralentie. Réessayez dans quelques instants.", "code": "throttled"}` (plus de durée).
- `Retry-After` des throttles DRF : arrondi à la minute supérieure (multiple de 60 s).

## DEMO-5 — Amendements

- `GET /api/v1/events/calendar/` accepte `?organization=<uuid>` (mêmes règles que `GET /events/`, se cumule avec `city`, `month` et les autres filtres) ; valeur non UUID : `400`.
