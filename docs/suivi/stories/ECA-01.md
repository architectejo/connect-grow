# ECA-01 — Campagnes ONG : validation par la modération et exigence « ONG vérifiée »

Statut : analyse (aucun code). Date : 23/12/2026. Auteur : analyste-fonctionnel.
Réf. : CDC v1.2 §3.12 (NPO-002), §3.1 (badges), §4.2 ; dossier client NPO-001/002, TRU-003, LEG-NPO-01 à 04 (doc 12), Q-CLI2 (réponses consolidées) ; lot 2 ; L2-06 reste « Bloqué (validation juridique) ».

## 1. État actuel constaté dans le code

Fichiers lus : `backend/apps/campaigns/{models,services,views}.py`, `backend/apps/identity/{verification,organization_reads,sellers}.py`, `setup_roles.py`.

- Statuts de campagne : `DRAFT`, `ACTIVE`, `CLOSED`, `SUSPENDED`. Aucun statut « en revue » ni « refusée ».
- `services.publish()` : l'ONG passe seule `DRAFT -> ACTIVE`. Contrôles faits : type d'organisation = `ONG` (`ensure_ngo`), organisation « publique » (cycle de vie actif, non masquée, revue de création levée, administrateur régularisé, propriétaire actif sans sanction), fin dans le futur. **Aucune revue humaine.**
- La modération n'agit qu'après coup : `staff_suspend`, `staff_reinstate`, `staff_close` (droit `campaigns.change_campaign`, journalisés `CAMPAIGN_SUSPENDED`, etc.). Le motif est un code libre de 30 caractères.
- `_check_content` refuse les mots interdits du catalogue, mais cela reste un filtre automatique.
- Après publication, seuls `description`, `funds_use`, `image`, `donations_enabled`, `ends_at` (prolongation seulement) sont modifiables, **sans nouvelle revue** : une ONG peut réécrire l'utilisation des fonds après approbation.
- Vérification d'organisation (`identity.verification`) : pièces KYB par type d'organisation. Pour une ONG, pièces exigées seedées : `ARRETE_ONG`, `ID_NATIONALE`, `PIECE_GERANT`. Les badges sont des « claims » précis (ex. « Arrêté d'enregistrement de l'ONG vérifié ») ; le libellé global « Organisation vérifiée » n'existe que si toutes les pièces exigées sont validées et non expirées (`get_verification_summaries().summary.complete`). Aucun badge global « de confiance » (règle 3 respectée).
- **Le module `campaigns` ne consulte jamais cet état de vérification.** Une ONG sans aucune pièce validée peut publier et collecter.
- Groupes de rôles existants : `Modérateur`, `Vérification`, `Finance`, `Modération financière`, `Support`. `campaigns.campaign` (view, change) est déjà attribué au personnel concerné (voir `setup_roles.py` l.84-87) ; aucune permission « approuver une campagne » dédiée.
- Interrupteurs : `CampaignsSettings.donations_enabled` (global) et `Campaign.donations_enabled` (par campagne) existent. Les dons sont donc coupables, mais la publication d'une campagne ne l'est pas.

## 2. Écart précis avec le CDC

| # | CDC §3.12 | Code | Écart |
|---|---|---|---|
| E1 | « Réservé aux organisations de type ONG / association **dont la vérification est validée** » | Seul le type `ONG` est contrôlé | Exigence de vérification absente. Le type « association/fondation » (ORG-NPO du doc 03) n'est pas distingué de `ONG` dans le code : à confirmer. |
| E2 | « Chaque campagne est **validée par la modération avant publication** » | L'ONG publie seule | Pas de file de revue, de décision approuver/refuser, ni de motif. |
| E3 | NPO-002 : « Éligibilité renforcée » | Éligibilité = organisation publique + type ONG | Non renforcée. |
| E4 | (implicite) revue sur le contenu publié | Modifications post-publication libres | Contournement possible de la revue. |
| E5 | « Activation conditionnée à la validation juridique ; interrupteur » | Interrupteur sur les dons uniquement | La création et la publication ne sont pas couvertes (voir Q-ECA-01-6). |

## 3. Conformité aux règles verrouillées

| Règle | Verdict | Détail |
|---|---|---|
| 2 Permissions ≠ droits commerciaux | OK, à tenir | Être « ONG vérifiée » est une condition d'éligibilité, pas un plan payant. Aucun plan ne doit donner ni retirer ce droit. |
| 3 La vérification ne s'achète pas ni ne garantit | **Touchée** | Le badge ne doit jamais dire « campagne fiable » ni « fonds bien utilisés ». Il dit seulement quelles pièces ont été contrôlées. Même chose pour « Campagne validée » : cela veut dire « contenu conforme aux règles de la plateforme », pas « la cause est garantie ». Voir Q-ECA-01-3. |
| 4 Aucun score universel | OK | Pas de note de campagne. Aucun indicateur synthétique à créer. |
| 5 « Sponsorisé » | Non concerné (hors ECA-08) | |
| 6 Aucune commission | OK | Rien à ajouter ; interdit sur les dons. |
| 7 Paiement sur confirmation signée | Non touchée (code existant conforme) | |
| 8 États indépendants | **Touchée** | Le statut de revue ne doit pas être mélangé au statut de vie de la campagne ni à celui du don (voir §5). |
| 9 Pas de portefeuille ni séquestre | Non touchée | Le reversement direct reste. Une revue ne doit pas créer de « blocage de fonds » par la plateforme (voir Q-ECA-01-5). |
| 10 Données personnelles | Touchée | Le relecteur voit les pièces KYB (stockage privé) ; le motif de refus ne doit contenir ni numéro de pièce ni donnée personnelle. |
| 11 Configurable | Touchée | Délai de revue visé, motifs de refus, exigence « vérifiée » sont des paramètres du back-office, pas du code. |
| 12 Journalisation | Touchée | Soumission, approbation, refus, retrait, republication : tous dans `AuditLog`. |

Aucune demande n'est contraire à une règle verrouillée. La règle 3 est la plus sensible côté libellés.

## 4. Stories

### ECA-01-S1 — Éligibilité « ONG vérifiée » pour créer et soumettre une campagne
En tant qu'organisation (ONG), je veux savoir si je peux lancer une campagne et pourquoi, afin de compléter ma vérification si besoin.
Réf. : CDC §3.12 ; NPO-001/002 ; lot 2
Critères d'acceptation :
- [ ] Étant donné une organisation de type ONG dont toutes les pièces exigées sont `VALIDE` et non expirées, quand son propriétaire soumet une campagne, alors la soumission est acceptée.
- [ ] Étant donné une ONG avec au moins une pièce exigée manquante, refusée ou expirée, quand elle soumet, alors l'API répond 409 avec le code `ngo_not_verified` et la liste des pièces à fournir (types seulement, jamais de fichier).
- [ ] Étant donné une organisation d'un autre type (entreprise, école…), quand elle crée une campagne, alors 403 `ngo_required` (comportement actuel conservé).
- [ ] Étant donné une ONG non vérifiée, quand elle crée un brouillon, alors la création reste permise (brouillon privé) [selon Q-ECA-01-1].
- [ ] Étant donné un plan payant quelconque, quand l'ONG n'est pas vérifiée, alors la soumission est refusée de la même façon (test avec chaque plan).
- [ ] Le contrôle utilise `identity.services` (`get_verification_summaries`), jamais les modèles d'identity.
Règles métier : l'éligibilité se lit à l'instant de la soumission et de la publication. Source unique : la synthèse de vérification (règles 2 et 3).
Hors périmètre : pièces demandées (config dans `OrganizationDocumentRequirement`), parcours KYB lui-même (L1-02).
Questions ouvertes : Q-ECA-01-1, Q-ECA-01-2.

### ECA-01-S2 — Soumission d'une campagne à la revue
En tant que propriétaire ou administrateur d'une ONG, je veux soumettre mon brouillon à la modération, afin qu'il soit publié après validation.
Réf. : CDC §3.12 ; lot 2
Critères d'acceptation :
- [ ] Étant donné un brouillon complet d'une ONG éligible, quand j'appelle la soumission, alors le statut de revue passe à `PENDING_REVIEW`, la campagne n'est pas publique et `AuditLog` contient `CAMPAIGN_SUBMITTED`.
- [ ] Étant donné une campagne en `PENDING_REVIEW`, quand j'essaie de la modifier ou de la soumettre à nouveau, alors 409 `campaign_in_review`.
- [ ] Étant donné une campagne `PENDING_REVIEW`, quand un visiteur la demande, alors 404 (liste publique, fiche, recherche).
- [ ] Étant donné une campagne en `PENDING_REVIEW`, quand l'ONG la retire de la revue, alors elle redevient modifiable et `CAMPAIGN_REVIEW_WITHDRAWN` est journalisé.
- [ ] Le bouton « Publier » direct (`POST .../publish`) n'existe plus pour l'ONG : il est remplacé par « Soumettre » (appel de l'ancien endpoint : 409 `review_required`).
- [ ] Aucun don n'est possible tant que la campagne n'est pas publiée (`closed_reason = campaign_not_active`).
Règles métier : un brouillon ne peut être soumis que si fin > maintenant, objectif > 0, description et utilisation des fonds renseignées.
Hors périmètre : notification push (peut suivre, hors critères).
Questions ouvertes : Q-ECA-01-4.

### ECA-01-S3 — Revue par la modération : approuver ou refuser avec motif
En tant que modérateur, je veux voir les campagnes en attente et décider, afin que seules les campagnes conformes soient publiées.
Réf. : CDC §3.12 ; règle 12 ; lot 2
Critères d'acceptation :
- [ ] Étant donné la permission `campaigns.review_campaign`, quand je liste les campagnes `PENDING_REVIEW`, alors je vois titre, ONG, objectif, utilisation des fonds, date de soumission et l'état de vérification de l'ONG (claims précis, pas de note).
- [ ] Étant donné un utilisateur sans cette permission, quand il appelle la revue, alors 403 `DENY_PERMISSION`.
- [ ] Quand j'approuve, alors la campagne devient publique (`ACTIVE`, `published_at` posé), l'événement `campaigns.campaign_published` est émis, `AuditLog` contient `CAMPAIGN_APPROVED` avec le relecteur.
- [ ] Quand je refuse sans motif ou avec un motif hors liste, alors 400.
- [ ] Quand je refuse avec un motif de la liste configurée (+ commentaire libre facultatif), alors le statut de revue devient `REJECTED`, l'ONG voit le motif, la campagne reste non publique et `CAMPAIGN_REJECTED` est journalisé.
- [ ] Étant donné une décision déjà prise, quand un second modérateur décide en même temps, alors une seule décision est enregistrée (verrou de ligne) ; l'autre reçoit 409 `already_reviewed`.
- [ ] Au moment d'approuver, l'éligibilité « ONG vérifiée » est revérifiée ; si elle a disparu, 409 `ngo_not_verified` et la campagne reste en attente.
- [ ] Le relecteur ne peut pas approuver une campagne dont il est le créateur (séparation des rôles).
- [ ] Le commentaire de refus n'est jamais visible d'un visiteur.
Règles métier : décision humaine obligatoire, aucune approbation automatique. Motifs de refus configurables dans le back-office (règle 11). Une approbation ne dit pas que la cause est garantie (règle 3).
Hors périmètre : modération des dons, litiges.
Questions ouvertes : Q-ECA-01-3, Q-ECA-01-7.

### ECA-01-S4 — Modification après publication et republication
En tant qu'ONG, je veux corriger ma campagne publiée sans contourner la revue, afin de rester conforme.
Réf. : CDC §3.12 ; règle 12 ; lot 2
Critères d'acceptation :
- [ ] Étant donné une campagne `ACTIVE`, quand je modifie `funds_use`, `description` ou `image`, alors la campagne repasse en revue ; pendant la revue, la version précédemment approuvée reste affichée (ou la campagne est masquée : selon Q-ECA-01-4).
- [ ] Quand je modifie seulement `ends_at` (prolongation) ou l'interrupteur `donations_enabled`, alors aucune revue n'est demandée (champs jugés non sensibles).
- [ ] Quand je modifie `goal_amount` ou `currency` d'une campagne publiée, alors 400 (comportement actuel conservé).
- [ ] Chaque soumission de modification est journalisée avec la liste des champs (noms seulement).
- [ ] Les dons en cours de paiement restent confirmables pendant la revue (règle 7 : l'argent peut être parti).
Règles métier : les champs « sensibles » sont une liste de configuration, pas du code en dur.
Hors périmètre : mises à jour publiées par l'ONG (ECA-11).
Questions ouvertes : Q-ECA-01-4.

### ECA-01-S5 — Perte de vérification et retrait
En tant que modérateur, je veux que les campagnes d'une ONG qui perd sa vérification soient traitées, afin de ne pas laisser collecter une organisation non conforme.
Réf. : CDC §3.12 ; règle 3 ; règle 9
Critères d'acceptation :
- [ ] Étant donné une ONG dont une pièce exigée expire ou est refusée, quand l'événement `identity.organization_verification_changed` est reçu, alors ses campagnes `ACTIVE` restent actives mais les nouveaux dons sont fermés (`closed_reason = ngo_not_verified`) [option A de Q-ECA-01-5].
- [ ] Les dons déjà confirmés ne changent jamais d'état.
- [ ] L'ONG voit un message précis (pièce à renouveler) et l'événement est journalisé `CAMPAIGN_DONATIONS_PAUSED_VERIFICATION`.
- [ ] Quand la pièce est de nouveau validée, alors les dons rouvrent sans nouvelle revue.
- [ ] La suspension manuelle (`staff_suspend`) continue d'exister, avec un motif choisi dans une liste configurable.
Règles métier : aucune action de la plateforme sur les fonds eux-mêmes (règle 9).
Questions ouvertes : Q-ECA-01-5.

### ECA-01-S6 — Affichage public de ce que le badge dit
En tant que visiteur, je veux voir précisément ce qui a été vérifié sur l'ONG, afin de juger moi-même.
Réf. : CDC §3.1, §3.12 ; règle 3 ; doc 07
Critères d'acceptation :
- [ ] Étant donné une campagne publique, quand j'ouvre la fiche, alors je vois la liste des claims de l'ONG (ex. « Arrêté d'enregistrement de l'ONG vérifié », date) et une mention « Campagne examinée par l'équipe Connecte+ le <date> : conformité aux règles de la plateforme ».
- [ ] La fiche n'affiche jamais « fiable », « sûre », « garantie », « recommandée », ni de score ni d'étoiles.
- [ ] Une mention fixe indique que Connecte+ ne contrôle pas l'usage des fonds après le don [texte à valider par le client et le juriste, Q-ECA-01-3].
- [ ] Aucune pièce, aucun numéro de pièce, aucune adresse exacte n'est exposé (règle 10).
- [ ] Textes en français via i18n.
Hors périmètre : refonte de la fiche campagne.

### ECA-01-S7 — Migration des campagnes déjà publiées
En tant que chef de projet, je veux une règle claire pour les campagnes `ACTIVE` existantes, afin de ne pas casser des collectes en cours.
Réf. : CLAUDE.md §9 (migrations)
Critères d'acceptation :
- [ ] Étant donné la base de démonstration ou de développement, quand la migration est appliquée sur une base vierge, alors elle passe sans erreur et `makemigrations --check` est vide.
- [ ] Le nouveau champ de revue prend, pour une campagne `ACTIVE` existante, la valeur définie par Q-ECA-01-8 (recommandé : `GRANDFATHERED`, c'est-à-dire « publiée avant l'introduction de la revue »), sans changer son statut de vie ni ses dons.
- [ ] Une commande de gestion idempotente `review_existing_campaigns` liste les campagnes `ACTIVE` non revues et les met en file de revue sans les dépublier (selon la décision).
- [ ] Les campagnes `DRAFT` restent des brouillons ; `CLOSED` et `SUSPENDED` ne changent pas.
- [ ] Un test migre un jeu de campagnes de chaque statut et vérifie qu'aucun don n'est modifié.
- [ ] Une entrée `AuditLog` `CAMPAIGN_REVIEW_BACKFILLED` est posée par campagne touchée.
Règles métier : en production il n'y a pas de campagne réelle (dons non activés, validation juridique en attente) : le risque porte sur les données de démonstration et de recette.
Questions ouvertes : Q-ECA-01-8.

## 5. États indépendants (règle 8)

Ne pas ajouter de valeurs au statut de vie existant. Créer un champ séparé.

| Axe | Champ | Valeurs | Écrit par |
|---|---|---|---|
| Vie de la campagne (existant) | `status` | `DRAFT`, `ACTIVE`, `CLOSED`, `SUSPENDED` | ONG, modération, cron |
| Revue (nouveau) | `review_status` | `NOT_SUBMITTED`, `PENDING_REVIEW`, `APPROVED`, `REJECTED`, `GRANDFATHERED` | ONG (soumettre, retirer), modération (décider) |
| Don (existant) | `Donation.status` | `PENDING_PAYMENT`, `CONFIRMED`, `CANCELLED`, `REFUNDED` | événements de paiement |
| Paiement, remboursement | dans `payments` | inchangés | fournisseur |

Règles de combinaison : `status = ACTIVE` exige `review_status` dans (`APPROVED`, `GRANDFATHERED`). Une décision de revue ne modifie jamais un don, un paiement ni un remboursement. Un changement de statut de vie ne réécrit pas la décision de revue. La combinaison est garantie en couche service (pas de contrainte conditionnelle, CLAUDE.md §5). Le motif et l'auteur de la dernière décision sont gardés (`reviewed_by_id`, `reviewed_at`, `review_reason_code`, `review_comment`).

## 6. Journalisation (`AuditLog`)

Actions à créer : `CAMPAIGN_SUBMITTED`, `CAMPAIGN_REVIEW_WITHDRAWN`, `CAMPAIGN_APPROVED`, `CAMPAIGN_REJECTED`, `CAMPAIGN_RESUBMITTED` (modification sensible), `CAMPAIGN_REVIEW_BACKFILLED`, `CAMPAIGN_DONATIONS_PAUSED_VERIFICATION`. Chaque entrée porte l'acteur, la campagne, le contexte organisation et le code du motif ; jamais de numéro de pièce ni de donnée personnelle dans `details`. Existent déjà : `CAMPAIGN_CREATED`, `_UPDATED`, `_PUBLISHED` (à renommer ou conserver pour l'historique), `_SUSPENDED`, `_REINSTATED`, `_CLOSED`.

## 7. Sécurité et conformité à faire relire

- Auditeur-sécurité requis (comptes, permissions, KYC, collecte de fonds).
- Nouvelle permission dédiée `campaigns.review_campaign` (ne pas réutiliser `change_campaign`) ; à attribuer au groupe `Modération financière` et `Administrateur`, pas à `Support`.
- Séparation des rôles : créateur différent du relecteur.
- 404 (pas 403) pour un tiers sur les campagnes non publiées.
- Motifs et commentaires : texte brut, longueur bornée, échappé à l'affichage.

## 8. Points qui touchent ou contredisent une règle ou un document

1. **CDC §3.12 vs code** : le CDC exige les deux contrôles (vérification et revue) ; le code n'en applique aucun. Pas de contradiction entre documents, seulement un écart d'implémentation.
2. **Règle 3** : libellés « ONG vérifiée » et « Campagne validée » à cadrer (le client doit valider la formule exacte).
3. **Doc 12 LEG-NPO-01 à 04** : statut des associations, règles d'appel aux dons, responsabilité de la plateforme et transparence sur les fonds sont des points juridiques ouverts. Le CDC les rattache à la validation juridique. Cette story ne comble aucun de ces trous.
4. **Terminologie** : le CDC parle d'« ONG / association », le code n'a que `ONG` (le doc 03 distingue ORG-NPO « Association / ONG / Fondation »). À confirmer (Q-ECA-01-2).
5. **Q-CLI2 (réponses consolidées)** : parcours distinct pour ASBL/ONG, croisement avec une source officielle « sans supposer qu'une API publique existe » : la revue reste donc manuelle.
6. **Dépendance** : ECA-01 n'active aucune collecte réelle. L2-06 reste bloqué par la validation juridique ; ECA-01 peut être livré avant, derrière l'interrupteur.

## 9. Questions pour le client (avec recommandation)

| ID | Question | Recommandation de l'analyste |
|---|---|---|
| Q-ECA-01-1 | « Vérification validée » signifie-t-il : toutes les pièces exigées du type ONG validées et non expirées (`ARRETE_ONG`, `ID_NATIONALE`, `PIECE_GERANT`), ou un sous-ensemble ? Une ONG non vérifiée peut-elle préparer un brouillon ? | Toutes les pièces exigées, lues dans la config ; brouillon permis, soumission refusée. |
| Q-ECA-01-2 | Les « associations », ASBL et fondations sont-elles éligibles comme les ONG ? Quelles pièces pour elles (parcours distinct selon Q-CLI2) ? | Éligibles si le type et les pièces sont définis en back-office ; sinon seulement `ONG` en V1. |
| Q-ECA-01-3 | Quelle formule publique exacte pour « ONG vérifiée », « campagne examinée » et l'avertissement sur l'usage des fonds ? Qui la valide (client, juriste) ? | Afficher les claims précis + « examinée le <date> pour conformité aux règles de la plateforme » + « Connecte+ ne contrôle pas l'usage des fonds après le don ». Pas de label global « de confiance ». |
| Q-ECA-01-4 | Une modification post-publication met-elle la campagne hors ligne pendant la revue, ou l'ancienne version reste-t-elle visible ? Quels champs sont « sensibles » ? | Ancienne version visible ; sensibles = description, utilisation des fonds, image ; dons non interrompus. À défaut, masquer. |
| Q-ECA-01-5 | Quand une ONG perd sa vérification, que fait-on des campagnes actives : fermer seulement les nouveaux dons, suspendre, ou clôturer ? Que devient l'argent déjà collecté (reversé directement : rien côté plateforme) ? | Fermer les nouveaux dons seulement ; aucun traitement des fonds par la plateforme (règle 9). Reversement et remboursement : question juridique, à poser (doc 12). |
| Q-ECA-01-6 | L'interrupteur de validation juridique doit-il aussi bloquer la création et la soumission, ou seulement les dons ? | Bloquer aussi la soumission tant que le juridique n'est pas validé ; l'interrupteur dans le back-office. |
| Q-ECA-01-7 | Délai cible de revue (par ex. 2 jours ouvrés), motifs de refus de la liste initiale, qui décide (Modération, Modération financière, binôme) ? | Un seul relecteur, différent du créateur ; délai et motifs configurables ; motifs initiaux à fournir par le client (cause illicite, description trompeuse, pièces insuffisantes, montant incohérent, doublon). |
| Q-ECA-01-8 | Que faire des campagnes déjà publiées avant la revue ? | `GRANDFATHERED` sans dépublication en dev/démo ; s'il existait des campagnes réelles, les passer en revue sans dépublier. À confirmer qu'aucune collecte réelle n'a eu lieu. |
| Q-ECA-01-9 | Durée de conservation des décisions de revue et des commentaires de refus ? | Pas d'hypothèse : à fixer avec le client (durées de conservation du doc 12). Garder dans `AuditLog` en attendant. |

## 10. Découpage proposé pour la suite (à confirmer)

1. Architecte : courte note sur `review_status`, la permission `campaigns.review_campaign` et l'abonnement à `identity.organization_verification_changed` (plan seulement ; pas de nouveau module).
2. Dev-backend : S1, S2, S3, S4, S7 (modèle, services, endpoints staff, tests, migration, commande).
3. Dev-backend : S5 (abonné d'événement).
4. Dev-frontend : parcours ONG (soumettre, état de revue, motif de refus) et file de modération ; S6 (affichage).
5. Relecteur, auditeur-sécurité, QA.

Mise à jour du CDC proposée (diff texte, §3.12, après réponses du client) :
- Ancien : « Chaque campagne est validée par la modération avant publication. »
- Nouveau : « Chaque campagne est validée par la modération avant publication. La validation porte sur la conformité aux règles de la plateforme, jamais sur la fiabilité de la cause. Une modification du contenu sensible (description, utilisation des fonds, image) après publication déclenche une nouvelle revue. L'éligibilité (« vérification validée ») est celle de la synthèse de vérification de l'organisation : toutes les pièces exigées validées et non expirées. » [termes à ajuster selon Q-ECA-01-1, 3 et 4]
