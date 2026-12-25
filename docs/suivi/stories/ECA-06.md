# ECA-06 — Événements : user stories et découpage en livraisons

Statut : analyse (aucun code). Date : 24/12/2026. Auteur : analyste-fonctionnel.
Réf. : BACKLOG ECA-06 ; CDC v1.2 §3.10, §3.16, §3.17, §4.2, §4.4 ; dossier client doc01 (EVT-001, 002, 006), doc03 §9 (TX-EVT), doc05, doc06 §12, doc07 (TRU-AC-10), doc08 §15, doc10 (EVT-03, 07, 08, NET-07), doc12 (LEG-EVT-02, 05, 06), doc13 (CheckIn) ; règles verrouillées 2, 5, 7, 8, 10, 11, 12.

Méthode : lecture du code et des documents. Aucun test n'a été lancé pour cette analyse. Les noms de routes, de champs et de codes d'erreur sont des **propositions** : le chef de projet les fige avant de paralléliser.

---

## 1. Résumé

| ID | Titre | Taille | Dépend de | Bloquée par une réponse ? | Architecte | Designer | Auditeur |
|---|---|---|---|---|---|---|---|
| ECA-06-S1 | Catégories d'événements | M | ECA-17 | Non (liste initiale ajustable au back-office) | Avis court | Non | Non |
| ECA-06-S2 | Vue semaine et filtres du calendrier | M | Aucune ; filtre catégorie : S1 | Non | Non | Oui, léger | Non |
| ECA-06-S3 | Capacités `event.*` propres | S | Aucune | Non | Avis court | Non | **Oui** |
| ECA-06-S4 | Membres désignés au contrôle, par événement | M | S3 | Non pour les membres ; bénévoles externes : Q-ECA-06-8 | **Oui** | **Oui** | **Oui** |
| ECA-06-S5 | Événement en ligne et lien de participation | M | S3 | Non avec le défaut strict ; « gratuit libre » : Q-ECA-06-4 | Avis court | Oui, léger | **Oui** |
| ECA-06-S6 | Événement privé (par lien) | L | S3 ; après S5 de préférence | Non pour la version CDC ; invitations et particuliers : Q-ECA-06-1 et 2 | **Oui** | **Oui** | **Oui** |
| ECA-06-S7 | Corbeille des événements | M | S3 | Non | Avis court | Non | Non |
| ECA-06-S8a | Contrôle hors ligne : pack et synchronisation (API) | L | S3 ; S4 de préférence | Non pour le cadrage ; **mise en service** : Q-ECA-06-9 | **Oui** | Non | **Oui** |
| ECA-06-S8b | Contrôle hors ligne : écran et stockage sur l'appareil | L | S8a (contrat figé) | Même réserve | **Oui** | **Oui** | **Oui** |

Ordre recommandé : **S3 → S1 → S2 → S7 → S4 → S5 → S6 → S8a → S8b** (détail au §6).

Aucune story n'a besoin d'une réponse du client pour démarrer. Les parties qui en ont besoin sont isolées en « hors périmètre » avec la question correspondante.

---

## 2. État actuel

| Sujet | Ce qui existe | Ce qui manque réellement |
|---|---|---|
| Catégories | Rien dans `backend/apps/events/models.py`. `catalog.Category` existe, mais sert la marketplace et n'a pas d'état actif/inactif | Référentiel, champ sur l'événement, route publique, filtre, choix dans le formulaire, affichage |
| Lien en ligne | Rien. `city_id` et `venue_name` sont obligatoires (`models.py`, `serializers.py` `EventInput`, `EventForm.tsx`) | Mode de participation, lien, règle d'accès au lien |
| Événement privé | Rien. Deux points de passage uniques filtrent déjà le public : `public_queryset()` et `get_public_event()` (`services.py`, l. 69 et 87) | Champ de visibilité, filtre dans ces deux fonctions, accès par lien, accès des détenteurs |
| Vue semaine | Calendrier mensuel : `CalendarView` (paramètre `month`), `calendar_days()`, `MonthCalendar.tsx`, `Events.tsx` | Paramètre de semaine, composant, filtres « payant » (l'API l'accepte déjà avec `free=false`), date et ville du visiteur par défaut (Kinshasa est en dur dans `Events.tsx`) |
| Réseau faible | Rien. `EventCheckIn.tsx` exige le réseau. `lib/cache-rules.ts` interdit tout cache des billets. `lib/events.ts` précise que « le front ne décide jamais seul » | Pack téléchargé, stockage local, file de scans, synchronisation, conflits, table des scans |
| Membres désignés | Contrôle ouvert à tout rôle ayant `offer.delete` : propriétaire, administrateur, éditeur (`services.py`, `CAP_CHECK_IN`) | Désignation nominative par événement, capacités propres, écran utilisable par un simple membre |
| Corbeille | Rien pour les événements. Modèle à suivre : `marketplace/services.py` (`move_to_trash`, `restore_from_trash`) et `purge_offer_trash` | Mise en corbeille, restauration, suppression définitive, purge, refus si des commandes existent |

Points déjà en place, à **ne pas régresser** :

- `check_in()` : un billet passe de VALID à USED par comparaison et écriture atomique ; deux scans simultanés ne donnent qu'une entrée.
- Un scan avant l'ouverture est refusé sans consommer le billet.
- `verify_ticket()` ne consomme rien et ne renvoie aucune donnée personnelle.
- Le secret de signature des billets (`EVENTS_TICKET_SECRET`) ne quitte jamais le serveur.
- La liste publique répond avec un nombre constant de requêtes SQL (`tests_perf.py`).

---

## 3. Conformité

| Règle ou source | Constat | Conséquence pour les stories |
|---|---|---|
| Règle 2 : permission ≠ plan | Le contrôle d'entrée vient d'un rôle. Aucun plan n'est lu aujourd'hui | S3 et S4 : test qui le prouve, avec et sans plan payant |
| Règle 5 : « Sponsorisé » | doc05 : seul un « événement public éligible » peut être promu | S6 et S7 : un événement privé ou en corbeille n'est pas promouvable (contrainte transmise à ECA-08) |
| Règle 7 : paiement confirmé | Non touchée. Le lien en ligne dépend du billet, donc du paiement confirmé | S5 : aucun lien pour une commande en attente |
| Règle 8 : états indépendants | Visibilité, corbeille, statut et billets sont distincts | S6 et S7 : aucun nouveau statut d'`Event` ; champs séparés |
| Règle 10 : données par finalité | Adresse affichée publiquement aujourd'hui. Pack hors ligne = données sur un appareil personnel | S5, S6, S8 : voir les critères |
| Règle 11 : configurable | Catégories et délais ne doivent pas être en dur | S1, S7, S8 : référentiel ou `EventsSettings` |
| Règle 12 : journal | Toute action sensible | Codes d'audit au §7 |
| Périmètre CDC §1.4 et §3.10 | EVT-001 et EVT-004 à 007 sont retenus. **EVT-002 et EVT-003 ne le sont pas**, alors que le backlog cite EVT-002 | Voir C1 et C2 |

### Contradictions relevées (non tranchées)

- **C1 — Sens du mot « privé ».** CDC §3.10 : « accessible par lien, non indexé ». doc01 EVT-002 et doc06 : invités, réponses (RSVP), accès sur invitation. doc03 distingue d'ailleurs « non listé » et « invitation » comme deux visibilités différentes. Options : (a) lien secret, sans liste d'invités ; (b) invitations nominatives ; (c) les deux. Voir Q-ECA-06-1.
- **C2 — Qui organise un événement privé.** doc01 EVT-002 : « événement privé personnel », acteur individuel. doc05 (Q28) : pass payant ou Premium. CDC §1.3 et code : organisation ou prestataire seulement. Voir Q-ECA-06-2.
- **C3 — « Gratuit libre » et lien réservé.** CDC §3.10 admet un événement gratuit sans inscription. Le brief demande que le lien en ligne ne soit visible que des personnes autorisées. Sans inscription, personne n'est identifiable. Voir Q-ECA-06-4.
- **C4 — Liste des catégories.** Le CDC cite des exemples (concert, salon, conférence, formation, culte, sport). doc03 §9 définit neuf familles, dont « Privé / familial » et « Opérationnel restreint ». Voir Q-ECA-06-7.
- **C5 — Corbeille « par son auteur ».** CDC §3.16 dit « par son auteur ». Pour une organisation, le code raisonne par rôle. Lecture retenue : même règle que les annonces (rôle, pas personne). Ce n'est pas un changement de règle : c'est le comportement déjà livré pour la marketplace.
- **C6 — Hors ligne et « aucune action différée ».** Le front pose partout qu'aucune action n'est mise en file. Le CDC demande la synchronisation des scans. S8 est donc la **première exception**, limitée au contrôle d'entrée. Un ADR doit la fixer.

---

## 4. Stories

### ECA-06-S1 — Catégories d'événements

En tant que visiteur, je veux filtrer les événements par catégorie, afin de trouver ceux qui m'intéressent.
En tant que staff, je veux gérer la liste des catégories, afin de l'adapter sans livraison de code.

Réf. : CDC §3.10, §3.17 ; EVT-001, EVT-004, doc03 §9 ; règle 11 ; lot 2.
Applications : `events` (modèle, services, vues, admin, migration), front (`EventForm.tsx`, `Events.tsx`, `EventDetail.tsx`, `lib/events.ts`, `api/types.ts`).
Taille : M. Dépend de : ECA-17 (même app, numéro de migration).

**Règles métier**

- Référentiel propre aux événements : nom, slug, description courte, ordre, actif ou non. Emplacement recommandé : app `events`. L'alternative `catalog` appartient à dev-A ; l'architecte confirme.
- Une catégorie désactivée n'est plus proposée. Les événements qui la portent la gardent.
- La catégorie est obligatoire pour **publier**, pas pour enregistrer un brouillon.
- Les événements déjà publiés sans catégorie restent en ligne.
- Semis initial proposé : sept familles de doc03 actives (Business & networking, Formation & atelier, Culture & divertissement, Communauté & social, Sport & fitness, Religieux / spirituel, Cause / association). « Privé / familial » et « Opérationnel restreint » sont créées inactives.

**Critères d'acceptation**

- [ ] CA-1. Étant donné trois catégories actives et une inactive, quand un visiteur appelle `GET /api/v1/events/categories/`, alors il reçoit les trois actives, dans l'ordre réglé, avec `id`, `name`, `slug`, `description`.
- [ ] CA-2. Étant donné un membre du staff autorisé, quand il crée, renomme ou désactive une catégorie au back-office, alors le changement est visible par l'API sans redémarrage et une ligne `AuditLog` est créée.
- [ ] CA-3. Étant donné une catégorie « Culture », quand le staff crée « culture » ou « CULTURE », alors la création est refusée comme doublon.
- [ ] CA-4. Étant donné une catégorie utilisée par un événement, quand le staff tente de la supprimer, alors la suppression est refusée et la désactivation reste possible.
- [ ] CA-5. Étant donné un brouillon sans catégorie, quand l'organisateur le publie, alors la réponse est 400 avec une erreur sur `category_id`, et l'événement reste DRAFT.
- [ ] CA-6. Étant donné une catégorie inactive ou inconnue, quand l'organisateur la choisit, alors la réponse est 400 sur `category_id`. S'il modifie un autre champ d'un événement qui porte déjà une catégorie devenue inactive, la modification est acceptée.
- [ ] CA-7. Étant donné un événement publié avant la livraison, quand on lit sa fiche, alors elle répond 200 avec `category: null`, et l'écran n'affiche aucune étiquette vide.
- [ ] CA-8. Étant donné des événements de deux catégories, quand on appelle la liste ou le calendrier avec `?category=<id ou slug>`, alors seuls ceux de la catégorie sortent. Le filtre se combine avec ville, commune, gratuit et période.
- [ ] CA-9. Étant donné `?category=inconnue`, quand on appelle la liste, alors la réponse est 400 sur `category` (même règle que `city`).
- [ ] CA-10. Étant donné 20 puis 40 événements, quand on appelle la liste, alors le nombre de requêtes SQL est identique.
- [ ] CA-11. Étant donné une catégorie renommée par le staff, quand on relance le semis, alors aucun doublon n'est créé et le nom du staff est conservé.
- [ ] CA-12. Étant donné une base vierge, quand on lance `seed_demo`, alors la commande se termine sans erreur et les événements de démonstration ont une catégorie.

**Cas limites** : référentiel vide (le formulaire l'indique et la publication est refusée) ; catégorie désactivée entre l'ouverture du formulaire et l'envoi (CA-6).
**Hors périmètre** : sous-catégories (niveau 2 de doc03), icônes, notifications par centre d'intérêt.
**Questions ouvertes** : Q-ECA-06-7, non bloquante.
**Coordination dev-A** : `common/seed_demo` (CA-12), `EXPECTED_PUBLIC` dans `common/tests.py`, champ ajouté aux cartes d'événement (accueil).

---

### ECA-06-S2 — Vue semaine et filtres du calendrier

En tant que visiteur, je veux voir les événements d'une semaine dans ma ville, afin de choisir ma sortie.

Réf. : CDC §3.9, §3.10 ; EVT-004 ; lot 2.
Applications : `events` (`views.py`, `services.py`, sans migration), front (`Events.tsx`, `use-events.ts`, nouveau `WeekCalendar.tsx`).
Taille : M. Dépend de : rien ; le filtre catégorie arrive avec S1.

**Règles métier**

- Une semaine va du lundi 00:00 au dimanche 24:00, dans le fuseau du serveur, comme le mois aujourd'hui.
- `month` et `week` s'excluent.
- Ville par défaut : celle du profil du visiteur connecté si elle est renseignée, sinon Kinshasa. Le choix manuel l'emporte.

**Critères d'acceptation**

- [ ] CA-1. Étant donné des événements lundi, dimanche et le lundi suivant, quand on appelle `GET /api/v1/events/calendar/?city=<ville>&week=2026-12-28`, alors les deux premiers sortent, pas le troisième.
- [ ] CA-2. Étant donné la semaine du 28/12/2026, quand un événement a lieu le 02/01/2027, alors il figure dans la réponse (semaine à cheval sur deux années).
- [ ] CA-3. Étant donné un événement du samedi au mardi, quand on lit la première semaine, alors il figure samedi et dimanche ; dans la suivante, lundi et mardi.
- [ ] CA-4. Étant donné un événement qui finit dimanche à minuit pile, quand on lit la semaine suivante, alors il n'y figure pas.
- [ ] CA-5. Étant donné `week` qui n'est pas un lundi, un format invalide, ou `week` et `month` ensemble, quand on appelle la route, alors la réponse est 400 avec le champ en cause.
- [ ] CA-6. Étant donné un appel avec `month` seul, quand on compare à la réponse d'avant la story, alors elle est identique (tests existants inchangés).
- [ ] CA-7. Étant donné plus de 200 événements sur la période, quand on lit le calendrier, alors la réponse contient `truncated: true` et l'écran invite à filtrer. Aujourd'hui la coupure à 200 est silencieuse.
- [ ] CA-8. Étant donné l'écran Événements, quand on choisit « Payant », alors l'appel contient `free=false` et seuls les événements avec un billet payant actif sortent.
- [ ] CA-9. Étant donné un visiteur connecté dont la ville est Lubumbashi, quand il ouvre l'écran sans filtre dans l'adresse, alors Lubumbashi est sélectionnée. Pour un visiteur anonyme, c'est Kinshasa.
- [ ] CA-10. Étant donné la vue semaine, quand on utilise « semaine précédente » ou « semaine suivante », alors la semaine, la vue et les filtres sont dans l'adresse de la page et survivent à un rechargement.
- [ ] CA-11. Étant donné la vue semaine à 360 px de large, quand on l'affiche, alors il n'y a pas de défilement horizontal, et chaque jour et chaque événement est atteignable au clavier avec un libellé lisible par un lecteur d'écran.

**Hors périmètre** : vue jour, export .ics d'une semaine, position GPS du visiteur.
**Questions ouvertes** : aucune.

---

### ECA-06-S3 — Capacités `event.*` propres

En tant qu'organisation, je veux que les droits sur les événements soient distincts des droits sur les annonces, afin de pouvoir les confier séparément.

Réf. : CDC §4.2 ; EVT-006, doc06 (PERM-EVT-PUBLISH, PERM-EVT-CHECKIN) ; règle 2 ; lot 2.
Applications : `identity` (`capabilities.py`), `events` (constantes `CAP_*`), front (`lib/events.ts`). Sans migration attendue.
Taille : S. Dépend de : rien. **Prérequis de S4 à S8.**

**Règle métier** : comportement **strictement identique** à aujourd'hui. Seuls les noms changent.

| Nouvelle capacité | Remplace | Rôles (inchangés) | Classement (inchangé) |
|---|---|---|---|
| `event.view_internal` | `offer.view_internal` | tous sauf MEMBER | jamais bloquée par une mesure ; permise en CLOSING |
| `event.publish` | `offer.publish` | OWNER, ADMIN, EDITOR | bloquée par un blocage de publication |
| `event.edit` | `offer.edit` | OWNER, ADMIN, EDITOR | bloquée par un blocage de publication |
| `event.cancel` | `offer.delete` | OWNER, ADMIN, EDITOR | jamais bloquée par une mesure |
| `event.check_in` | `offer.delete` | OWNER, ADMIN, EDITOR | jamais bloquée par une mesure ; refusée en CLOSING, comme aujourd'hui |

`event.manage_staff` arrive avec S4. `event.delete` arrive avec S7.

**Critères d'acceptation**

- [ ] CA-1. Étant donné chaque rôle, chaque action (créer, modifier, publier, reporter, annuler, scanner, vérifier, lire le bilan) et chaque cycle de vie de l'organisation, quand on compare avant et après, alors la matrice « autorisé / refusé » et les codes d'erreur sont identiques (test paramétré).
- [ ] CA-2. Étant donné un prestataire, quand il gère ses propres événements, alors tout ce qui était permis le reste.
- [ ] CA-3. Étant donné un compte personnel sans organisation, quand il commande un billet, alors la commande fonctionne (`create_order` utilise la capacité de lecture dans le contexte personnel).
- [ ] CA-4. Étant donné une organisation sans plan puis avec le plan le plus élevé, quand on calcule les capacités `event.*` de chaque rôle, alors elles sont identiques.
- [ ] CA-5. Étant donné le test de classement des capacités (`tests_lifecycle_restrictions`), quand il s'exécute, alors chaque capacité `event.*` est classée.
- [ ] CA-6. Étant donné le code de `events`, quand on y cherche `offer.`, alors aucune capacité n'est empruntée.
- [ ] CA-7. Étant donné le front, quand on ouvre l'écran d'organisation avec chaque rôle, alors les boutons affichés sont les mêmes qu'avant.

**Hors périmètre** : nouveau rôle, plusieurs rôles par membre (table `RoleAssignment` de l'ADR 0010, non livrée).
**Questions ouvertes** : contrôle des entrées quand l'organisation est en fermeture ou suspendue, Q-ECA-06-13.

---

### ECA-06-S4 — Membres désignés au contrôle, par événement

En tant qu'organisation, je veux désigner des membres pour contrôler les entrées d'un événement, afin de ne pas leur donner de droits de gestion.
En tant que membre désigné, je veux retrouver l'événement que je contrôle, afin de scanner les billets.

Réf. : CDC §3.10 ; EVT-006, doc06 §12 (« si assigné », « Event scope seulement »), doc08 §15, doc10 EVT-08 ; règles 2, 10, 12 ; lot 2.
Applications : `events` (table de désignation, migration, routes), `identity` (`event.manage_staff`, lecture des membres par service), front (panneau « Équipe de contrôle », écran « Mes contrôles », `EventCheckIn.tsx`).
Taille : M. Dépend de : S3.

**Règles métier**

- Désignation **nominative**, sur **un** événement, par un propriétaire ou un administrateur.
- La personne désignée est un membre actif de l'organisation, quel que soit son rôle.
- Elle peut scanner et vérifier. Elle lit le minimum : titre, dates, lieu, statut, nombre d'entrées validées.
- Elle ne voit ni recettes, ni bilan des ventes, ni commandes, ni liste de détenteurs.
- Les propriétaires, administrateurs et éditeurs gardent le contrôle par leur rôle.
- Aucun plan n'ouvre ni ne limite cette désignation.

**Options pour l'architecte**

| Option | Avantage | Limite |
|---|---|---|
| A. Nouveau rôle « contrôleur » d'organisation | Simple | Vaut pour tous les événements ; un membre n'a qu'un rôle (ADR 0010) |
| **B. Table de désignation dans `events` (recommandée)** | Portée = événement, conforme à doc06 et EVT-08 | Une seconde source de droit, à encadrer dans un seul point de passage |
| C. `RoleAssignment` de l'ADR 0010 | Modèle général | Non livré ; dépasse ECA-06 |

**Critères d'acceptation**

- [ ] CA-1. Étant donné un membre de rôle MEMBER, quand un propriétaire le désigne sur l'événement A, alors il peut scanner et vérifier les billets de A dès la requête suivante.
- [ ] CA-2. Étant donné ce membre, quand il tente de scanner ou de vérifier sur l'événement B de la même organisation, alors la réponse est la même que pour un événement inexistant (404).
- [ ] CA-3. Étant donné ce membre, quand il appelle le bilan, la modification, l'annulation, les types de billets ou la désignation, alors chaque appel est refusé, et aucune réponse ne contient de montant ni de nom de détenteur.
- [ ] CA-4. Étant donné ce membre, quand il ouvre l'écran de contrôle, alors l'écran s'affiche avec le titre, les dates, le lieu et le nombre d'entrées, sans appeler le bilan. Aujourd'hui l'écran exige `offer.view_internal`.
- [ ] CA-5. Étant donné une désignation révoquée, un membre retiré ou un départ volontaire, quand la personne scanne ensuite, alors l'appel est refusé et le billet reste VALID.
- [ ] CA-6. Étant donné un scan en cours, quand la révocation intervient avant l'écriture, alors aucune entrée n'est enregistrée (même garantie que dans `check_in()` aujourd'hui).
- [ ] CA-7. Étant donné un éditeur, quand il tente de désigner quelqu'un, alors la réponse est 403.
- [ ] CA-8. Étant donné une personne qui n'est pas membre actif, quand on tente de la désigner, alors la réponse est 400 et ne dit pas si un compte existe.
- [ ] CA-9. Étant donné un événement d'un prestataire, quand on tente une désignation, alors la réponse est 409 `event_staff_not_supported` et l'écran n'affiche pas le panneau.
- [ ] CA-10. Étant donné une désignation répétée, quand on l'envoie deux fois, alors une seule désignation active existe et une seule ligne d'audit est créée.
- [ ] CA-11. Étant donné une désignation ou une révocation, quand elle réussit, alors `AuditLog` contient `EVENT_STAFF_ASSIGNED` ou `EVENT_STAFF_REVOKED`, avec l'acteur, la cible et l'événement.
- [ ] CA-12. Étant donné une organisation sans plan, quand elle désigne un membre, alors cela fonctionne.
- [ ] CA-13. Étant donné un membre désigné sur deux événements à venir et un événement terminé depuis plus longtemps que le délai réglé (`check_in_listed_hours_after`), quand il ouvre « Mes contrôles », alors il voit les deux à venir, avec un accès direct au scan.

**Cas limites** : événement annulé (désignation sans effet, scan refusé) ; membre retiré puis réinvité (l'ancienne désignation ne revit pas).
**Hors périmètre** : contrôleurs sans appartenance à l'organisation, équipe d'un prestataire, statistiques par contrôleur.
**Questions ouvertes** : Q-ECA-06-8.

---

### ECA-06-S5 — Événement en ligne et lien de participation

En tant qu'organisateur, je veux publier un événement en ligne ou mixte, afin de réunir des personnes à distance.
En tant que participant inscrit, je veux retrouver le lien dans mes billets, afin de rejoindre l'événement.

Réf. : CDC §3.10 ; EVT-001 (visibilité et participation sont deux réglages distincts), doc03 (`attendance_mode`) ; règles 7, 10, 12 ; lot 2.
Applications : `events` (champs, migration, sérialiseurs, .ics, notifications), front (`EventForm.tsx`, `EventDetail.tsx`, `TicketCard.tsx`).
Taille : M. Dépend de : S3. À coordonner avec ECA-05 (e-mail et PDF : ne jamais y mettre le lien).

**Règles métier**

- Trois modes : sur place, en ligne, mixte. Les événements existants sont « sur place ».
- Ville obligatoire dans tous les cas : c'est la ville de rattachement, qui place l'événement au calendrier.
- Lieu obligatoire sur place et en mixte, facultatif en ligne.
- Le lien commence par `https://`. Longueur bornée.
- **Qui voit le lien** : l'équipe qui peut gérer l'événement, et le titulaire connecté d'un billet VALID ou USED d'un événement non annulé. Personne d'autre.
- Le public voit seulement « En ligne » ou « Sur place et en ligne ».
- Le mode est figé après publication. Le lien reste modifiable.

**Critères d'acceptation**

- [ ] CA-1. Étant donné un événement en ligne publié avec un lien, quand un visiteur anonyme lit la liste, le calendrier, la fiche, le .ics, la page de partage, la page de l'organisation et l'accueil, alors aucune réponse ne contient le lien ni un champ `online_url` (test qui cherche la chaîne dans chaque réponse).
- [ ] CA-2. Étant donné un compte connecté sans billet, quand il appelle les mêmes routes, alors il ne reçoit pas le lien.
- [ ] CA-3. Étant donné une commande en attente de paiement, quand son auteur lit sa commande, alors il ne reçoit pas le lien. Après confirmation du paiement par le fournisseur, il le reçoit dans « Mes billets ».
- [ ] CA-4. Étant donné un billet annulé, ou un événement annulé, quand le titulaire lit ses billets, alors il ne reçoit pas le lien.
- [ ] CA-5. Étant donné un lien `http://`, `javascript:` ou sans domaine, quand l'organisateur l'enregistre, alors la réponse est 400 sur `online_url`.
- [ ] CA-6. Étant donné un brouillon en ligne ou mixte sans lien, quand on le publie, alors la réponse est 400 sur `online_url`.
- [ ] CA-7. Étant donné un brouillon en ligne sans aucun type de billet, même gratuit, quand on le publie, alors la réponse est 409 `online_event_needs_registration`. Raison : sans inscription, personne ne pourrait voir le lien (Q-ECA-06-4).
- [ ] CA-8. Étant donné un événement publié, quand on change son mode, alors la réponse est 400 sur `attendance_mode`.
- [ ] CA-9. Étant donné un événement publié avec des titulaires, quand l'organisateur change le lien, alors chaque titulaire reçoit une notification qui renvoie vers ses billets et **ne contient pas** le lien.
- [ ] CA-10. Étant donné une création ou une modification du lien, quand on lit `AuditLog`, alors la ligne contient le nom du champ, pas sa valeur. Il en va de même pour les notifications push, les e-mails, le PDF du billet et les publications sociales.
- [ ] CA-11. Étant donné une réponse qui contient le lien, quand on lit ses en-têtes, alors elle porte `Cache-Control: private, no-store`, et le service worker ne la stocke pas.
- [ ] CA-12. Étant donné un événement en ligne, quand on télécharge son .ics public, alors le champ LOCATION vaut « En ligne ».
- [ ] CA-13. Étant donné le formulaire en mode « En ligne », quand il s'affiche, alors le lieu n'est plus requis et une aide précise qui verra le lien.
- [ ] CA-14. Étant donné un événement existant avant la livraison, quand on le lit, alors il est « sur place » et son affichage est inchangé.

**Cas limites** : l'organisateur colle le lien dans la description publique (l'aide du formulaire l'avertit ; pas de blocage) ; un participant transmet le lien (non empêchable, dit clairement dans l'aide).
**Hors périmètre** : hébergement vidéo, lien unique par participant, présence mesurée en ligne, changement de mode après vente.
**Questions ouvertes** : Q-ECA-06-4, 5, 6. Aucune ne bloque la version stricte ci-dessus.

---

### ECA-06-S6 — Événement privé (par lien)

En tant qu'organisation ou prestataire, je veux publier un événement visible seulement par les personnes qui ont le lien, afin de réunir un groupe choisi.

Réf. : CDC §3.10 ; EVT-001, EVT-002 (partiel), doc06 §12, doc07 TRU-AC-10, doc10 EVT-07, doc12 LEG-EVT-05 ; règles 5, 8, 10, 12 ; lot 2.
Applications : `events` (champs, migration, services, routes), `social` (test), front (formulaire, fiche, partage, billets) ; demandes à dev-A (`platform_core`, `home`).
Taille : L. Dépend de : S3. Après S5 de préférence (mêmes fichiers).

**Règles métier**

- Visibilité : publique ou privée. Champ distinct du statut (règle 8). Valeurs extensibles : doc03 prévoit aussi « invitation ».
- Le lien contient un **jeton secret** propre à l'événement. L'identifiant de l'événement seul ne suffit pas, car il circule dans d'autres réponses.
- L'organisateur peut régénérer le jeton. L'ancien lien cesse alors de fonctionner.
- Toute personne qui a le lien peut lire la fiche et demander un billet. Le lien peut être transmis : l'écran le dit.
- Le titulaire d'un billet et l'équipe accèdent à la fiche par leur compte, sans le lien.
- Public vers privé : permis après publication, avec avertissement. Privé vers public : refusé après publication, car les participants se sont inscrits à un événement privé.
- Les mots interdits et les sanctions s'appliquent comme pour un événement public.

**Mise en œuvre recommandée** : filtrer dans `public_queryset()` et `get_public_event()`, qui alimentent déjà toutes les sorties publiques. `public_home_events`, ajoutée par dev-A, part de `public_queryset()` : elle hérite du filtre.

**Critères d'acceptation**

- [ ] CA-1. Étant donné un événement privé publié, quand on lit chacune de ces sorties, alors il en est absent, compteurs compris : liste, recherche, calendrier mois et semaine, page de l'organisateur, `public_home_events` et bloc d'accueil.
- [ ] CA-2. Étant donné cet événement, quand un anonyme appelle avec son seul identifiant la fiche, le .ics public ou la page de partage, alors il reçoit le même 404 que pour un identifiant inconnu (corps identique).
- [ ] CA-3. Étant donné le lien complet, quand un anonyme ouvre la page, alors il lit la fiche. La réponse porte `Cache-Control: private, no-store` et `X-Robots-Tag: noindex, nofollow`, et la page contient la balise `noindex`.
- [ ] CA-4. Étant donné un jeton faux, régénéré ou d'un autre événement, quand on l'utilise, alors la réponse est le même 404 neutre.
- [ ] CA-5. Étant donné des essais répétés de jetons depuis une même origine, quand le plafond réglé est dépassé, alors la réponse est 429. Le jeton a au moins 128 bits d'aléa.
- [ ] CA-6. Étant donné un compte sans preuve d'accès, quand il commande un billet avec l'identifiant de l'événement et du type de billet, alors la réponse est 404 et aucune place n'est réservée. Avec le jeton valide, la commande fonctionne.
- [ ] CA-7. Étant donné un titulaire de billet VALID ou USED, quand il suit une notification de report ou d'annulation vers `/events/<id>`, ou ouvre l'événement depuis ses billets, alors il voit la fiche. Aujourd'hui ces liens mènent à la route publique, qui répondrait 404.
- [ ] CA-8. Étant donné la fiche privée, quand un titulaire ou un porteur du lien demande le .ics, alors il l'obtient avec la même preuve d'accès, jamais sans.
- [ ] CA-9. Étant donné une organisation reliée à Facebook, quand elle publie un événement privé, alors aucune publication sociale n'est créée ou envoyée.
- [ ] CA-10. Étant donné la fiche privée, quand on ouvre le partage, alors seule l'action « Copier le lien » est proposée, à l'équipe seulement. Aucune balise Open Graph ne contient le titre, l'image ou la date.
- [ ] CA-11. Étant donné un porteur du lien sans billet, quand il lit la fiche, alors il voit la ville, la commune et le nom du lieu, mais pas l'adresse exacte. Un titulaire et l'équipe la voient (Q-ECA-06-3).
- [ ] CA-12. Étant donné un événement publié en public, quand l'organisateur le passe en privé, alors un avertissement précise que des copies déjà diffusées ne peuvent pas être rappelées. Il disparaît aussitôt des sorties d'`events`, et de l'accueil au plus tard à l'expiration de son cache.
- [ ] CA-13. Étant donné un événement publié en privé, quand on tente de le passer en public, alors la réponse est 409 `event_visibility_locked`.
- [ ] CA-14. Étant donné un événement privé, quand on demande une promotion, alors elle est refusée (contrat transmis à ECA-08).
- [ ] CA-15. Étant donné une création, un changement de visibilité ou une régénération du lien, quand on lit `AuditLog`, alors l'action y est, sans le jeton. Le jeton n'apparaît pas non plus dans les journaux du serveur (d'où le passage recommandé par le fragment `#`, comme pour les invitations d'organisation).
- [ ] CA-16. Étant donné un événement privé avec un lien en ligne (S5), quand un porteur du lien privé lit la fiche sans billet, alors il ne reçoit pas le lien de participation.
- [ ] CA-17. Étant donné une organisation sans plan, quand elle crée un événement privé, alors c'est permis : aucun plan n'est exigé tant que Q-ECA-06-2 n'a pas de réponse.

**Points pour l'architecte** : lecture du jeton par l'équipe (stockage récupérable ou régénération seule) ; preuve d'accès à la commande ; événement de domaine de retrait (ex. `events.event_unlisted`) pour vider le cache de l'accueil.
**Points pour l'auditeur** : l'affiche est servie par le stockage public sous un nom aléatoire ; acceptable ou à servir par une route contrôlée ?
**Risque** : aucun outil ne permet aujourd'hui de signaler ou de suspendre un événement. Un événement privé échappe en plus au regard public. Voir E5 au §9.
**Hors périmètre** : liste d'invités, réponses (RSVP), invitations nominatives, organisateur particulier, pass ou Premium, événement opérationnel interne (EVT-003).
**Questions ouvertes** : Q-ECA-06-1, 2, 3, 12.

---

### ECA-06-S7 — Corbeille des événements

En tant qu'organisateur, je veux supprimer un événement créé par erreur et pouvoir le récupérer, afin de garder un espace propre sans perte.

Réf. : CDC §3.16 ; règles 8, 11, 12 ; lot 2.
Applications : `events` (champ, migration, services, routes, commande de purge, `EventsSettings`), `backend/cron/crontab`, front (`EventActions.tsx`, `EventsManage.tsx`).
Taille : M. Dépend de : S3.

**Règles métier**

- La mise en corbeille est distincte du statut. La restauration rend l'état d'avant.
- Refus dès qu'une commande ou un billet existe, **quel que soit son état**. Raisons : le CDC l'interdit pour les billets vendus ; un paiement peut être confirmé après l'expiration d'une commande ; l'historique doit rester. L'écran propose alors l'annulation.
- Droits : mêmes rôles que l'annulation (`event.delete` = propriétaire, administrateur, éditeur).
- Purge automatique après un délai réglable. Valeur initiale : 30 jours (CDC §3.16).

**Critères d'acceptation**

- [ ] CA-1. Étant donné un brouillon ou un événement publié sans commande, quand un éditeur le met en corbeille, alors il disparaît de toutes les sorties publiques (mêmes sorties qu'en S6 CA-1 et CA-2) et de la liste de gestion, et figure dans la corbeille avec sa date de purge.
- [ ] CA-2. Étant donné un événement avec une commande, quel que soit son état (en attente, confirmée, annulée, expirée), ou avec un billet gratuit, quand on le met en corbeille, alors la réponse est 409 `event_has_orders` et rien ne change.
- [ ] CA-3. Étant donné une mise en corbeille et une commande simultanées, quand les deux s'exécutent, alors soit la commande existe et l'événement n'est pas en corbeille, soit l'inverse. Jamais les deux.
- [ ] CA-4. Étant donné un événement en corbeille, quand on tente de commander, modifier, publier, reporter, annuler, scanner ou désigner un contrôleur, alors chaque appel répond 404.
- [ ] CA-5. Étant donné un événement publié en corbeille, quand on le restaure, alors il redevient publié si la personne a aussi `event.publish` et si l'événement n'est pas terminé. Sans `event.publish` (par exemple, blocage de publication), la réponse est 403. Si l'événement est terminé, elle est 409 `event_ended`. Dans les deux cas, il reste en corbeille.
- [ ] CA-6. Étant donné un brouillon en corbeille, quand on le restaure, alors il redevient brouillon, avec ses types de billets.
- [ ] CA-7. Étant donné un événement en corbeille **jamais publié**, quand on demande la suppression définitive avec confirmation, alors l'événement, ses types de billets, ses désignations et son affiche sont supprimés, et les lignes d'`AuditLog` restent. S'il a déjà été publié une fois (`published_at` renseigné, quel que soit son statut actuel), la réponse est 409 `event_was_published` : il reste en corbeille et la purge l'efface après le délai (décision du chef de projet après audit : un organisateur ne doit pas pouvoir effacer aussitôt les preuves d'une fraude).
- [ ] CA-8. Étant donné un délai réglé à 30 jours, quand la commande de purge passe, alors un événement en corbeille depuis 31 jours est supprimé, celui de 29 jours reste. Un second passage n'a aucun effet.
- [ ] CA-9. Étant donné le délai modifié au back-office, quand la purge passe, alors la nouvelle valeur s'applique.
- [ ] CA-10. Étant donné un membre désigné (S4) ou un analyste, quand il tente de mettre en corbeille, alors la réponse est un refus.
- [ ] CA-11. Étant donné chaque action, quand elle réussit, alors `AuditLog` contient `EVENT_TRASHED`, `EVENT_RESTORED`, `EVENT_DELETED` ou `EVENT_PURGED`.
- [ ] CA-12. Étant donné un événement publié puis mis en corbeille avant l'envoi de sa publication Facebook, quand l'envoi passe, alors rien n'est publié.

**Cas limites** : événement déjà annulé sans commande (corbeille permise, restauré comme annulé) ; brouillon dont la date est passée pendant le séjour en corbeille (restauré comme brouillon, non publiable sans nouvelle date).
**Hors périmètre** : corbeille des autres modules ; promotion active sur un événement en corbeille (à traiter par ECA-08).
**Questions ouvertes** : Q-ECA-06-10, non bloquante (le défaut est le plus strict).

---

### ECA-06-S8a — Contrôle hors ligne : pack et synchronisation (API)

En tant que contrôleur, je veux préparer l'appareil avant l'événement et envoyer mes scans au retour du réseau, afin de contrôler les entrées sans connexion.

Réf. : CDC §3.10 ; EVT-006, doc08 §15, doc10 NET-07 et EVT-03, doc13 (CheckIn), doc12 LEG-EVT-06 ; règles 8, 10, 12 ; lot 2.
Applications : `events` (table des scans, migration, deux routes, réglages).
Taille : L. Dépend de : S3 ; S4 de préférence (l'accès suit la désignation).

**Règles métier — pack**

- Un billet valide = un condensat du jeton de son QR et le type de billet. Rien d'autre.
- Jamais dans le pack : nom, compte, téléphone, e-mail, code court, jeton en clair, secret de signature, montant.
- Un pack volé ne permet donc pas de fabriquer un QR.
- Il contient aussi l'événement, l'heure d'ouverture du contrôle, l'heure de production et une échéance.
- Il n'est produit que dans une fenêtre réglable avant l'événement.

**Règles métier — synchronisation**

- Le serveur reste seul juge. Un scan hors ligne est une **demande d'entrée** jusqu'à sa synchronisation.
- Chaque scan porte un identifiant unique créé par l'appareil. Le renvoi du même scan n'a aucun effet nouveau.
- L'appareil envoie le jeton lu, qui prouve la lecture du QR. Un condensat seul ne suffit pas, puisqu'il est dans le pack.
- Deux heures sont gardées : celle de l'appareil, non fiable, et celle de la réception.
- Un billet n'a jamais deux entrées. Le second scan devient un **conflit**, visible par l'organisateur.

**Critères d'acceptation**

- [ ] CA-1. Étant donné un événement avec des billets VALID, USED et CANCELLED, quand un contrôleur autorisé télécharge le pack, alors il contient les VALID, et les USED marqués comme tels ; les CANCELLED en sont absents.
- [ ] CA-2. Étant donné ce pack, quand on y cherche un nom, un identifiant de compte, un numéro, une adresse, un code `TKT-`, un jeton `CPT1.` ou un montant, alors on ne trouve rien (test sur le corps complet de la réponse).
- [ ] CA-3. Étant donné une valeur prise dans le pack, quand on l'envoie comme billet au contrôle ou à la synchronisation, alors elle est refusée.
- [ ] CA-4. Étant donné une personne non autorisée, ou désignée sur un autre événement, quand elle demande le pack, alors la réponse est 404.
- [ ] CA-5. Étant donné une demande avant la fenêtre réglée, ou pour un événement annulé ou terminé, quand on la traite, alors elle est refusée avec un code propre à chaque cas.
- [ ] CA-6. Étant donné un téléchargement, quand il réussit, alors `AuditLog` contient `EVENT_CHECKIN_PACK_DOWNLOADED` avec l'acteur et le nombre de billets. La réponse porte `private, no-store`.
- [ ] CA-7. Étant donné 100 puis 1 000 billets, quand on produit le pack, alors le nombre de requêtes SQL est identique.
- [ ] CA-8. Étant donné un lot de scans, quand on le synchronise, alors chaque scan a son résultat : accepté, déjà utilisé, annulé, non reconnu, hors fenêtre. Un scan refusé n'empêche pas les autres.
- [ ] CA-9. Étant donné un même lot envoyé deux fois, quand on compare, alors les résultats sont identiques, et aucune entrée ni ligne de scan n'est ajoutée.
- [ ] CA-10. Étant donné deux appareils hors ligne qui ont scanné le même billet, quand ils se synchronisent, même en même temps, alors une seule entrée existe, le second scan est en conflit, et l'organisateur voit les deux scans avec leurs heures et leurs contrôleurs.
- [ ] CA-11. Étant donné un billet scanné en ligne puis reçu dans un lot hors ligne, quand on synchronise, alors il est en conflit et l'entrée d'origine est inchangée.
- [ ] CA-12. Étant donné un billet annulé après le téléchargement du pack, quand son scan est synchronisé, alors le résultat est « annulé », le billet reste CANCELLED et l'écart est visible par l'organisateur.
- [ ] CA-13. Étant donné une heure d'appareil dans le futur, ou antérieure à la production du pack, quand on synchronise, alors l'heure retenue est celle de la réception et le scan est marqué « heure incertaine ».
- [ ] CA-14. Étant donné un contrôleur révoqué avant la synchronisation, quand il envoie son lot, alors il est refusé, aucun billet ne change et la tentative est journalisée.
- [ ] CA-15. Étant donné un lot plus grand que la taille maximale réglée, quand on l'envoie, alors la réponse est 400 et rien n'est enregistré.
- [ ] CA-16. Étant donné la livraison, quand on relance les tests existants de `check_in()` et `verify_ticket()`, alors ils passent sans changement, et un scan en ligne alimente la même table de scans.
- [ ] CA-17. Étant donné le bilan de l'événement, quand des conflits existent, alors leur nombre est affiché à part et n'entre pas dans le taux de présence.

**Points pour l'architecte** : l'interrupteur `ticketing` (`platform_core/features.py`) couvre toute route sous `events/manage/<id>/check-in/` ; couper la vente bloquerait la synchronisation de scans déjà faits. Prévoir une route hors de ce motif, ou une demande à dev-A.
**Hors périmètre** : correction manuelle d'une entrée, contrôle par code court, chiffrement matériel de l'appareil.
**Questions ouvertes** : Q-ECA-06-9 (mise en service), Q-ECA-06-11 (durée de conservation des scans).

---

### ECA-06-S8b — Contrôle hors ligne : écran et stockage sur l'appareil

En tant que contrôleur, je veux un écran qui dit clairement ce qui est confirmé et ce qui attend, afin de ne pas faire entrer deux fois la même personne.

Réf. : CDC §3.10, §4.4 ; doc10 NET-07 ; règle 10 ; lot 2.
Applications : front (`EventCheckIn.tsx`, `CheckInScanner.tsx`, `lib/events.ts`, nouveau module de stockage local, `lib/cache-rules.ts` inchangé, `AuthContext`, `fr-events.ts`).
Taille : L. Dépend de : contrat de S8a figé.

**Règles métier**

- Le téléchargement est une action explicite de la personne, avec réseau.
- Le pack et les scans sont dans une base locale de l'appareil, propre au compte et à l'événement. Le cache du service worker n'est pas utilisé.
- Seul le contrôle d'entrée a une file d'attente. Aucune autre action n'est différée.
- La connexion au serveur reste prioritaire : si le réseau répond, le scan passe par la route actuelle.

**Critères d'acceptation**

- [ ] CA-1. Étant donné un contrôleur en ligne, quand il choisit « Préparer le contrôle hors ligne », alors l'écran affiche le nombre de billets et l'heure de téléchargement, et propose « Actualiser ».
- [ ] CA-2. Étant donné un pack présent et le réseau coupé, quand on recharge la page de contrôle, alors elle s'ouvre et permet de scanner.
- [ ] CA-3. Étant donné le réseau coupé et aucun pack, quand on ouvre la page, alors l'écran dit que le contrôle est impossible sans préparation. Aucun billet n'est accepté.
- [ ] CA-4. Étant donné un billet du pack scanné hors ligne, quand il est reconnu, alors l'écran affiche « Accepté hors ligne, à synchroniser », avec un texte et une icône différents d'une entrée confirmée (pas seulement une couleur).
- [ ] CA-5. Étant donné le même billet scanné une seconde fois sur l'appareil, même après un rechargement, quand on le lit, alors l'écran affiche « Déjà scanné sur cet appareil » avec l'heure, et aucun second scan n'est ajouté.
- [ ] CA-6. Étant donné un billet absent du pack, quand on le scanne hors ligne, alors l'écran affiche « Non reconnu hors ligne » et précise qu'il a pu être acheté après le téléchargement. Il n'est pas accepté.
- [ ] CA-7. Étant donné des scans en attente, quand le réseau revient et que la page est ouverte, alors l'envoi part seul. Un bouton « Synchroniser » existe aussi. Le nombre en attente est toujours visible.
- [ ] CA-8. Étant donné une coupure pendant l'envoi, quand on renvoie, alors aucun scan n'est perdu ni compté deux fois.
- [ ] CA-9. Étant donné un résultat en conflit, annulé ou non reconnu, quand la synchronisation finit, alors l'écran le liste jusqu'à ce que la personne l'ait vu.
- [ ] CA-10. Étant donné des scans non synchronisés, quand la personne se déconnecte ou change de compte, alors un avertissement donne leur nombre et demande confirmation.
- [ ] CA-11. Étant donné une déconnexion confirmée, un changement de compte ou l'échéance du pack avec tous les scans synchronisés, quand on inspecte la base locale, alors le pack et les scans n'y sont plus.
- [ ] CA-12. Étant donné une session expirée hors ligne, quand le réseau revient, alors la personne se reconnecte avec le même compte et ses scans en attente sont envoyés. Un autre compte ne les voit pas et ne peut pas les envoyer.
- [ ] CA-13. Étant donné un pack dont l'échéance est passée, quand on scanne hors ligne, alors le scan est refusé et l'écran demande une actualisation.
- [ ] CA-14. Étant donné le stockage local refusé ou plein, quand on prépare le contrôle, alors l'écran l'indique et le mode hors ligne n'est pas annoncé comme prêt.
- [ ] CA-15. Étant donné le service worker, quand on inspecte ses caches après un contrôle, alors aucune réponse `events/(orders|tickets|manage)` n'y figure.
- [ ] CA-16. Étant donné la première ouverture du mode, quand l'écran s'affiche, alors il explique la limite : deux appareils hors ligne ne se voient pas ; utiliser un appareil par porte ou par type de billet.

**Limite connue** : `CheckInScanner.tsx` n'utilise la caméra que si le navigateur a `BarcodeDetector`. Safari iOS et Firefox ne l'ont pas. Sans lecteur de repli, S8b n'a pas d'intérêt sur iPhone. Voir E1 au §9 : à traiter **avant** S8b.
**Hors périmètre** : échange direct entre appareils, envoi en arrière-plan page fermée, application native.
**Questions ouvertes** : Q-ECA-06-9 et 11.

---

## 5. États : ce qui reste indépendant (règle 8)

| Objet | États | Ce qu'ECA-06 ajoute |
|---|---|---|
| Événement | DRAFT, PUBLISHED, POSTPONED, CANCELLED | Rien. Visibilité, mode et corbeille sont des champs à part |
| Commande | PENDING_PAYMENT, CONFIRMED, CANCELLED, EXPIRED | Rien |
| Billet | VALID, USED, CANCELLED | Rien. « En attente de synchronisation » n'est **pas** un état du billet |
| Scan (nouveau, S8a) | accepté, conflit, annulé, non reconnu, hors fenêtre | Objet propre, jamais modifié après écriture |
| Désignation (nouveau, S4) | active, révoquée | Objet propre |

---

## 6. Ordre, parallélisme et conflits de fichiers

**Contrainte principale.** S1, S4, S5, S6, S7 et S8a modifient toutes `events/models.py`, `services.py`, `views.py` et ajoutent une migration. Il faut donc **une seule de ces stories à la fois côté backend**. ECA-17 passe avant. ECA-05 touche les mêmes fichiers : l'insérer entre deux stories, jamais en même temps.

| Vague | Développement | En parallèle, sans fichier commun |
|---|---|---|
| 1 | S3 (`identity/capabilities.py`, constantes d'`events`, `lib/events.ts`) | Composant `WeekCalendar.tsx` de S2 (fichier neuf) ; cadrage architecte et designer de S4 et S6 |
| 2 | S1 backend, puis S1 front | S2 backend **après** S1 backend (mêmes `views.py` et `services.py`) ; ADR du contrôle hors ligne |
| 3 | S7 (petite, stricte, sans question) | Écran « Mes contrôles » de S4 (fichier neuf), une fois son contrat figé |
| 4 | S4 | Spécification d'écran de S5 et S8b |
| 5 | S5, puis S6 | S8b sur contrat figé et données simulées (module de stockage local, fichiers neufs) |
| 6 | S8a, puis intégration de S8b | Tests de recette |

Notes :

- S1, S5 et S6 modifient `EventForm.tsx` : jamais en parallèle.
- S2 et S1 modifient `Events.tsx` : S1 front d'abord, ou un seul développeur pour les deux.
- S7 avant S6 : le filtre de corbeille passe par les deux mêmes fonctions que la visibilité. Les tests « absent de toutes les sorties publiques » écrits en S7 servent ensuite à S6.
- Si une seule chose doit être avancée pour un événement réel, prendre S3 puis S4.

**Demandes à écrire à dev-A dans `docs/suivi/message.md`**

| Module | Demande | Story |
|---|---|---|
| `platform_core/catalog.py` | Déclarer un événement de domaine de retrait (ex. `events.event_unlisted`) | S6, S7 |
| `home/events.py` | L'écouter pour vider le bloc des événements | S6, S7 |
| `platform_core/features.py` | Ne pas bloquer le contrôle ni la synchronisation quand la **vente** est coupée | S8a |
| `common/seed_demo` | Donner une catégorie aux événements de démonstration | S1 |
| `common/tests.py` (`EXPECTED_PUBLIC`) | Ajouter `events/categories/` et la route par lien privé | S1, S6 |
| ECA-08 (`payments`) | Refuser la promotion d'un événement privé, en corbeille ou annulé ; `events` expose la fonction de lecture | S6, S7 |
| Accueil | Prévenir du nouveau champ `category` et du mode « en ligne » dans les cartes | S1, S5 |

---

## 7. Journalisation (règle 12)

| Code | Story | Ne doit jamais contenir |
|---|---|---|
| Création, modification, désactivation d'une catégorie | S1 | — |
| `EVENT_STAFF_ASSIGNED`, `EVENT_STAFF_REVOKED` | S4 | téléphone, e-mail |
| `EVENT_UPDATED` (existant, noms de champs) | S5 | valeur du lien |
| `EVENT_VISIBILITY_CHANGED`, `EVENT_LINK_REGENERATED` | S6 | jeton d'accès |
| `EVENT_TRASHED`, `EVENT_RESTORED`, `EVENT_DELETED`, `EVENT_PURGED` | S7 | — |
| `EVENT_CHECKIN_PACK_DOWNLOADED`, `EVENT_CHECKIN_SYNCED`, `TICKET_SCAN_CONFLICT` | S8a | jeton de billet, condensat |

---

## 8. Questions au client

Aucune réponse n'est supposée. Les recommandations sont celles de l'analyste.

| ID | Question | Recommandation | Effet si pas de réponse |
|---|---|---|---|
| Q-ECA-06-1 | « Privé » signifie-t-il accessible par lien (CDC) ou sur invitation avec liste d'invités (EVT-002, doc06, LEG-EVT-05) ? | Lien en V1. Invitations dans une évolution, après avis juridique sur la liste d'invités | S6 livrée par lien. Rien à refaire si les invitations s'ajoutent |
| Q-ECA-06-2 | Un particulier peut-il créer un événement privé, avec un pass ou l'offre Premium (doc05 Q28) ? EVT-002 n'est pas dans le périmètre du CDC | Hors V1. Organisations et prestataires seulement | S6 livrée sans pass ni prix |
| Q-ECA-06-3 | Pour un événement privé, qui voit l'adresse exacte : tout porteur du lien, ou les titulaires de billet ? | Titulaires et équipe seulement (règle 10) | Défaut strict appliqué |
| Q-ECA-06-4 | Événement en ligne « gratuit libre », sans inscription : qui voit le lien ? | Exiger une inscription gratuite | Publication refusée sans type de billet (S5 CA-7) |
| Q-ECA-06-5 | Un événement en ligne garde-t-il une ville ? Figure-t-il au calendrier de cette ville ? | Oui, ville de rattachement de l'organisateur | Défaut appliqué |
| Q-ECA-06-6 | Après des ventes, l'organisateur peut-il passer du présentiel au en ligne, ou changer de lieu ? Le participant a-t-il droit au remboursement (LEG-EVT-02) ? | Avis juridique nécessaire | Mode figé après publication. Le lieu reste modifiable comme aujourd'hui (voir E2) |
| Q-ECA-06-7 | Quelle liste initiale de catégories : exemples du CDC ou familles de doc03 ? | Familles de doc03, avec les exemples du CDC en description | Semis doc03, modifiable au back-office |
| Q-ECA-06-8 | Un contrôleur peut-il être extérieur à l'organisation (bénévole, prestataire de sécurité) ? Un prestataire seul peut-il désigner quelqu'un ? | Membres actifs seulement en V1. Un bénévole est invité comme membre | S4 livrée ainsi |
| Q-ECA-06-9 | Deux appareils hors ligne peuvent accepter le même billet. L'écart n'est vu qu'à la synchronisation. Ce risque est-il accepté ? | Oui, avec conflits listés et consigne « un appareil par porte » | S8 peut être développée ; **ne pas la mettre en service** sans accord |
| Q-ECA-06-10 | Un billet gratuit, ou une commande annulée ou expirée, empêche-t-il la suppression (CDC : « billets vendus ») ? | Oui : toute commande empêche la suppression | Défaut strict appliqué |
| Q-ECA-06-11 | Combien de temps garder les scans (qui est entré, quand) et les événements terminés ou annulés (LEG-PRV-05, LEG-MOD-06, LEG-EVT-06) ? | Aucune : décision juridique | Pas de purge automatique des scans côté serveur ; à régler avant la production |
| Q-ECA-06-12 | Un événement déjà public peut-il devenir privé ? | Oui, avec avertissement. L'inverse est refusé après publication | Défaut appliqué |
| Q-ECA-06-13 | Le contrôle des billets déjà vendus doit-il continuer si la vente de billets est coupée, ou si l'organisation est en fermeture ou suspendue ? Aujourd'hui, il est bloqué dans ces trois cas | Oui pour la vente coupée et la fermeture : le titulaire a droit à son entrée. Suspension : à trancher | Comportement actuel conservé |

---

## 9. Écarts voisins, hors ECA-06

À inscrire au backlog si le chef de projet le confirme.

| N° | Constat | Source | Avis |
|---|---|---|---|
| E1 | Lecture du QR par caméra absente sur Safari iOS et Firefox ; saisie manuelle du jeton seulement | CDC §3.10 et §4.4 ; `CheckInScanner.tsx` | **À traiter avant S8b.** Ajoute une petite bibliothèque front |
| E2 | Changer le nom du lieu, l'adresse ou la commune après la vente ne prévient pas les titulaires | `update_event()` ; LEG-EVT-02 | Notification simple, sans attendre la réponse sur le remboursement |
| E3 | Le code court imprimé vérifie un billet mais ne valide pas une entrée | doc02 (« recherche manuelle contrôlée si QR illisible ») ; `check_in()` | À décider avec l'auditeur |
| E4 | Pas de capacité globale d'événement, seulement une quantité par type de billet | CDC §3.10 (« capacité ») | Story courte à créer |
| E5 | Un événement ne peut être ni signalé, ni suspendu par le staff | `moderation/services.py` (cibles : annonce, compte, avis, message) | À créer avec dev-A, de préférence avant la mise en service de S6 |
| E6 | Les abonnés d'un profil ne sont pas prévenus d'un nouvel événement | CDC §3.7 | Si créée : exclure les événements privés |
| E7 | Un seul fuseau, `Africa/Kinshasa`, pour toutes les villes. L'est de la RDC (Lubumbashi, Goma…) a une heure d'avance | `settings.py` (`TIME_ZONE`), `common/utils.py` (`day_bounds`) | Sans effet si l'offre reste à Kinshasa. À traiter avant d'ouvrir une ville de l'est |
| E8 | Le contrôleur désigné n'est pas prévenu du report ni de l'annulation de l'événement | S4 ; `docs/specs/ECA-06-S4-ecrans-controle.md` §2.4 et §8 | En V1, l'écran rappelle à l'organisateur de le prévenir. Notification à créer dans une story à part, si le client la demande |

---

## 10. Modifications proposées du CDC (texte, non appliquées)

À appliquer seulement après accord de l'utilisateur, et du client pour les points en question.

**§3.10, visibilité** (après Q-ECA-06-1, 3 et 12)

```diff
- - Visibilité : public (dans le calendrier) ou privé (accessible par lien, non indexé).
+ - Visibilité : public (dans le calendrier) ou privé. Un événement privé est accessible par un lien secret
+   que l'organisateur peut régénérer. Il n'apparaît ni dans les listes, la recherche, le calendrier, l'accueil,
+   ni dans les aperçus de partage. Il ne peut pas être promu. Son adresse exacte est réservée aux titulaires de billet.
```

**§3.10, lien en ligne** (après Q-ECA-06-4 et 5)

```diff
+ - Le lien d'un événement en ligne n'est montré qu'à l'organisateur et aux personnes inscrites (billet valide).
+   Un événement en ligne garde une ville de rattachement.
```

**§3.10, contrôle des entrées** (après Q-ECA-06-8 et 9)

```diff
- - Les membres désignés par l'organisateur scannent les QR codes avec la caméra du téléphone, depuis l'application.
+ - Les propriétaires, administrateurs et éditeurs, ainsi que les membres désignés pour un événement précis,
+   scannent les QR codes avec la caméra du téléphone, depuis l'application. La désignation n'ouvre aucun autre droit.
- - Mode réseau faible : la liste des billets valides est téléchargée avant l'événement, les scans sont synchronisés au retour du réseau.
+ - Mode réseau faible : la liste des billets valides, sans donnée personnelle, est téléchargée avant l'événement ;
+   les scans sont synchronisés au retour du réseau. Un billet scanné sur deux appareils hors ligne ne donne
+   qu'une entrée ; le second scan est signalé à l'organisateur.
```

**§3.16, corbeille** (après Q-ECA-06-10)

```diff
- - Exceptions : un événement avec billets vendus, une campagne avec dons […] ne peuvent pas être supprimés, seulement annulés ; […]
+ - Exceptions : un événement avec au moins une commande de billet, même gratuite, annulée ou expirée,
+   une campagne avec dons […] ne peuvent pas être supprimés, seulement annulés ; […]
```
