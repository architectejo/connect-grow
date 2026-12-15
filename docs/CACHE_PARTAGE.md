# Cache partagé entre processus

Le réglage `CACHES` définit deux caches (`backend/settings.py`) :

| Nom | Moteur | Usage |
|---|---|---|
| `default` | LocMem (par processus) | limitation de débit DRF, mémoïsations sans enjeu financier |
| `shared` | `DatabaseCache`, table `django_cache` | marqueurs dont la justesse dépend du partage : anti-gonflage des affichages et clics sponsorisés (`visibility.record_sponsored_event`), compteur d'échecs de signature des webhooks de paiement |

Un cache LocMem est propre à chaque processus Daphne : avec plusieurs processus, le plafond « par adresse et par fenêtre »
serait multiplié par leur nombre. Le cache `shared` évite cela sans Redis (ADR 0001, pas de Redis).

## Mise en place

Après chaque `migrate` sur un nouvel environnement (développement, recette, production) :

```bash
python manage.py createcachetable
```

La commande est idempotente. Sans cette table, les routes d'événements sponsorisés et des webhooks répondent 500.
Les entrées expirent seules (TTL = fenêtre réglée en back-office). Passage à MySQL : la même commande crée la table.

## Tests

`backend.settings_test` remplace les deux caches par `DummyCache`. Un test qui a besoin du marqueur surcharge
`CACHES` avec les deux entrées (`default` et `shared`) en LocMem, comme `apps/visibility/tests_stats.py`.
