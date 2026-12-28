# ADR 0014 — Migration de Django 4.2 vers Django 5.2 LTS

- **Statut :** accepté. Migration approuvée par l'utilisateur le 26/12/2026, après la fusion d'ECA-03, avec : DRF, Daphne, Pillow et cryptography dans le même lot ; réécriture de syntaxe des 4 migrations `identity` partagées ; recréation des deux environnements Python partagés en accord avec dev-B ; branche poussée et demande de fusion ouverte sur GitHub pour la CI
- **Date :** 25/12/2026
- **Décideurs :** utilisateur (Anicet ou Jonathan), architecte technique
- **Story :** SEC-DJ52 — CDC v1.2 §4.2 ; CLAUDE.md §5 ; ADR 0001
- **Plan d'implémentation :** `docs/suivi/plans/SEC-DJ52.md`

## Contexte

- `main` déclare `Django==4.2` (version d'avril 2023). Une branche prête passe à 4.2.30 sans changement de code
  (SEC-DJ42) ; elle sera fusionnée avant la migration.
- Le support de Django 4.2 est terminé depuis avril 2026. 4.2.30 (07/04/2026) est la dernière version 4.2.
- D'après les métadonnées PyPI consultées le 25/12/2026, 14 CVE publiées depuis sont rattachées à 4.2.30 et
  corrigées seulement à partir de 5.2.15. Django n'évalue plus la série 4.2. La plupart visent des fonctions que le
  projet n'utilise pas (GeoDjango, `cache_page`). Deux sont plausibles pour ce code : CVE-2026-84429 (déni de service
  à l'analyse des en-têtes `Accept` et `Content-Type`, sans authentification) et CVE-2026-87975 (formsets de modèles ;
  l'admin a des formulaires en ligne dans `marketplace`, `payments` et `support`).
- Django REST framework 3.16.1 a 5 CVE. 3.17.2 (compatible 4.2) n'en corrige que 2. Les corrections restantes, dont
  un déni de service par en-tête `Accept` et un contournement de `DATA_UPLOAD_MAX_MEMORY_SIZE`, sont dans 3.18.2,
  qui exige **Django 5.2 au minimum**. Rester en 4.2 bloque donc aussi DRF.
- Rien n'est déployé : aucune exposition réelle aujourd'hui. La migration doit précéder toute mise en production.
- Contraintes : SQLite jusqu'à la fin, MySQL avant la production (ADR 0001) ; monolithe Django + DRF +
  Channels/Daphne ; deux développeurs se partagent les modules (`docs/suivi/REPARTITION.md`).

## Options étudiées

| Option | Avantages | Inconvénients |
|---|---|---|
| A. Rester en 4.2.30 | Aucun travail | Plus de correctifs ; DRF bloqué avant 3.18 ; dette croissante ; non acceptable en production |
| B. **5.2 LTS** (5.2.20) | Support de sécurité jusqu'en avril 2028 ; DRF 3.18, simplejwt, channels, cors-headers et drf-spectacular la déclarent ; Python 3.12 déjà en place ; essai à blanc sans erreur | Support « étendu » seulement (correctifs de sécurité et de perte de données) depuis le 03/12/2025 ; une autre migration à prévoir avant avril 2028 |
| C. 6.0 ou 6.1 | Versions les plus récentes | Pas de LTS : fin de support en avril 2027 (6.0) et décembre 2027 (6.1) ; Python 3.12 minimum ; simplejwt 5.5.1 ne déclare pas Django 6 ; retrait de `CheckConstraint(check=…)` à traiter d'abord |
| D. Attendre 6.2 LTS (avril 2027, support jusqu'en avril 2030) | Une seule migration, support plus long | Quatre mois ou plus sans correctifs ; bibliothèques tierces pas forcément prêtes à la sortie |

Source des dates : page « Download » de djangoproject.com, consultée le 25/12/2026.

## Décision (proposée)

**Option B : migrer vers Django 5.2 LTS** (dernier correctif 5.2.x au moment de l'exécution, 5.2.20 à ce jour), avec
dans le même lot DRF 3.18.3 et les mises à jour de sécurité indépendantes de Django (Daphne 4.2.3, Pillow 13.0.0,
cryptography 50.0.2). Une seule suite complète couvre ainsi tout le lot.

Précisions :

- Aucune migration de schéma ni de données n'est créée par la montée de version.
- `CheckConstraint(check=…)` devient `condition=…` dans les modèles et, **sous réserve d'accord** (CLAUDE.md §9), dans
  les 4 migrations déjà partagées qui l'emploient : réécriture de syntaxe, sans effet sur le schéma. Sans cela, ces
  migrations empêcheraient le passage à Django 6.
- Le nouveau format d'erreur des listes de DRF 3.18 est adopté (pas de réglage de compatibilité, supprimé en 3.20).
- Python 3.12 reste la référence ; le minimum effectif des nouvelles versions est 3.11.
- Une migration vers 6.2 LTS sera étudiée après sa sortie, et terminée avant avril 2028.

## Conséquences

- **Code :** 7 contraintes dans `apps/identity/models.py`, 7 dans 4 migrations `identity`, et des tests sur le format
  d'erreur de `PATCH notification-preferences/`. Les échecs de la suite complète, non encore connus, s'ajoutent.
- **Comportements :** hachage PBKDF2 à 1 000 000 d'itérations (600 000 en 4.2), mots de passe re-hachés à la connexion
  suivante ; bornes 64 bits validées sur les entiers sous SQLite ; textes français de Django et DRF revus ; corps JSON
  au-delà de `DATA_UPLOAD_MAX_MEMORY_SIZE` (1 Mo) refusé par DRF ; messages WebSocket limités à 1 Mio par Daphne.
- **Prérequis :** Python 3.11 au minimum, SQLite 3.31 au minimum ; en fin de projet MySQL 8.0.11 au minimum ou
  MariaDB 10.5 au minimum, `mysqlclient` 1.4.3 au minimum.
- **Environnements :** les deux environnements virtuels partagés du poste doivent être recréés en une fois, avec
  l'accord des deux développeurs.
- **Retour arrière :** avant fusion, abandon de la branche. Après fusion, annulation des commits de version **et** du
  passage à `condition=` (inconnu de Django 4.2), puis restauration des environnements précédents. Pas d'action sur la
  base : la liste des 128 migrations appliquées est identique avec les deux piles, et un mot de passe re-haché en 5.2
  reste vérifiable en 4.2 (le nombre d'itérations est stocké dans l'empreinte).
- **Risques acceptés :** 5.2 ne reçoit plus que des correctifs de sécurité et de perte de données ; Pillow 13 est une
  version majeure récente (16/10/2026), couverte par les tests d'images existants.
