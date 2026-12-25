# ECA-09 — Emplois : questions de présélection et capacité « recruteur » propre

Statut : analyse (aucun code). Date : 24/12/2026. Auteur : analyste-fonctionnel.
Réf. : BACKLOG ECA-09 ; CDC v1.2 §3.1, §3.13, §3.16, §4.2 ; dossier client doc01 (JOB-001, 003, 004), doc02 (UF-13), doc06 §5, §6, §10, §17, §22, doc07 §17 et §18, doc10 (AUTH-01, JOB-01, 04, 08, 09), doc12 §10 et §29 (LEG-JOB-02, 03, 09, LEG-AC-19), doc13 §14 (Application, ApplicationSnapshot), réponses Q21 et Q23, guide des écrans 16 à 18 ; règles verrouillées 2, 8, 10, 11, 12.

Méthode : lecture du code et des documents. Aucun test n'a été lancé pour cette analyse. Les noms de routes, de champs, de capacités et de codes d'erreur sont des **propositions** : le chef de projet les fige avant de paralléliser.

---

## 1. Résumé

| ID | Titre | Taille | Dépend de | Bloquée par une réponse ? | Architecte | Designer | Auditeur |
|---|---|---|---|---|---|---|---|
| ECA-09-S1 | Capacités `job.*` propres | Petite | ECA-06-S3 fusionnée | Non | Avis court | Non | **Oui** |
| ECA-09-S2 | Définir les questions d'une offre | Moyenne | S1 | Développement : non. **Mise en service** : Q-ECA-09-1 | **Oui** (plan commun S2 et S3) | **Oui** | Non |
| ECA-09-S3 | Répondre aux questions en postulant | Grande | S2 | Développement : non. **Mise en service** : Q-ECA-09-2 et 3 | **Oui** | **Oui** | **Oui** |
| ECA-09-S4 | Lire les réponses côté recruteur | Petite | S3 | Même réserve que S3 | Non | Oui, léger | **Oui** |
| ECA-09-S5 | Durée de conservation et effacement des candidatures | Moyenne | S3 | Développement : non. **Valeur du délai** : Q-ECA-09-2 | Avis court | Non | **Oui** |
| ECA-09-S6 | Recruteurs désignés, par offre | Moyenne | S1 ; S4 de préférence | Non | **Oui** | **Oui** | **Oui** |

Ordre conseillé : **S1 → S2 → S3 → S4 → S5 → S6** (détail au §8).

- Aucune story n'attend le client pour démarrer.
- S2, S3 et S4 se livrent séparément grâce à un interrupteur du back-office, `screening_questions_enabled`, **fermé par défaut**. En production, il s'ouvre quand S4 et S5 sont livrées et que Q-ECA-09-1, 2 et 3 ont une réponse.
- S1 et S6 ne dépendent pas des questions de présélection. S6 peut passer juste après S1 si le client préfère déléguer d'abord.

---

## 2. État actuel et écart réel

| Sujet | Ce qui existe | Ce que demandent le CDC et le dossier | Écart |
|---|---|---|---|
| Questions de présélection | Rien : ni modèle, ni champ d'API, ni écran | CDC §3.13 : candidature avec « réponses aux questions de présélection ». JOB-003, UF-13 étape 2, écran 17 | **Total** (S2, S3, S4) |
| Capacités | `jobs/services.py`, l. 26 à 30 : `offer.view_internal`, `offer.publish`, `offer.edit` pour les offres ; `contact.manage_channels` pour les candidatures, les CV et les statuts. Même emprunt dans `OrganizationPage.tsx`, `OrganizationJobs.tsx`, `OrganizationJobApplications.tsx` | JOB-001 et JOB-004 : « permission recrutement ». doc06 §5 : PERM-JOB-PUBLISH, PERM-REC-CANDIDATE-VIEW, PERM-REC-PIPELINE-MANAGE | Pas de capacité propre (S1) |
| Qui traite les candidatures | Propriétaire et administrateur, sur toutes les offres | doc06 §6 et §10 : recruteur, « jobs assignés ». doc10 JOB-04. Q21 : périmètre par module ou par objet | On ne peut pas confier un recrutement sans nommer un administrateur (S6) |
| Conservation | Aucune purge. Le retrait efface CV et message. La suppression du compte efface tout | Règle 10, LEG-JOB-03, LEG-JOB-09 (« TBD ») | Conservation sans limite, même après la mise en corbeille de l'offre (S5) |
| Suivi, statuts | Cinq statuts, vus par le candidat, changement journalisé | CDC §3.13 | Aucun |
| Rejet automatique | Aucun | CDC §3.13 : « aucun rejet automatique » | Aucun : à préserver |

**Conséquence de l'emprunt.** La capacité qui règle les moyens de contact d'une organisation ouvre aussi les CV. Les deux droits ne peuvent pas évoluer séparément.

Points déjà en place, à **ne pas régresser** :

- CV en stockage privé, nom de fichier choisi par le serveur, téléchargement journalisé (`JOB_CV_DOWNLOADED`).
- Même réponse 404 pour toute personne non autorisée sur une candidature.
- Le recruteur voit le nom du candidat, jamais son téléphone ni son e-mail.
- Le back-office ne montre ni CV, ni message, ni identité du candidat (`jobs/admin.py`).
- Aucune réponse de l'espace candidat ou recruteur n'est mise en cache (`private, no-store`, `lib/cache-rules.ts`, `gcTime: 0`).
- Postuler verrouille l'offre (`lock_row`) : deux envois simultanés ne donnent qu'une candidature.

---

## 3. Conformité

| Règle ou source | Constat | Conséquence |
|---|---|---|
| Règle 1 : compte unique | « Recruteur » et « candidat » sont des relations, pas des types de compte (doc06 §3) | S6 : désignation d'un membre, aucun nouveau compte |
| Règle 2 : permission ≠ plan | Aucun plan n'est lu dans `jobs` | S1 et S6 : test sans plan et avec le plan le plus élevé |
| Règle 4 et JOB-004 : pas de verdict | Aucun score ni classement de candidats | S3 et S4 : pas de réponse attendue, de question éliminatoire, de note, ni de tri par réponse |
| Règle 8 : états indépendants | Statuts d'offre et de candidature distincts | Aucun nouveau statut |
| Règle 10 : données par finalité | Les réponses sont de nouvelles données personnelles | §4, S3 à S6. LEG-AC-19 : toute nouvelle collecte sensible impose une revue |
| Règle 11 : configurable | `JobSettings` existe | §5 |
| Règle 12 : journal | Offres, statuts et CV journalisés | §6 |
| Périmètre CDC §1.4, §3.13 | JOB-001, 003, 004 retenus. JOB-002 et JOB-005 à 009 hors V1 | Comparaison des candidats, entretiens, références, emploi domestique : hors ECA-09 |

### Contradictions relevées (non tranchées)

- **C1 — Accès des administrateurs.** Code et contrat DEMO-E : propriétaire et administrateur lisent toutes les candidatures. doc06 §6 : « Owner / Org Admin : pas automatiquement toutes données sensibles ». doc06 §17 : CV complet pour les « recruiters assignés ». Le CDC dit seulement « membres autorisés ». Voir Q-ECA-09-5.
- **C2 — Périmètre du recruteur.** doc06 §10 et doc10 JOB-04 : « jobs assignés ». Q21 (verrouillée) cite en exemple un « recrutement à l'échelle organisation ». Les deux périmètres peuvent coexister, mais rien ne dit lequel livrer en premier. Voir Q-ECA-09-4.
- **C3 — Rôle « recruteur ».** doc06 §6 en fait un rôle. CDC §3.1 liste quatre rôles, sans recruteur. ADR 0010 : une personne n'a qu'un rôle par organisation. Un rôle « recruteur » empêcherait un éditeur de recruter. Voir les options de S6.
- **C4 — Corbeille et historique.** CDC §3.16 : un emploi en corbeille est purgé après 30 jours, sans exception pour les candidatures. doc02 UF-13 étape 7 : « historique conservé » ; doc13 : « candidature historique ». Le code ne fait ni l'un ni l'autre complètement : l'offre et les CV restent sans limite, et l'organisation ne peut plus les lire. Voir Q-ECA-09-2 et E1.
- **C5 — Coordonnées du candidat.** doc06 §10 : le recruteur voit le contact du candidat pour la « finalité recrutement ». Code, contrat DEMO-E et texte affiché au candidat : jamais. Voir Q-ECA-09-7.
- **C6 — Réduire l'exposition.** ADR 0011 §4.2 : réduire l'exposition est toujours permis sous `PUBLICATION_BLOCK`. Dans `jobs`, fermer et supprimer une offre passent par `offer.edit`, que cette mesure bloque. Point déjà ouvert au journal (« à trancher, B2 »). S1 conserve le comportement actuel. Décision du chef de projet : voir E5.
- **C7 — Verrou juridique.** doc12 §29 : données des candidats et politique de non-discrimination sont à régler « avant recruitment public ». L'interrupteur `jobs` est ouvert par défaut (`platform_core/features.py`). À arbitrer par l'utilisateur avant la production, pour tout le module.

---

## 4. Données personnelles des candidats (règle 10)

| Donnée | Finalité | Qui la voit | Qui ne la voit pas | Conservation |
|---|---|---|---|---|
| Nom | Identifier la candidature | Candidat ; propriétaire et administrateur ; recruteur désigné sur l'offre (S6) | Éditeur, analyste, membre ; autres candidats ; public ; back-office | Q-ECA-09-2 |
| Message, CV | Étudier **cette** candidature | Idem | Idem | Idem ; effacés au retrait |
| **Réponses (nouveau)** | Étudier **cette** candidature. Aucun autre usage | Idem | Idem | Idem ; effacées au retrait |
| Consentement : date et version du texte | Preuve | Back-office (déjà le cas) | Organisation | Suit la candidature |
| Questions de l'offre | Information du candidat | Public (Q-ECA-09-9) | — | Suit l'offre |

Règles communes à toutes les stories :

1. **Minimisation.** Une question ne sert pas à obtenir un numéro, un e-mail, une adresse exacte ou une pièce d'identité. La plateforme promet au candidat que ses coordonnées ne sont pas transmises.
2. **Pas de question discriminatoire** (LEG-JOB-02, écran 16 : « pas de discrimination par critères protégés »). La liste légale des critères en RDC n'est dans aucune source : Q-ECA-09-1. Ne pas l'inventer.
3. **Décision humaine.** Aucune source ne demande un tri automatique. Le CDC §3.13 l'interdit (« aucun rejet automatique »), comme JOB-004 (« pas de verdict autonome ») et doc10 JOB-09. Une réponse ne change jamais un statut, un ordre d'affichage ou une visibilité.
4. **Absence ≠ réponse négative.** Une question facultative sans réponse s'affiche « Non renseigné » (UF-13 : « Non trouvé » n'est pas « ne possède pas »).
5. **Jamais ailleurs.** Aucune réponse dans l'`AuditLog`, l'outbox, les notifications, les journaux du serveur, les publications sociales ou le cache du navigateur.

---

## 5. Réglages du back-office (règle 11)

À ajouter à `JobSettings`. Les valeurs sont **provisoires** : aucune ne vient du client. Les bornes servent à fixer les longueurs en base.

| Réglage proposé | Rôle | Valeur initiale | Bornes | Story |
|---|---|---|---|---|
| `screening_questions_enabled` | Interrupteur des questions | non | — | S2 |
| `screening_max_questions` | Questions par offre | 5 | 1 à 20 | S2 |
| `screening_question_max_length` | Longueur d'une question | 200 | 50 à 500 | S2 |
| `screening_max_options` | Choix par question | 6 | 2 à 20 | S2 |
| `screening_option_max_length` | Longueur d'un choix | 80 | 10 à 200 | S2 |
| `screening_answer_max_length` | Longueur d'une réponse libre | 500 | 50 à 2 000 | S2 (affichée), S3 (contrôlée) |
| `screening_forbidden_terms` | Termes refusés dans une question, un par ligne | liste provisoire, Q-ECA-09-1 | vide = aucun contrôle | S2 |
| `screening_guidance_text` | Rappel affiché à l'organisation | texte provisoire | — | S2 |
| `application_retention_days` | Délai avant effacement du contenu | vide = aucun effacement automatique | 1 et plus | S5 |
| `max_recruiters_per_offer` | Recruteurs désignés par offre | 10 | 1 à 50 | S6 |

- Déjà réglables : taille du CV, longueur du message, texte et version du consentement, plafonds de candidatures et d'offres.
- Les types de question restent dans le code : ils portent un comportement (saisie, contrôle, affichage), pas une règle de marché.
- Baisser une limite ne casse pas l'existant : seul un contenu modifié est revalidé, comme aujourd'hui.
- Seul un superutilisateur peut modifier `JobSettings` aujourd'hui : voir E4.

---

## 6. Journalisation (règle 12)

| Code | Story | Ne doit jamais contenir |
|---|---|---|
| `JOB_OFFER_CREATED`, `JOB_OFFER_UPDATED` (existants) : ajouter le nombre de questions | S2 | — |
| `JOB_SCREENING_TERM_REFUSED` : organisation, terme refusé | S2 | texte de la question |
| `JOB_APPLICATION_STATUS_CHANGED`, `JOB_CV_DOWNLOADED` (existants) : ajouter `via=role` ou `via=recruiter` | S6 | réponse, message, nom |
| `JOB_APPLICATIONS_PURGED` : nombre de lignes, délai appliqué | S5 | identité d'un candidat |
| `JOB_RECRUITER_ASSIGNED`, `JOB_RECRUITER_REVOKED` | S6 | nom, téléphone, e-mail |
| Changement d'un réglage (déjà fait par `SingletonSettingsAdminMixin`) | S2, S5, S6 | — |

---

## 7. Stories

### ECA-09-S1 — Capacités `job.*` propres

En tant qu'organisation, je veux que les droits sur les emplois soient distincts des droits sur les annonces et sur les moyens de contact, afin de pouvoir les confier séparément.

Réf. : CDC §3.13, §4.2 ; JOB-001, JOB-004, doc06 §5 ; ADR 0006 §22 (modèle suivi) ; règle 2 ; lot 2.
Applications : `identity` (`capabilities.py`), `jobs` (constantes `CAP_*`), front (`OrganizationPage.tsx`, `OrganizationJobs.tsx`, `OrganizationJobApplications.tsx`, `lib/role-access.ts` et ses libellés). Sans migration.
Taille : petite. Dépend de : ECA-06-S3, serveur et écrans (mêmes fichiers).

**Règle métier** : comportement **strictement identique**. Seuls les noms changent.

| Nouvelle capacité | Remplace, dans `jobs` | Rôles (inchangés) | Classement (inchangé) |
|---|---|---|---|
| `job.view_internal` | `offer.view_internal` | tous sauf MEMBER | jamais retirée par une mesure ciblée ; permise en CLOSING |
| `job.publish` | `offer.publish` | OWNER, ADMIN, EDITOR | retirée par `PUBLICATION_BLOCK` ; refusée en CLOSING |
| `job.edit` (modifier, fermer, rouvrir, supprimer) | `offer.edit` | OWNER, ADMIN, EDITOR | retirée par `PUBLICATION_BLOCK` ; refusée en CLOSING |
| `job.view_applications` (liste, CV) | `contact.manage_channels` | OWNER, ADMIN | jamais retirée par une mesure ciblée ; refusée en CLOSING |
| `job.manage_applications` (statut) | `contact.manage_channels` | OWNER, ADMIN | idem |

`job.manage_recruiters` arrive avec S6. `contact.manage_channels` reste en place pour les moyens de contact et les appels d'offres.

**Critères d'acceptation**

- [ ] CA-1. Étant donné chaque rôle, un non-membre et un anonyme, chaque action (lister, créer, modifier, fermer, rouvrir, supprimer, lire les candidatures, télécharger un CV, changer un statut) et chaque état de l'organisation (active, dormante, publication bloquée, suspendue, en fermeture, archivée), quand on compare avant et après, alors « autorisé ou refusé », le statut HTTP et le code d'erreur sont identiques. Le test de matrice est écrit et vert **avant** le renommage, puis inchangé.
- [ ] CA-2. Étant donné une organisation sans plan puis avec le plan le plus élevé, quand on calcule les capacités `job.*` de chaque rôle, alors elles sont identiques.
- [ ] CA-3. Étant donné le test de classement des capacités, quand il s'exécute, alors chaque capacité `job.*` est classée.
- [ ] CA-4. Étant donné le code de `jobs` hors tests, quand on y cherche une capacité `offer.` ou `contact.`, alors il n'y en a aucune.
- [ ] CA-5. Étant donné chaque rôle, quand il ouvre l'espace de l'organisation, alors les onglets et les boutons sont les mêmes qu'avant. L'onglet « Appels d'offres » suit toujours `offer.view_internal`.
- [ ] CA-6. Étant donné l'aperçu d'une invitation, quand il s'affiche, alors les capacités `job.*` ont un libellé français dans un thème « Emplois », et aucune n'est comptée dans « et N autres accès ».
- [ ] CA-7. Étant donné le nouveau serveur et l'ancien front en cache, quand un administrateur ouvre les emplois, alors tout fonctionne comme avant.

**États d'erreur** : inchangés (`DENY_PERMISSION`, `DENY_RELATION`, `DENY_RESTRICTION`, `DENY_OBJECT_STATE`, `DENY_SECURITY` ; 404 sur une candidature).
**Point pour l'architecte** : `job.*` entrera d'office dans les contextes personnel et prestataire (`PERSONAL_CAPABILITIES`), alors que `jobs` n'accepte que le contexte organisation. Sans effet sur les droits. À noter dans l'ADR 0006.
**Déploiement** : serveur avant front (ADR 0006 §22.2).
**Hors périmètre** : nouveau rôle, nouvelle attribution, capacités des appels d'offres (E6).
**Questions ouvertes** : aucune.

---

### ECA-09-S2 — Définir les questions d'une offre

En tant qu'organisation, je veux poser quelques questions aux candidats, afin de recevoir des candidatures comparables.
En tant que staff, je veux régler les limites et les termes refusés, afin de les adapter sans livraison de code.

Réf. : CDC §3.13 ; JOB-001, JOB-003, écran 16, LEG-JOB-02 ; règles 10, 11, 12 ; lot 2.
Applications : `jobs` (modèle, migration, services, vues, admin), front (`JobForm.tsx`, `JobDetail.tsx`, `lib/recruitment.ts`, `api/types.ts`, `fr-recruitment.ts`).
Rôles : propriétaire, administrateur, éditeur (`job.publish`, `job.edit`).
Taille : moyenne. Dépend de : S1.

**Règles métier**

- Trois types : **oui / non**, **choix unique**, **réponse libre courte**.
- Chaque question a un texte, un type, un ordre et un caractère obligatoire ou facultatif.
- Il n'existe **aucun** champ « bonne réponse », « éliminatoire » ou « note ».
- Les questions sont facultatives : une offre sans question reste le cas normal.
- Les questions sont **figées dès qu'une candidature existe**, même retirée. Tous les candidats répondent aux mêmes questions. Pour les changer, on publie une nouvelle offre.
- Une question qui contient un terme refusé n'est pas enregistrée.

**Options pour le contrôle des questions discriminatoires**

| Option | Avantage | Limite |
|---|---|---|
| A. Rappel affiché seulement | Aucun faux positif | N'empêche rien |
| **B. Liste de termes refusés, réglable (recommandée)** | Contrôle vérifiable, ajustable sans code | Ne voit pas une question tournée autrement ; faux positifs possibles |
| C. Avertissement, puis revue par la modération | Plus souple | Aucune modération des emplois n'existe (E2) |
| D. Questions choisies dans un catalogue du staff | Le plus sûr | Rigide ; charge pour le staff |

**Critères d'acceptation**

- [ ] CA-1. Étant donné l'interrupteur ouvert, quand un éditeur crée une offre avec trois questions, une de chaque type, alors la fiche de gestion les renvoie dans l'ordre envoyé, avec texte, type, caractère obligatoire et choix.
- [ ] CA-2. Étant donné l'interrupteur fermé, quand on envoie des questions, alors la réponse est 409 `screening_disabled`. Le formulaire n'affiche pas la section. Créer ou modifier une offre sans question fonctionne comme avant.
- [ ] CA-3. Étant donné un maximum réglé à 5, quand on envoie 6 questions, alors la réponse est 400 sur `screening_questions` et rien n'est enregistré. Si le staff passe la limite à 6, le même envoi est accepté sans redémarrage.
- [ ] CA-4. Étant donné un texte vide ou trop long, un type inconnu, un choix unique avec moins de deux choix, deux choix identiques à la casse près, ou des choix sur une question oui / non, quand on enregistre, alors la réponse est 400 et désigne la question en cause.
- [ ] CA-5. Étant donné le terme « grossesse » dans la liste, quand on enregistre une question ou un choix qui contient « Grossesse » ou « GROSSESSE », alors la réponse est 400 et le message cite le terme. La comparaison ignore casse et accents et porte sur des mots entiers. Une ligne `JOB_SCREENING_TERM_REFUSED` est journalisée.
- [ ] CA-6. Étant donné un terme ajouté après coup, quand on modifie un autre champ d'une offre dont une question le contient, alors la modification est acceptée. Quand on modifie cette question, elle est refusée.
- [ ] CA-7. Étant donné une offre avec une candidature, reçue ou retirée, quand on ajoute, modifie, supprime ou réordonne une question, alors la réponse est 409 `screening_questions_locked`. Le formulaire affiche les questions en lecture seule, avec l'explication.
- [ ] CA-8. Étant donné cette même offre, quand on renvoie le formulaire complet avec des questions inchangées et un autre champ modifié, alors la modification est acceptée.
- [ ] CA-9. Étant donné une première candidature et une modification des questions simultanées, quand les deux s'exécutent, alors soit la candidature porte sur les anciennes questions et la modification est refusée, soit la modification passe et la candidature reçoit 409 `application_form_changed` (S3).
- [ ] CA-10. Étant donné un corps avec `expected_answer`, `disqualifying` ou `score`, quand on enregistre, alors aucune de ces clés n'est stockée ni renvoyée.
- [ ] CA-11. Étant donné une offre publiée avec questions, quand un visiteur anonyme lit sa fiche, alors il voit les questions avant de se connecter (Q-ECA-09-9). La **liste** publique ne les contient pas, et son nombre de requêtes SQL ne change pas (`apps.home.tests_perf` compris).
- [ ] CA-12. Étant donné un analyste, un simple membre ou un non-membre, quand il envoie des questions, alors la réponse est un refus, identique à celui d'aujourd'hui sur l'offre.
- [ ] CA-13. Étant donné une question avec des balises HTML, quand elle s'affiche, alors elle apparaît en texte brut.
- [ ] CA-14. Étant donné le formulaire, quand on ajoute des questions, alors le texte de rappel réglé s'affiche, ainsi que le nombre restant. Ajout, suppression et changement d'ordre sont possibles au clavier et à 360 px de large sans défilement horizontal.
- [ ] CA-15. Étant donné une erreur du serveur ou une coupure, quand l'envoi échoue, alors les questions saisies restent à l'écran.
- [ ] CA-16. Étant donné une offre créée avant la livraison, quand on la lit, alors elle a zéro question et rien d'autre ne change.

**Cas limites** : offre fermée puis rouverte (questions toujours figées si une candidature existe) ; interrupteur fermé alors que des offres ont des questions (elles sont masquées et non exigées ; S3 CA-9) ; formulaire hors ligne (envoi désactivé, comme aujourd'hui).
**Hors périmètre** : modèles de questions réutilisables, copie d'une offre, choix multiples, fichiers en réponse, questions conditionnelles, contrôle du texte de l'offre (E2), tests de compétences (JOB-010, après la V1).
**Questions ouvertes** : Q-ECA-09-1, 8, 9.

---

### ECA-09-S3 — Répondre aux questions en postulant

En tant que candidat, je veux répondre aux questions et savoir qui lira mes réponses, afin de postuler en confiance.

Réf. : CDC §3.13 ; JOB-003, UF-13, écran 17, doc13 (ApplicationSnapshot), LEG-JOB-03, LEG-AC-19 ; règles 10, 11 ; lot 2.
Applications : `jobs` (stockage des réponses, migration, `apply`, `withdraw`, sérialiseurs), `common/demo_recruitment.py` (à vérifier), front (`ApplyForm.tsx`, `ApplicationCard.tsx`, `lib/recruitment.ts`, `fr-recruitment.ts`), contrat `DEMO-E-contrat-api.md`.
Rôles : candidat connecté, dans tout contexte (la candidature est toujours personnelle).
Taille : grande. Dépend de : S2.

**Règles métier**

- Postuler reste gratuit et sans plan (LEG-JOB-08, doc10 JOB-01).
- Une question obligatoire sans réponse empêche l'**envoi**. Ce n'est pas un rejet : aucune candidature n'existe encore. Toute réponse valable est acceptée, y compris « Non ».
- La candidature garde le texte de la question tel qu'il a été présenté.
- L'envoi porte la version des questions et celle du consentement affichées. Si l'une a changé, le candidat relit avant d'envoyer.
- Le texte de consentement cite les réponses. C'est donc une **nouvelle version**.
- Le retrait efface les réponses, comme le CV et le message.

**Critères d'acceptation**

- [ ] CA-1. Étant donné une offre avec trois questions, quand le candidat postule avec des réponses valables, alors la réponse est 201, et les réponses sont liées à sa candidature avec le texte de chaque question.
- [ ] CA-2. Étant donné une question obligatoire sans réponse, quand il postule, alors la réponse est 400 et désigne la question. Aucune candidature ni aucun fichier n'est enregistré.
- [ ] CA-3. Étant donné une question facultative sans réponse, quand il postule, alors la candidature est acceptée et la réponse est « non renseignée », jamais « Non ».
- [ ] CA-4. Étant donné des réponses toutes négatives puis toutes positives, quand deux candidats postulent, alors les deux candidatures ont le statut RECEIVED et la même visibilité.
- [ ] CA-5. Étant donné un choix inconnu, une réponse à une question d'une autre offre, deux réponses à la même question, ou une réponse libre trop longue, quand il postule, alors la réponse est 400 sur `answers`.
- [ ] CA-6. Étant donné des questions ou un consentement modifiés depuis l'ouverture du formulaire, y compris depuis une page en cache, quand il postule, alors la réponse est 409 `application_form_changed`. L'écran recharge le formulaire et garde le message et les réponses encore valables.
- [ ] CA-7. Étant donné une candidature acceptée, quand on lit la version de consentement enregistrée, alors c'est celle du texte affiché au candidat.
- [ ] CA-8. Étant donné une offre **sans** question et un ancien front qui n'envoie ni réponses ni versions, quand il postule, alors la candidature est acceptée comme aujourd'hui.
- [ ] CA-9. Étant donné l'interrupteur fermé et une offre qui a des questions, quand il postule, alors les questions ne sont ni affichées ni exigées. Les réponses déjà reçues restent lisibles par les personnes autorisées.
- [ ] CA-10. Étant donné une candidature retirée, quand on lit la base, alors ses réponses n'y sont plus. Le candidat peut postuler de nouveau, avec de nouvelles réponses et un nouveau consentement.
- [ ] CA-11. Étant donné un retrait et un changement de statut simultanés, quand les deux s'exécutent, alors la candidature reste WITHDRAWN et rien n'est restauré (voir E7).
- [ ] CA-12. Étant donné un compte supprimé, quand la purge passe, alors ses réponses sont effacées avec ses candidatures. Un second passage n'a aucun effet.
- [ ] CA-13. Étant donné « Mes candidatures », quand le candidat ouvre une candidature, alors il relit ses réponses. Un autre compte ne les obtient par aucune route.
- [ ] CA-14. Étant donné une candidature, quand on lit l'outbox, l'`AuditLog`, les notifications et le back-office, alors aucun texte de réponse n'y figure (test qui cherche une chaîne témoin).
- [ ] CA-15. Étant donné le formulaire, quand il s'affiche, alors il dit qui lira les réponses et conseille de n'y mettre ni numéro, ni adresse, ni pièce d'identité. Les textes de confidentialité et de retrait citent les réponses.
- [ ] CA-16. Étant donné un échec d'envoi, quand l'écran se met à jour, alors les réponses saisies restent, chaque erreur est reliée à sa question pour un lecteur d'écran, et le CV est à choisir de nouveau, comme aujourd'hui.
- [ ] CA-17. Étant donné l'offre fermée, le plafond du jour atteint, un compte restreint ou un membre de l'organisation, quand il postule, alors les refus actuels sont inchangés.
- [ ] CA-18. Étant donné une base vierge, quand on lance `seed_demo`, alors la commande se termine sans erreur.

**Points pour l'architecte**

- Stockage des réponses : table dédiée ou copie figée sur la candidature. Portable SQLite et MySQL, sans SQL brut. L'effacement doit porter sur un seul point.
- Texte de consentement : changer la valeur par défaut du modèle ne met pas à jour la ligne déjà en base. Une reprise ne doit pas écraser un texte modifié par le staff.
- Verrouillage de `set_application_status` (CA-11).

**Point pour l'auditeur** : les réponses sont en clair en base, comme le message aujourd'hui. Acceptable ?
**Hors périmètre** : brouillon de candidature, préremplissage depuis une candidature passée, réponse modifiable après l'envoi (retirer puis postuler de nouveau).
**Questions ouvertes** : Q-ECA-09-2, 3, 7.

---

### ECA-09-S4 — Lire les réponses côté recruteur

En tant que personne autorisée de l'organisation, je veux lire les réponses avec la candidature, afin de décider moi-même de la suite.

Réf. : CDC §3.13 ; JOB-004, UF-13, écran 18, doc10 JOB-08 et JOB-09 ; règles 4, 10 ; lot 2.
Applications : `jobs` (`serialize_received`), front (`OrganizationJobApplications.tsx`).
Rôles : `job.view_applications` (propriétaire, administrateur) ; recruteur désigné après S6.
Taille : petite. Dépend de : S3.

**Critères d'acceptation**

- [ ] CA-1. Étant donné une candidature avec réponses, quand un administrateur ouvre la liste, alors il voit chaque question et sa réponse, dans l'ordre de l'offre.
- [ ] CA-2. Étant donné une question facultative sans réponse, quand il lit la candidature, alors l'écran affiche « Non renseigné ».
- [ ] CA-3. Étant donné un éditeur, un analyste, un simple membre, un membre d'une autre organisation ou un candidat, quand il appelle la liste, alors la réponse est le refus actuel, sans aucun texte de réponse.
- [ ] CA-4. Étant donné plusieurs candidatures, quand on lit la liste, alors l'ordre reste celui des dates d'envoi. Aucun paramètre ne trie ni ne filtre par réponse. L'API et l'écran n'affichent ni score, ni compteur de bonnes réponses, ni couleur de valeur.
- [ ] CA-5. Étant donné une candidature retirée, quand on lit la liste, alors elle n'y est pas (inchangé).
- [ ] CA-6. Étant donné 5 puis 20 candidatures sur la page, quand on appelle la liste, alors le nombre de requêtes SQL est identique.
- [ ] CA-7. Étant donné la réponse de la liste, quand on lit ses en-têtes, alors elle porte `Cache-Control: private, no-store`, et le service worker ne la stocke pas.
- [ ] CA-8. Étant donné le back-office, quand un membre du staff ouvre une candidature, alors aucune réponse n'est affichée.
- [ ] CA-9. Étant donné une réponse de longueur maximale à 360 px de large, quand elle s'affiche, alors il n'y a pas de défilement horizontal et les retours à la ligne sont respectés.
- [ ] CA-10. Étant donné une candidature antérieure à la livraison, quand on la lit, alors aucune zone de réponses vide n'apparaît.

**États d'erreur** : chargement, liste vide et échec avec « Réessayer », comme aujourd'hui.
**Point pour l'auditeur** : la consultation de la liste n'est pas journalisée, seul le CV l'est. Faut-il journaliser la lecture des réponses ? Défaut : même traitement que le message.
**Hors périmètre** : comparaison des candidats (JOB-005), notes internes (JOB-004 les cite, pas le CDC), export, filtre par réponse.
**Questions ouvertes** : aucune.

---

### ECA-09-S5 — Durée de conservation et effacement des candidatures

En tant que candidat, je veux que mon dossier ne soit pas gardé sans limite, afin de garder la main sur mes données.
En tant que staff, je veux régler ce délai, afin d'appliquer la durée validée par le juriste.

Réf. : règle 10 ; LEG-JOB-03, LEG-JOB-09, LEG-PRV-05, doc07 §18 ; CDC §3.16 ; règles 11, 12 ; lot 2.
Applications : `jobs` (réglage, date de fin de l'offre, commande de purge), `backend/cron/crontab`, `SCHEDULED_COMMANDS` de `common/tests.py` (dev-A), front (texte du formulaire et de « Mes candidatures »).
Taille : moyenne. Dépend de : S3 (effacement en un seul point).

**Règles métier**

- Le délai part de la **fin du recrutement** : fermeture, date limite dépassée ou mise en corbeille de l'offre, selon ce qui arrive en premier.
- Rouvrir l'offre annule le décompte.
- L'effacement porte sur le contenu : CV, message, réponses. La ligne reste, avec offre, statut et dates, pour l'historique du candidat (C4).
- L'organisation ne voit plus une candidature effacée, ni le nom du candidat.
- Réglage vide : rien n'est effacé automatiquement. C'est l'état à la livraison.

**Critères d'acceptation**

- [ ] CA-1. Étant donné un réglage vide, quand la commande passe, alors rien n'est effacé et elle l'indique.
- [ ] CA-2. Étant donné un délai de N jours, quand la commande passe, alors une candidature dont l'offre est finie depuis N + 1 jours perd CV, message et réponses. Celle de N − 1 jours est intacte. Une offre ouverte n'est jamais concernée.
- [ ] CA-3. Étant donné une candidature effacée, quand on cherche son CV sur le disque, alors le fichier n'existe plus.
- [ ] CA-4. Étant donné une offre rouverte avant l'échéance, quand la commande passe, alors rien n'est effacé.
- [ ] CA-5. Étant donné une offre en corbeille, quand le délai est dépassé, alors ses candidatures sont effacées de la même façon.
- [ ] CA-6. Étant donné un second passage, ou un arrêt au milieu, quand on relance, alors le résultat final est le même et aucun fichier n'est orphelin.
- [ ] CA-7. Étant donné une purge qui a effacé des lignes, quand on lit `AuditLog`, alors une ligne `JOB_APPLICATIONS_PURGED` donne le nombre, sans identité.
- [ ] CA-8. Étant donné un délai réglé, quand un candidat ouvre le formulaire, alors la durée est affichée. Quand sa candidature est effacée, « Mes candidatures » le dit.
- [ ] CA-9. Étant donné une candidature effacée et l'offre encore visible, quand le recruteur appelle la liste, le CV ou le statut, alors elle est absente ou répond 404.
- [ ] CA-10. Étant donné un délai modifié au back-office, quand la commande passe, alors la nouvelle valeur s'applique.

**Points pour l'architecte** : aucune date de fermeture n'existe sur l'offre (`updated_at` n'est pas fiable) ; reprise des offres déjà fermées ; organisation archivée ou effacée, dont l'offre n'est pas fermée.
**Limite connue** : une donnée effacée reste dans les sauvegardes jusqu'à leur rotation (7 jours, et 4 semaines pour les images du serveur).
**Hors périmètre** : purge des offres elles-mêmes (E1), gel pour litige, demande individuelle d'effacement au-delà du retrait et de la suppression du compte.
**Questions ouvertes** : Q-ECA-09-2. **Ne pas fixer de valeur sans réponse.**

---

### ECA-09-S6 — Recruteurs désignés, par offre

En tant qu'organisation, je veux désigner des membres pour traiter les candidatures d'une offre, afin de ne pas en faire des administrateurs.
En tant que recruteur désigné, je veux retrouver mes recrutements, afin de suivre les candidats.

Réf. : CDC §3.13 (« membres autorisés ») ; JOB-004, doc06 §6 et §10, doc10 JOB-04, AUTH-01, Q21, Q23 ; règles 2, 10, 12 ; lot 2.
Applications : `jobs` (table de désignation, migration, routes), `identity` (`job.manage_recruiters`), front (panneau « Recruteurs », écran « Mes recrutements », `OrganizationJobApplications.tsx`).
Rôles : propriétaire et administrateur désignent ; tout membre actif peut être désigné.
Taille : moyenne. Dépend de : S1 ; S4 de préférence (même écran) ; ECA-06-S4 comme modèle.

**Options pour l'architecte**

| Option | Avantage | Limite |
|---|---|---|
| A. Rôle « recruteur » dans l'organisation | Proche de doc06 | Voit toutes les offres ; une personne n'a qu'un rôle (ADR 0010) ; à ajouter au CDC §3.1 |
| **B. Désignation par offre, dans `jobs` (recommandée)** | « Jobs assignés » de doc06 ; même modèle que l'ADR 0006 §22.3 | À refaire pour chaque offre ; seconde source de droit, à garder en un seul point de passage |
| C. Table `RoleAssignment` (ADR 0010 §4.8) | Modèle général, rôle et périmètre | Non livrée ; dépasse ECA-09 |

**Règles métier** (option B)

- Désignation **nominative**, sur **une** offre, d'un membre actif, quel que soit son rôle.
- Le recruteur désigné lit les candidatures de cette offre, télécharge les CV et change les statuts. Il ne modifie pas l'offre et ne désigne personne.
- La désignation remplace le rôle seulement. État de l'organisation, état du compte et appartenance restent contrôlés à chaque requête.
- Personne ne change le statut de **sa propre** candidature, quel que soit son rôle.
- Aucun plan n'ouvre ni ne limite la désignation. Le plafond est un réglage de la plateforme, le même pour tous.

**Critères d'acceptation**

- [ ] CA-1. Étant donné un simple membre, quand un administrateur le désigne sur l'offre A, alors il lit les candidatures de A, leurs réponses et leurs CV, et change les statuts dès la requête suivante.
- [ ] CA-2. Étant donné ce membre, quand il vise une candidature ou un CV de l'offre B de la même organisation, alors la réponse est 404, comme pour un objet inconnu.
- [ ] CA-3. Étant donné ce membre, quand il tente de modifier l'offre, la fermer, la supprimer, en créer une ou désigner quelqu'un, alors chaque appel est refusé.
- [ ] CA-4. Étant donné une désignation révoquée, un départ ou un retrait de l'organisation, quand il appelle ensuite, alors l'accès est refusé dès la requête suivante. Après une réinvitation, l'ancienne désignation ne revit pas.
- [ ] CA-5. Étant donné un changement de statut en cours, quand la révocation intervient avant l'écriture, alors le statut ne change pas.
- [ ] CA-6. Étant donné un éditeur ou un analyste, quand il tente de désigner quelqu'un, alors la réponse est 403.
- [ ] CA-7. Étant donné une personne qui n'est pas membre actif, quand on tente de la désigner, alors la réponse est 400 et ne dit pas si un compte existe.
- [ ] CA-8. Étant donné la même désignation envoyée deux fois, quand on lit la base, alors une seule est active et une seule ligne d'audit existe.
- [ ] CA-9. Étant donné le plafond atteint, quand on désigne une personne de plus, alors la réponse est 409 `recruiter_limit_reached`.
- [ ] CA-10. Étant donné une personne qui a postulé, puis est devenue membre, administrateur ou recruteur, quand elle tente de changer le statut de sa candidature, alors la réponse est 403 `own_application`. Elle garde son droit de retrait.
- [ ] CA-11. Étant donné un téléchargement de CV ou un changement de statut, quand on lit `AuditLog`, alors la ligne indique `via=role` ou `via=recruiter`.
- [ ] CA-12. Étant donné une organisation suspendue, en fermeture ou archivée, quand le recruteur appelle, alors le refus est le même que pour un administrateur.
- [ ] CA-13. Étant donné une organisation sans plan puis avec le plan le plus élevé, quand elle désigne un membre, alors le résultat est identique.
- [ ] CA-14. Étant donné un membre désigné sur deux offres, quand il ouvre « Mes recrutements », alors il voit ces deux offres seulement, avec le nombre de candidatures et un accès direct.
- [ ] CA-15. Étant donné une offre avec des recruteurs désignés, quand un candidat lit la fiche, alors aucun nom de recruteur n'apparaît.

**Cas limites** : offre en corbeille (404 pour le recruteur) ; administrateur rétrogradé en simple membre (accès perdu, sauf désignation) ; changement d'équipe bloqué par `TEAM_CHANGES_BLOCK` (même règle que l'ADR 0011 §18.3) ; candidature effacée par S5 (absente).
**Hors périmètre** : recruteur pour toute l'organisation, publication par un recruteur désigné, cabinet extérieur, notes et avis internes, notification à la désignation.
**Questions ouvertes** : Q-ECA-09-4, 5, 6.

---

## 8. Ordre, parallélisme et conflits de fichiers

S2, S3, S5 et S6 modifient toutes `jobs/models.py`, `services.py`, `views.py` et ajoutent une migration : **une seule à la fois côté backend**.

| Vague | Développement | En parallèle, sans fichier commun |
|---|---|---|
| 1 | S1 | Plan d'architecte S2 et S3 ; spécifications d'écran S2, S3, S4 |
| 2 | S2 backend, puis S2 front | Spécification d'écran S6 |
| 3 | S3 backend | S3 front, une fois le contrat figé |
| 4 | S4 | Plan d'architecte S6 |
| 5 | S5 | Composants neufs de S6 (« Mes recrutements ») |
| 6 | S6 | Recette d'ensemble |

À vérifier avant de démarrer :

- **ECA-06-S3** touche `capabilities.py`, `lib/role-access.ts` et les mêmes tests de matrice : S1 passe après sa fusion.
- **PERF-1b** (dev-A) crée `jobs/presenters.py` et ajoute une fonction en fin de `jobs/services.py`. Partir d'un `main` qui la contient.
- **Contrat** : S1 à S6 mettent à jour `docs/specs/DEMO-E-contrat-api.md`.
- **Demandes à dev-A** : `SCHEDULED_COMMANDS` et `EXPECTED_PUBLIC` (`common/tests.py`), droit du rôle « Administrateur » sur `JobSettings` (`setup_roles`, E4), relecture de `common/demo_recruitment.py`.

---

## 9. Questions au client

Aucune réponse n'est supposée. Les recommandations sont celles de l'analyste.

| ID | Question | Recommandation | Comportement par défaut sans réponse | Bloque ? |
|---|---|---|---|---|
| Q-ECA-09-1 | Quels critères sont interdits dans une question de recrutement en RDC (LEG-JOB-02) ? Une question qui les vise est-elle refusée ou seulement signalée ? | Refus, avec une liste tenue au back-office et validée par le juriste. Départ à lui soumettre : grossesse, état civil, religion, ethnie, tribu, opinion politique, coordonnées et pièces d'identité | Refus sur cette liste provisoire. Questions fermées en production | **Oui : mise en service** de S2 à S4 |
| Q-ECA-09-2 | Combien de temps garder une candidature après la fin du recrutement (LEG-JOB-03, LEG-JOB-09) ? Que garder ensuite ? | Une durée unique, fixée par le juriste, comptée depuis la fin de l'offre. Effacer CV, message et réponses ; garder la ligne pour l'historique du candidat | Aucun effacement automatique, aucune durée annoncée. Questions fermées en production | **Oui : mise en service** de S2 à S4, et valeur du délai de S5 |
| Q-ECA-09-3 | Le texte de consentement complété par « mes réponses » convient-il ? La politique de confidentialité doit aussi les citer : elle liste « CV, lettre, documents envoyés, statut ». Une nouvelle version sera à accepter par tous les comptes (ECA-04b). Quand la publier ? | Valider le texte du formulaire maintenant. Regrouper la politique avec les autres corrections du juriste, pour ne demander qu'une réacceptation | Nouveau texte de formulaire prêt, politique inchangée. Questions fermées en production | **Oui : mise en service** de S3 |
| Q-ECA-09-4 | Le recruteur est-il désigné offre par offre (doc06) ou pour toute l'organisation (exemple de Q21) ? Peut-il aussi publier des offres ? | Par offre d'abord : accès minimal. Toute l'organisation dans une évolution. Publication réservée aux rôles actuels | S6 livrée par offre, sans droit de publier | Non |
| Q-ECA-09-5 | Les administrateurs gardent-ils l'accès automatique à toutes les candidatures ? doc06 le limite | Oui en V1 : sinon une petite organisation ne peut plus recruter. Chaque accès au CV reste journalisé | Accès conservé, comme aujourd'hui | Non |
| Q-ECA-09-6 | Un cabinet ou une personne extérieure peut-il traiter les candidatures ? | Non en V1 : le candidat consent pour l'organisation seulement (JOB-009 est hors V1) | Membres actifs seulement | Non |
| Q-ECA-09-7 | Le recruteur peut-il obtenir le téléphone ou l'e-mail du candidat ? doc06 l'admet, l'application promet le contraire | Non par une question. Passer par la messagerie liée à l'emploi (ECA-12), ou par un accord du candidat, distinct et retirable | Jamais transmis. Termes de coordonnées refusés dans les questions | Non |
| Q-ECA-09-8 | Trois types de question (oui / non, choix unique, réponse courte) et cinq questions au plus suffisent-ils ? | Oui pour la V1 | Appliqué ; le nombre se règle au back-office | Non |
| Q-ECA-09-9 | Les questions sont-elles visibles sur la fiche avant connexion ? | Oui : le candidat sait à quoi s'attendre (écran 16) | Visibles sur la fiche, pas dans les listes | Non |

---

## 10. Écarts voisins, hors ECA-09

À inscrire au backlog si le chef de projet le confirme.

| N° | Constat | Source | Avis |
|---|---|---|---|
| E1 | Corbeille des emplois incomplète : pas de restauration, de purge, ni de bouton de suppression à l'écran | CDC §3.16 ; `delete_offer()`, `crontab`, `OrganizationJobs.tsx` | Story à créer, sur le modèle d'ECA-06-S7. Trancher C4 avant |
| E2 | Une offre d'emploi ne peut être ni signalée, ni suspendue par le staff. Le **texte** de l'offre n'est pas contrôlé non plus | `TARGET_RESOLVERS` (`moderation/services.py`) ; LEG-JOB-02 « policy + moderation » | À traiter avant l'ouverture publique du recrutement, avec dev-A |
| E3 | Personne n'est prévenu : ni l'organisation d'une candidature reçue, ni le candidat d'un changement de statut | `platform_core/catalog.py` (`no_subscriber=True`) | ECA-15 ne couvre que la liste « À traiter ». Notification à créer |
| E4 | Le rôle « Administrateur » du staff ne peut pas modifier `JobSettings` | `setup_roles.py` | Même cas qu'ECA-17c : à joindre à cette ligne |
| E5 | Fermer ou supprimer une offre est refusé sous `PUBLICATION_BLOCK` | C6 | Décision du chef de projet. Recommandation : le permettre, après S1 |
| E6 | Les appels d'offres empruntent aussi `offer.view_internal` et `contact.manage_channels` | `tenders/services.py` | À joindre à ECA-10 (dev-A) |
| E7 | `set_application_status` ne verrouille pas la candidature, alors que le retrait le fait. Un statut pourrait écraser un retrait simultané | Lecture du code, **non reproduit** | À reproduire par qa-testeur ; corrigé par S3 CA-11 |
| E8 | Les types de contrat sont en dur | `JobOffer.CONTRACT_CHOICES` ; règle 11 | À apprécier : référentiel ou constante ? |

---

## 11. Modifications proposées du CDC (texte, non appliquées)

À appliquer seulement après accord de l'utilisateur, et du client pour les points en question.

**§3.13, candidature** (après Q-ECA-09-1, 8 et 9)

```diff
  - Candidature gratuite : profil, CV (PDF, 5 Mo maximum), lettre, réponses aux questions de présélection, consentement au traitement des données.
+ - Questions de présélection : facultatives, définies par l'organisation pour chaque offre (oui / non, choix unique,
+   réponse courte), en nombre limité par un réglage. Elles sont figées dès la première candidature. Les termes liés à un
+   critère discriminatoire ou à des coordonnées sont refusés. Aucune réponse n'est éliminatoire, notée ou utilisée pour trier.
```

**§3.13, accès et conservation** (après Q-ECA-09-2, 4 et 5)

```diff
- - Une candidature n'est visible que des membres autorisés de l'organisation ; aucun rejet automatique.
+ - Une candidature n'est visible que des propriétaires et administrateurs de l'organisation, et des membres désignés
+   comme recruteurs pour cette offre. La désignation n'ouvre aucun autre droit. Aucun rejet automatique.
+ - Le contenu d'une candidature (CV, lettre, réponses) est effacé après un délai réglable, compté depuis la fin de l'offre.
```
