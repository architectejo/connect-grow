# SEC-DJ52 — Plan de migration vers Django 5.2 LTS

Décision : `docs/adr/0014-migration-django-5.2-lts.md` (proposée). État au 25/12/2026, code essayé : `main` au commit
`66c2b1d`. **Aucun code n'est modifié tant que la migration n'est pas approuvée.**

## 1. Ce qui a été vérifié, et ce qui ne l'a pas été

### 1.1. Sources

- Métadonnées et avis de sécurité : `https://pypi.org/pypi/<paquet>/<version>/json`.
- Django : notes de version 5.0, 5.1, 5.2, FAQ d'installation et page des bases (dépôt `django/django`, branche
  `stable/5.2.x`) ; calendrier de support sur `djangoproject.com/download/`.
- Notes de version de DRF, Daphne, Pillow 13.0.0 et cryptography (dépôts officiels).

### 1.2. Essai à blanc (environnement virtuel isolé, supprimé ensuite)

Windows, Python 3.12.2, SQLite 3.43.1, copie du code par `git archive` (sans `.env`), versions cibles du §2.

| Vérification | Django 4.2 (actuel) | Django 5.2.20 |
|---|---|---|
| Résolution `pip` et `pip check` | — | sans conflit |
| `check` | aucun problème | aucun problème ; 14 avertissements, tous `CheckConstraint.check` |
| `makemigrations --check` | aucun changement | aucun changement |
| `migrate` sur base vierge | 128 migrations | les mêmes 128 |
| `createcachetable`, import de `backend.asgi` | OK | OK |
| Schéma OpenAPI (`spectacular`) | 0 erreur | 0 erreur ; seules différences : descriptions de DRF en français, bornes `int64` sur `OfferImage.order` |

`pip` 24.0 (celui d'un `python -m venv` neuf sur ce poste) échoue avec `CERTIFICATE_VERIFY_FAILED`. La vérification TLS
n'a pas été désactivée : l'installation a été faite avec le `pip` 26 d'un environnement existant
(`pip --python <nouvel interpréteur> install …`), qui utilise le magasin de certificats de Windows.

### 1.3. Non vérifié

- **Aucun test n'a été lancé** sur la pile cible (consigne : machine chargée).
- Installation sous Linux et dans l'image Docker ; version de SQLite de `python:3.12-slim` et de `ubuntu-latest`.
- `mysqlclient` (non installé) ; fin de vie de MySQL 8.0 (avril 2026, de mémoire).
- Notes des correctifs 5.2.1 à 5.2.20, de Pillow 12.2 et 12.3 : non lues.
- Pages de l'admin à l'écran ; envoi d'e-mail réel ; Daphne lancé en serveur.
- L'applicabilité à 4.2 des CVE publiées après sa fin de support (Django ne l'évalue plus).
- ReportLab n'a été essayé qu'en résolution et sur un PDF minimal (voir §2), pas avec `apps/events/pdf.py`.

## 2. Versions cibles

À revérifier le jour de l'exécution (dernier correctif 5.2.x, nouveaux avis).

| Paquet | Actuel (`requirements.txt`) | Cible | Django 5.2 | Motif |
|---|---|---|---|---|
| Django | 4.2 (4.2.30 prêt) | **5.2.20** | — | LTS ; Python 3.10 à 3.14 |
| djangorestframework | 3.16.1 | **3.18.3** | déclarée (5.2, 6.0, 6.1) ; exige `django>=5.2` | 5 CVE sur 3.16.1 |
| djangorestframework_simplejwt | 5.5.1 | 5.5.1 (dernière) | déclarée (4.2 à 5.2) | inchangé |
| django-cors-headers | 4.9.0 | 4.9.0 (dernière) | déclarée (4.2 à 6.0) | inchangé |
| drf-spectacular | 0.30.0 | 0.30.0 (dernière) | déclarée (jusqu'à 6.0) | inchangé |
| channels | 4.3.2 | 4.3.2 (dernière) | déclarée (4.2, 5.1, 5.2, 6.0) | inchangé |
| daphne | 4.2.1 | **4.2.3** | pas de classificateur Django (indépendant) | 2 CVE (mémoire épuisée par message WebSocket, injection d'en-têtes) |
| Pillow | 12.1.1 | **13.0.0** | indépendant ; Python 3.11 minimum | 61 CVE sur 12.1.1 ; il en reste 1 sans correctif (`ImageMath`, non utilisé) |
| cryptography | 46.0.5 | **50.0.2** | indépendant | 6 CVE ; aucune connue sur 50.0.2 (déjà installée dans `backend\venv`) ; AES-GCM et Fernet inchangés dans le journal des versions |
| python-dotenv | 1.2.2 | 1.2.2 | indépendant | aucun avis ; l'essai a utilisé 1.2.4 |
| reportlab (branche de dev-B, ECA-05a) | 4.5.1 | 4.5.1 | indépendant ; `pillow>=9` | aucun avis ; installé avec Pillow 13, PDF minimal généré |
| charset-normalizer (même branche) | 3.5.3 | 3.5.3 | indépendant | dépendance de ReportLab |
| mysqlclient (`requirements-mysql.txt`) | 2.2.4 | inchangé (F-01) | Django exige 1.4.3 minimum | hors lot |

**Dépendances transitives (non figées).** L'essai a résolu : asgiref 3.14.0, sqlparse 0.6.1, PyJWT 2.15.1,
Twisted 26.10.0, autobahn 26.11.2, pyOpenSSL 26.5.1, msgpack 1.2.4. L'environnement `D:\Projects\cp\.env` a encore
PyJWT 2.11.0 (17 avis, utilisé par l'authentification), sqlparse 0.5.5, Twisted 25.5.0 : `pip install -r` ne les monte
pas tant qu'ils satisfont les contraintes. Recommandation : un fichier `backend/constraints.txt` qui fige les
transitives (aucune dépendance nouvelle), utilisé par le poste, la CI et l'image.

## 3. Changements incompatibles qui concernent ce code

### 3.1. À traiter

| Réf. | Changement | Emplacement | Action |
|---|---|---|---|
| I1 | 5.1 : `CheckConstraint(check=)` déprécié, retiré en 6.0 | `backend/apps/identity/models.py:341, 399, 847, 1183, 1187, 1269, 1271` | `condition=` |
| I2 | idem, migrations déjà partagées | `identity/migrations/0008_contact_exactly_one_owner.py:15, 19` ; `0015_organizationinvitation.py:47` ; `0018_membership_scope_member_role.py:70, 74, 78` ; `0025_organization_lifecycle_restrictions.py:305` | `condition=`, sous réserve d'accord |
| I3 | DRF 3.18 : erreurs `many=True` en dictionnaire indexé (et non plus en liste) | `backend/apps/notifications/views.py:129` (seul usage en écriture) | test du nouveau format (§4) |
| I4 | DRF 3.17.2 : `DATA_UPLOAD_MAX_MEMORY_SIZE` appliqué à `request.data` | `backend/backend/settings.py:420` (1 Mo) | aucun changement de réglage ; surveiller la suite ; les fichiers ne comptent pas |
| I5 | Daphne 4.2.2 : messages et trames WebSocket limités à 1 Mio | `apps/messaging`, `apps/notifications` (consumers) | aucun changement ; vérifier en recette |
| I6 | Itérations PBKDF2 : 600 000 puis 1 000 000 | connexion (`apps/identity`) et admin | aucun changement de code ; prévoir le coût CPU sur le serveur cible. Les tests utilisent MD5 (`settings_test.py`) |
| I7 | Traductions françaises de DRF et de Django revues | tests qui comparent un message exact, non listés | à traiter au fil de la suite complète |
| I8 | 5.0 : entiers validés sur 64 bits sous SQLite (aucune borne en 4.2) | `marketplace` `OfferImage.order` (schéma), réglages numériques de l'admin | aucune régression ; MySQL reste plus étroit, à voir en F-01 |
| I9 | 5.1 et 5.2 : HTML de l'admin modifié (filtres, blocs repliables, `<details>`) | `apps/*/admin.py` et tests d'admin d'`identity` | vérifier la suite et un passage à l'écran |

### 3.2. Vérifiés, sans effet ici

| Changement | Constat |
|---|---|
| `index_together`, `length_is`, `assertQuerysetEqual`, `assertFormsetError`, `make_random_password`, `get_storage_class` (retirés en 5.1) | aucun usage |
| `DEFAULT_FILE_STORAGE`, `STATICFILES_STORAGE`, `STORAGES` | aucun réglage ; `PrivateDocumentStorage` (`common/private_files.py:14`) et `KycPrivateStorage` (`identity/models.py:41`) héritent de `FileSystemStorage` sans API dépréciée (`OS_OPEN_FLAGS`) |
| 5.1 : `FileField` sans nom lève `FieldError` | les `ContentFile` ont un nom (`common/images.py:67`, `identity/kyc_files.py:108`) ; `tenders/files.py:42` passe le nom à `storage.save` |
| `pytz`, `timezone.utc` de Django, `USE_L10N`, `CSRF_COOKIE_MASKED`, anciens hacheurs | aucun usage (`dt_timezone.utc` vient de la bibliothèque standard) |
| `LogoutView` par GET (retiré en 5.0) | `identity/views.py:361` est une `APIView` du projet, appelée en POST |
| Rendu des formulaires en `div` par défaut | `identity/templates/admin/identity/action_form.html:11` appelle `form.as_p` |
| `ModelAdmin.log_deletion`, `log_action` (dépréciés) ; signaux de `LogEntry` non émis par `delete_selected` | aucune surcharge ni abonné ; `moderation/admin.py:57` surcharge `log_change`, inchangé |
| `ModelAdmin.lookup_allowed`, `get_prefetch_queryset`, `ChoicesMeta`, `format_html` sans argument, `forms.URLField`, `Model.save` positionnel, `Signer` positionnel | aucun usage relevé |
| `update_or_create` et champ `create_defaults` | aucun champ de ce nom |
| Requêtes SQL dans `AppConfig.ready()` | aucun avertissement à l'essai |
| `EmailMultiAlternatives.alternatives` (5.2) | `notifications/digest.py:93` n'ajoute pas d'alternative |
| MySQL en `utf8mb4` par défaut (5.2) | déjà explicite (`settings.py:301`) |
| SQL brut | aucun |

### 3.3. Versions minimales

| Composant | Minimum imposé | Projet |
|---|---|---|
| Python | Django 5.2 : 3.10 ; **avec les cibles (Pillow 13, asgiref 3.14, autobahn 26) : 3.11** | 3.12 (poste 3.12.2, CI et Docker 3.12) |
| SQLite | 3.31.0 | poste 3.43.1 |
| MySQL | 8.0.11 (préférer 8.4 LTS en F-01) | fin de projet |
| MariaDB | 10.5 ; sur 10.7+, `UUIDField` devient un type natif | non retenu (ADR 0001) |

## 4. Modèles, migrations, API

- **Modèles :** aucun champ, index ni contrainte nouveau. Seule la syntaxe des 7 contraintes change.
- **Migrations :** aucune à créer. Si I2 est accepté, comparer le SQL avant et après
  (`sqlmigrate identity 0008`, `0015`, `0018`, `0025`) : il doit être identique. Pas de migration de données.
- **Services et événements de domaine :** aucun changement.
- **Frontières de modules :** aucune nouvelle dépendance entre modules.

### Contrat d'API

Aucun endpoint, permission ni corps de succès ne change. Un seul format d'erreur change :

`PATCH /api/v1/interactions/notification-preferences/` — compte authentifié.

```json
// Requête (inchangée)
{"preferences": [{"notification_type": "<type>", "push_enabled": true, "mail_enabled": false}],
 "digest_enabled": true}

// 400 avant (DRF 3.16) : une entrée par élément
[{}, {"notification_type": ["Ce champ est obligatoire."]}]

// 400 après (DRF 3.18) : seuls les éléments en erreur, par position
{"1": {"notification_type": ["Ce champ est obligatoire."]}}
```

Le front n'est pas modifié : `lib/errors.ts` affiche déjà le message de repli dans les deux formats.

## 5. Découpage en tâches

Tailles : S = quelques fichiers ; M = volume non connu avant la suite complète.

| Tâche | Contenu | Agent | Dev | Dépend de | Taille |
|---|---|---|---|---|---|
| DJ-0 | SEC-DJ42 (4.2.30) sur `main` ; liste de référence des échecs de la suite en 4.2.30 ; message à dev-B | chef de projet | A | — | S |
| DJ-1 | Branche `dev-a/SEC-DJ52`, environnement isolé ; `requirements.txt`, `constraints.txt` ; `Dockerfile`, CI (cache), `README.md` (prérequis) ; lien de `wsgi.py` ; contrôles du §1.2 | devops | A | DJ-0 | S |
| DJ-2 | I1 et I2 ; SQL identique ; plus d'avertissement `RemovedInDjango` | dev-backend | B | DJ-1 | S |
| DJ-3 | I3 : test du format d'erreur des préférences (`apps/notifications`) | dev-backend | B | DJ-1 | S |
| DJ-4 | Tests par application puis suite complète ; tri des échecs ; chacun corrige ses modules | dev-backend (un par développeur) | A et B | DJ-1 ; DJ-2 et DJ-3 avant la suite complète | M |
| DJ-5 | Relecture ; audit (avis de sécurité, hachage, limites de taille) ; recette | relecteur-code, auditeur-securite, qa-testeur | A | DJ-4 | S |
| DJ-6 | Fusion, puis bascule des environnements partagés (§7) | devops, chef de projet | A avec accord de B | DJ-5 | S |

**Parallélisme sans conflit.** DJ-1 passe d'abord (seul à toucher les fichiers partagés). Ensuite DJ-2 et DJ-3
(`identity`, `notifications` : modules de dev-B) se font pendant que dev-A lance les tests de ses applications. Aucune
branche en cours ne modifie `identity/models.py` ni ses anciennes migrations (vérifié le 25/12). `requirements.txt` est
touché par la branche ECA-05a de dev-B (ReportLab) : conflit trivial, à résoudre par le second qui fusionne.

**Règle jusqu'à la bascule.** Tout nouveau `CheckConstraint` s'écrit encore `check=` (Django 4.2 ne connaît pas
`condition=`) ; DJ-2 fait une dernière recherche après rebasage. Après la bascule : `condition=` seulement.

**Repli si dev-B n'est pas disponible.** DJ-1 peut être fusionnée sans DJ-2 : `check=` fonctionne en 5.2 avec un
avertissement. DJ-2 suit plus tard.

## 6. Stratégie de test

Suite complète : environ 3 400 tests, 2 h 30 sur ce poste. Objectif : **une seule suite complète locale** sur la pile
cible.

1. **Référence :** résultat de la suite en 4.2.30 (message A-010) et liste de ses échecs.
2. **Contrôles rapides** (environnement isolé) : `python -Wd manage.py check`, `makemigrations --check --dry-run`,
   `migrate` sur base vierge, comparaison du schéma OpenAPI.
3. **Tests ciblés, dans cet ordre :** `identity`, `notifications`, `messaging` (WebSocket), `common`, `payments`
   (webhooks, corps brut), `tenders` (fichiers, chiffrement), `marketplace` (images), `events` (PDF si fusionné).
4. **Suite complète** sur la branche rebasée et figée, avec `PYTHONWARNINGS=default` et sortie dans un journal ;
   rechercher `RemovedInDjango`. Une seule suite à la fois entre dev-A et dev-B.
5. **En complément :** une demande de fusion vers `main` fait tourner la suite sous Linux dans la CI, sans charger le
   poste (suppose de pousser la branche).
6. **Après un nouveau rebasage :** relancer les applications modifiées entre-temps, pas toute la suite.
7. **Hors suite :** `scripts/check_outbox_concurrency.py`, `scripts/recette_contrat_http.py`.
8. **Recette manuelle avec Daphne :** connexion JWT d'un compte créé en 4.2 (re-hachage) ; WebSocket authentifié par
   la première trame ; envoi d'une photo et d'une pièce KYC ; admin (connexion, une action groupée avec formulaire, un
   formulaire en ligne) ; téléchargement PDF et CSV.
9. **Retour arrière à blanc :** revenir en 4.2.30 dans l'environnement isolé et reconnecter le compte re-haché.

Le front n'est pas modifié. `manage.py test --parallel` pourrait réduire la durée : **non essayé** avec ce projet
(Windows, `settings_test`), à n'utiliser pour valider qu'après comparaison avec une exécution en série.

## 7. Environnements partagés

Deux environnements existent sur le poste et ne sont pas alignés sur `requirements.txt` :

| | `D:\Projects\cp\.env` | `D:\Projects\cp\backend\venv` |
|---|---|---|
| Django | 4.2 | 4.2 |
| cryptography | 46.0.5 | 50.0.2 |
| Transitives | anciennes (PyJWT 2.11.0, etc.) | récentes |
| Paquets non déclarés | `channels_redis`, `redis`, `reportlab` | — |

Les deux développeurs et leurs arbres de travail s'en servent : une mise à jour pendant des tests les casse.

1. Pendant DJ-1 à DJ-5 : environnement isolé, hors dépôt. Rien ne change dans les environnements partagés.
2. Avant la bascule : message dans `docs/suivi/message.md`, attendre la réponse de dev-B ; vérifier qu'aucun
   `manage.py test`, `runserver` ou Daphne ne tourne.
3. Enregistrer `pip freeze` de chacun **hors du dépôt**, puis **déplacer les anciens dossiers hors du dépôt** (un
   renommage sur place, par exemple `.env.dj42`, ne serait pas ignoré par git).
4. Recréer chaque environnement au même chemin, avec `-r requirements.txt -c constraints.txt`. Si `pip` échoue sur le
   certificat : utiliser un `pip` 24.2 ou plus récent comme au §1.2, sans `--trusted-host`.
5. `pip check`, `manage.py check`, `migrate` (rien à appliquer de nouveau pour ce lot), puis message de fin.
6. Chaque branche encore ouverte est rebasée sur `main` avant ses prochains tests.
7. Garder les anciens dossiers jusqu'à la prochaine suite complète verte : le retour arrière consiste à les remettre.

Décider aussi **quel environnement fait référence** ; en garder deux entretient les écarts.

## 8. Retour arrière

| Moment | Procédure | Base de données |
|---|---|---|
| Avant fusion | abandonner la branche et l'environnement isolé | rien |
| Après fusion | annuler ensemble les commits DJ-1 et DJ-2 (`condition=` empêche Django 4.2 de démarrer), puis DJ-3, ainsi que le correctif des tests de migration (`7bd2947`, `_fixture_setup` en méthode de classe) ; remettre les anciens environnements | rien : mêmes migrations ; les mots de passe re-hachés restent vérifiables |

Revenir en arrière rétablit des versions avec des CVE connues : à réserver à un blocage, avec une date de reprise.

## 9. Risques

| Risque | Effet | Parade |
|---|---|---|
| Échecs inconnus dans la suite (messages, admin, comportements DRF) | durée de DJ-4 non bornée | tests ciblés d'abord ; une seule suite complète |
| Une seule machine, suites de 2 h 30, coupures de session | retard | gel convenu entre dev-A et dev-B ; CI en complément |
| Bascule pendant un travail de dev-B | tests cassés | procédure du §7 |
| Pillow 13, version majeure récente | régression sur les images | tests d'images et recette d'envoi |
| Re-hachage à 1 000 000 d'itérations | connexion plus coûteuse sur une petite instance | mesurer avant la production |
| Correctifs de sécurité publiés après ce plan | versions déjà dépassées | revérifier le §2 le jour J |
| Transitives non figées | environnements différents | `constraints.txt` |
| 5.2 en support étendu jusqu'en avril 2028 | nouvelle migration à prévoir | backlog : 6.2 LTS après avril 2027 |

## 10. Questions pour l'utilisateur

| Q | Question | Recommandation |
|---|---|---|
| Q1 | Approuver la migration, et quand ? | Oui, juste après la fusion de SEC-DJ42 et la livraison des branches les plus avancées ; en tout cas avant la production. |
| Q2 | Inclure les mises à jour de sécurité de DRF, Daphne, Pillow et cryptography dans le même lot ? | Oui : une seule suite complète. Si la migration est reportée, ouvrir une tâche séparée en 4.2.30 (Daphne 4.2.3, Pillow 13, cryptography 50.0.2, DRF 3.17.2), DRF restant alors vulnérable en partie. |
| Q3 | Autoriser la réécriture `check=` en `condition=` dans 4 migrations déjà partagées ? | Oui : aucun effet sur le schéma, SQL comparé avant et après. |
| Q4 | Figer les dépendances transitives dans `backend/constraints.txt` ? | Oui. |
| Q5 | Autoriser la recréation des deux environnements virtuels du poste, et en garder lequel à terme ? | Les recréer à la bascule ; à terme `backend\venv` seul, si aucun outil ne dépend de `.env`. |
| Q6 | Autoriser le push de la branche et une demande de fusion pour la suite en CI ? | Oui. |

## Relevé au passage (hors lot)

- `REST_FRAMEWORK` ne définit pas `DEFAULT_RENDERER_CLASSES` : l'interface navigable de DRF est active dans tous les
  environnements. À traiter avant la production.
- `settings.py:328`, `SECURE_BROWSER_XSS_FILTER` : sans effet depuis Django 4.0.
- Django 5.1 permet `transaction_mode` et `init_command` pour SQLite : piste contre « database is locked », à évaluer
  séparément.
