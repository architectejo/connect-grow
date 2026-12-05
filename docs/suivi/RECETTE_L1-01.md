# Recette L1-01 (L1-01-Q) — organisations : équipe, invitations, gouvernance

- **Date :** 05/12/2026 ; **testeur :** qa-testeur.
- **Méthode :** serveur `runserver` réel (127.0.0.1:8777) sur une base SQLite temporaire (répertoire de travail temporaire, `DB_NAME` absolu, `migrate`, `setup_roles`, `seed_catalog`), 21 comptes fictifs (aucune vraie adresse ni vrai numéro), scénarios HTTP (`urllib`) ; opérations hors API (création en masse d'organisations, désactivation de compte, sanction, levée de revue, commandes cron) par un processus Django sur la même base. Jamais `backend/db.sqlite3`. Aucun fichier de test ajouté au dépôt (les tests existants de `apps/identity` couvrent déjà les cas unitaires ; la recette a surtout vérifié le comportement de bout en bout) ; aucun commit.
- **Écarts d'environnement signalés :** la limite `org_sensitive` (10/h) et le compteur d'échecs de jeton ont obligé à redémarrer le serveur entre scénarios (cache en mémoire) ; ce sont des comportements voulus.

## 1. Résultats par scénario

| # | Scénario | Résultat |
|---|---|---|
| 1a | Création d'une puis plusieurs organisations ; `org_create_burst` (2/h) : 3e création HTTP en 429 | OK (anomalie n°1, mineure : message du 429) |
| 1b | 5e création : 201, `governance.under_review = true`, absente de l'annuaire, de la page vendeur, des offres (liste, détail) ; éditable et lisible par son équipe ; invitation refusée `organization_under_review` | OK |
| 1c | 8e création (3 organisations déjà en revue) : 409 `account_review_required`, message sans chiffre ; `limits/` et `contexts/` sans seuil | OK |
| 1d | Levée de la revue : groupe Vérification OK ; Administrateur seul refusé ; superutilisateur hors groupe refusé ; après levée, visible au public et invitations possibles | OK |
| 2a | Liste des membres : clés exactes (+ `scope`), noms abrégés, aucun téléphone, e-mail ni nom complet, ordre des rôles, `is_last_effective_owner` `null` hors gestionnaires, pagination, non-membre / organisation inexistante `DENY_RELATION`, anonyme 401, `POST members/` 405, `transfer-ownership/` 404 | OK |
| 2b | Changement de rôle (effet immédiat, idempotent, `role=OWNER` refusé `use_primary_admin_nomination`, administrateur sur administrateur principal 403, membership d'une autre organisation 404, scope `CITY` ou sans `id` refusé), retrait (jeton conservé : `DENY_RELATION` en contexte organisation, personnel intact), départ | OK |
| 2c | `last_owner`, `last_effective_owner` (refusé si offre active ; permis sans offre active, conforme à l'ADR 0008 §9) | OK |
| 2d | Rôle `MEMBER` : capacités `[org.leave, org.view_internal]`, pas de statistiques ni de corbeille, pas d'offre en pause, pièces KYB 403 ; analyste et éditeur 403 sur les pièces ; périmètre non-organisation : seulement `org.leave` | OK |
| 3a | Invitations : création (jeton 43 car., base sans jeton), liste sans jeton, aperçu (jeton dans le corps, `GET` 405), refus, révocation, doublon de révocation 409, rejeu 404, acceptations concurrentes (1 seule réussit), `already_member` | OK |
| 3b | Réponses `invitation_invalid` uniformes (inconnu, mal formé, vide, 5000 car., nombre, révoqué, organisation suspendue, échu, émetteur rétrogradé) | OK |
| 3c | Invitation Administrateur : 202, aucun droit ni contexte avant confirmation, code 6 chiffres non relisible (liste `awaiting/`, base), nom abrégé et indice téléphone visibles seulement du confirmateur, confirmation (mot de passe, codes invalides ou mal formés, nouveau code, 5e échec : `confirmation_code_exhausted` + `REJECTED`), rejet, retrait, double attente 409, expiration, rejets automatiques (émetteur retiré ou désactivé) | OK |
| 3d | Plafond d'invitations en attente (21e : 409), compteur d'échecs de jeton (5 puis 429), commande `expire_invitations` idempotente | OK |
| 4 | Nominations : création (mot de passe, confirm), aucun rôle avant acceptation, doublon, soi-même, cible inconnue, listes par rôle, acceptation, refus, annulation, `TRANSFER`, D7 (standard : permis ; renforcé : `primary_admin_change_requires_verification`), revue (catégorie sensible : `PENDING_REVIEW`, retrait pendant la revue, file et décision réservées au groupe Vérification, conflit d'intérêts journalisé, rejet), retrait de catégorie sans effet sur le niveau | OK |
| 5 | Sans administrateur principal (désactivation ou sanction) : `MISSING` servi aux membres, organisation absente de l'annuaire, page vendeur et offres 404, aucune promotion automatique, notification aux seuls OWNER/ADMIN, `sync_organization_governance` idempotente, sortie par réactivation ou levée de sanction | OK |
| 6 | `account-deletion-blockers` : vide, `archive`, `transfer_ownership` (+ comptage sans identité), `wait_for_unsuspension`, organisation à deux administrateurs principaux non listée, aucune écriture d'audit | OK ; `has_other_blocker = true` non rejoué en HTTP (compte banni = jeton inutilisable), couvert par `tests_account_blockers.py` |
| 7 | Fuites : analyse des 196 `AuditLog`, 201 événements d'outbox, 84 notifications contre jetons, codes, étiquettes, téléphones, e-mails, noms de famille, mots de passe | OK (aucune occurrence) |

## 2. Anomalies

1. **[Mineure] Le 429 de `org_create_burst` révèle la durée de la fenêtre.** Étapes : un compte crée 2 organisations puis une 3e en moins d'une heure. Attendu (contrat §7.5) : message générique de dépassement, sans valeur. Obtenu : `{"detail":"Requête ralentie. Réessayez dans 3570 secondes.","code":"throttled"}`, qui laisse déduire la fenêtre (1 h). Probable : message `Throttled` générique du gestionnaire d'exceptions (`backend/apps/common/exception_handler.py`). Même message pour tous les throttles.
2. **[Cosmétique] Contrat §7.6 : `contexts/` annonce `results` non paginé, la réponse porte `count`, `next`, `previous`.** Aucun impact fonctionnel ; aligner le contrat ou la réponse.
3. **[Cosmétique] Contrat §7.3.4 vs implémentation :** l'annulation d'une nomination par un éditeur ou un membre non visé répond `404 nomination_not_found` (le code `governance.cancel_primary_admin_nomination` le documente) ; le contrat ne précise que `403 DENY_PERMISSION`. Préciser le contrat.

Aucune anomalie bloquante ni majeure.

Observations (non des anomalies) : un compte qui envoie 5 jetons inconnus est bloqué 15 minutes y compris pour un jeton valide (voulu, §2.7) ; chaque essai de code de confirmation consomme aussi `org_sensitive` (10/h), donc au plus 10 essais par heure et par confirmateur.

## 3. Cas non testés en automatique (recette manuelle en navigateur)

- Focus clavier et ordre de tabulation des dialogues (invitation, confirmation avec mot de passe et code, nomination), retour du focus à la fermeture.
- Drawer mobile de l'espace organisation (ouverture, fermeture, focus piégé).
- Lecteurs d'écran : annonces `aria-live` des erreurs, du code de rattachement affiché une fois, des bannières `MISSING` et `under_review`.
- Retour par le cache avant-arrière (bfcache) : jeton d'invitation dans le fragment d'URL, code affiché après retour arrière, bannière de gouvernance à jour.
- Copie du lien d'invitation (presse-papier), mise en page des écrans d'équipe sur petit écran.
- Actions d'administration Django réelles (levée de revue, décision de nomination par le formulaire) : les services ont été exercés, pas l'interface d'administration.
- Concurrence sur MySQL (registre de recette ADR 0008 §17.5.4) : hors périmètre SQLite.
- `has_other_blocker = true` en HTTP (voir scénario 6).

## 4. Front

`npm run lint` : 0 erreur, 20 avertissements (`react-refresh/only-export-components`, préexistants) ; `npm run test` : 89 fichiers, **1 326 tests verts** ; `npm run build` non relancé dans cette reprise. Les tests Vitest couvrent les écrans d'équipe, d'invitation (acceptation, 202 en attente de confirmation, retrait, nouveau code), de nominations, de bannières `MISSING` et `under_review`, la gestion des codes d'erreur et l'absence de pause hors ligne des mutations sensibles (F6). Le comportement navigateur réel reste à recetter (§3). La suite backend complète n'a pas été relancée (aucun fichier de test ajouté).

## 5. Couverture et recommandation

Couverture : les critères des stories L1-01a à h et k, et les amendements de l'ADR 0010 (gouvernance, invitations v2, nominations, anti-abus, état `MISSING`) sont exercés de bout en bout, plus les règles 2, 3, 10 et 12 (aucune fuite, aucun droit avant confirmation ou revue, pas de plan ni de paiement dans les routes, audit sans donnée personnelle). Non couverts : voir §3.

**Recommandation : L1-01 acceptée** (réserve : les trois anomalies mineures ou cosmétiques peuvent être traitées sans bloquer la clôture).
