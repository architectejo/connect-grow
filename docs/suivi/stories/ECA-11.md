# ECA-11 — Campagnes ONG : mises à jour, plusieurs photos ou vidéo

Statut : analyse (aucun code). Date : 24/12/2026. Auteur : analyste-fonctionnel.
Réf. : BACKLOG ECA-11, ECA-01, L2-06 ; CDC v1.2 §3.8, §3.12, §3.16, §3.17, §4.1, §4.2, §4.5, §5.8, §9.4 ; dossier client doc01 (NPO-001, NPO-002, TRU-003), doc02 (UF-23), doc03 §13 (TX-NPO), doc05 (CAP-MEDIA-STORAGE), doc06 §12, doc07 §1, §17 à 19, doc10 (NET-01, NET-02, NET-04), doc12 (LEG-NPO-01 à 06, LEG-MIN-04, LEG-PRV-05, 06, 11, 12, LEG-MOD-06), doc13 (`Campaign`, `MediaAsset`), guide des écrans §24 ; règles verrouillées 2, 3, 6, 7, 8, 10, 11, 12.

Méthode : lecture du code et des documents. Aucun test n'a été lancé pour cette analyse. Les noms de routes, de champs, de capacités et de codes d'erreur sont des **propositions** : le chef de projet les fige avant de paralléliser.

---

## 1. Résumé

| ID | Titre | Taille | Dépend de | Bloquée par une réponse ? | Architecte | Designer | Auditeur |
|---|---|---|---|---|---|---|---|
| ECA-11-S0 | Photo actuelle : contrôles, retrait et effacement du fichier (correctif) | Petite | Aucune | Non | Non | Non | **Oui**, léger |
| ECA-11-S1 | Capacités `campaign.*` propres | Petite | Aucune | Non (accord du chef de projet sur un changement de comportement) | Avis court | Non | **Oui** |
| ECA-11-S2a | Mises à jour en texte : publication et lecture (API) | Moyenne | S1 | Non pour développer | **Oui** | Non | **Oui** |
| ECA-11-S2b | Mises à jour : écrans public et ONG | Moyenne | S2a (contrat figé) | Non pour développer ; formule publique : Q-ECA-11-3 | Non | **Oui** | Non |
| ECA-11-S3 | Retrait d'une mise à jour ou d'une photo par le personnel | Petite | S0, S2a | Non | Non | Non | **Oui** |
| ECA-11-S4a | Plusieurs photos sur une campagne (API) | Moyenne | S0, S1 | Développement non ; **mise en service : Q-ECA-11-2** | Avis court | Non | **Oui** |
| ECA-11-S4b | Plusieurs photos : écrans | Moyenne | S4a (contrat figé) ; composants de dev-A | Même réserve | Non | Oui, léger | Non |
| ECA-11-S5 | Photos dans une mise à jour | Petite | S2b, S4b | Même réserve | Non | Non | **Oui**, léger |
| ECA-11-S6 | Lien vidéo externe | Petite | S1 | Développement non ; **mise en service : Q-ECA-11-4** | Non | Oui, léger | **Oui** |

Ordre recommandé : **S0 → S1 → S2a → S2b et S3 en parallèle → S4a → S4b → S5 → S6** (détail au §7).

Pourquoi les mises à jour avant les photos : elles figurent dans le CDC **et** dans le dossier client (NPO-002), et une mise à jour en texte seul ne dépend pas de la question des photos de mineurs.

Trois points à retenir :

- **Aucune story n'a besoin d'une réponse pour être développée.** Deux réponses conditionnent la mise en service (Q-ECA-11-2 et Q-ECA-11-4).
- **La collecte réelle reste fermée** tant que L2-06 (validation juridique) n'est pas levée. ECA-11 n'y change rien.
- **S3 doit être livrée avant l'ouverture au public.** Sans revue préalable des mises à jour, c'est le seul moyen de retirer un contenu.

---

## 2. État actuel

| Sujet | Ce qui existe | Ce qui manque réellement |
|---|---|---|
| Mises à jour de l'ONG | Rien : ni modèle, ni route, ni écran. `Campaign` n'a que `description` et `funds_use`, réécrits sur place | Objet daté, liste publique, publication, correction, retrait. doc13 ne définit pas cette entité : le modèle est à créer |
| Photos | Une seule, facultative : `Campaign.image` (`backend/apps/campaigns/models.py`, l. 66) | Galerie, ordre, choix de la principale, maximum réglable |
| Vidéo | Rien, nulle part dans la plateforme | Voir §4 |
| Retrait d'une photo | Impossible après clôture ou suspension : `update_campaign` répond 409 `campaign_not_editable` (`services.py`, l. 204). Aucun geste de retrait dans `CampaignForm.tsx` | Retrait possible en `DRAFT`, `ACTIVE` et `CLOSED`, sauf si le personnel a suspendu ou clôturé la campagne (audit du 25/12/2026) |
| Droits | Capacités empruntées : `org.edit_profile` (écrire, lire les donateurs), `offer.view_internal` (lire) | Capacités `campaign.*`, comme `event.*` depuis ECA-06-S3 |
| Modération | Suspendre, reprendre ou clôturer **toute** la campagne (`staff_suspend`, `staff_reinstate`, `staff_close`) | Retirer un seul contenu |

### Ce qui se réutilise

| Besoin | Existant | Remarque |
|---|---|---|
| Texte daté, borné, plafonné par jour | `Post` et `FollowSettings` dans `backend/apps/follows/` (`create_post`, `delete_post`, `max_posts_per_day`, 429 `post_limit_reached`) | Le brief cite `backend/apps/social/`. Ce module ne gère que la diffusion Facebook. Voir C7 |
| Galerie | `OfferImage`, `add_offer_images`, `delete_offer_image` dans `backend/apps/marketplace/` | Modèle à **imiter**, pas à importer : un module n'importe pas les modèles d'un autre |
| Effacement du fichier | Récepteurs `post_delete` et `_delete_file_after_commit` de la marketplace | Même remarque |
| Traitement des images | `backend/apps/common/images.py` : taille (5 Mo), 16 Mpx, WebP, métadonnées et GPS retirés | Utilisable tel quel |
| Idempotence | `idempotency_key`, `replayed` dans `backend/apps/payments/api_helpers.py` | Déjà utilisé pour les dons |
| Choix et affichage des photos | `PhotoPicker.tsx`, `PostGallery.tsx`, `lib/image.ts` | Composants de dev-A, liés aux offres : à rendre génériques (§7) |

### Pourquoi ne pas publier les mises à jour dans le fil de l'organisation

Le fil (`Post`) n'est rattaché à aucune campagne et reste ouvert à l'éditeur (`offer.edit`). Une mise à jour de campagne se lit sur la fiche, suit l'état de la campagne et engage l'ONG envers ses donateurs. Recommandation : un objet propre dans `campaigns`. L'architecte confirme.

### Points déjà en place, à ne pas régresser

- Un don n'est confirmé que par l'événement de paiement signé. Rien dans ECA-11 ne touche `Donation`.
- Brouillons et campagnes suspendues : 404 au public.
- Aucune liste publique de donateurs. Un don anonyme le reste, même pour l'ONG.
- Nombre constant de requêtes sur la liste publique. L'accueil (PERF-1b, dev-A) dépend de la forme de la carte.
- Facebook et l'aperçu de partage lisent `Campaign.image` et `description`.

### Défauts constatés à la lecture (à reproduire, traités par S0)

- `CampaignInput.image` n'appelle ni `validate_image_upload_size` ni `validate_image_pixels`. Le plafond de 5 Mo n'est donc pas appliqué. Une image de plus de 16 Mpx ou d'un format refusé donne probablement une erreur 500 au lieu d'un 400.
- Une photo remplacée ou retirée laisse l'ancien fichier dans le stockage public. Son adresse directe continue de répondre.

---

## 3. Conformité

| Règle ou source | Constat | Conséquence pour les stories |
|---|---|---|
| Règle 2 : permission ≠ plan | doc05 admet une capacité média supérieure par plan | Limites identiques pour toutes les ONG. Test avec et sans plan payant (S1) |
| Règle 3 : vérification | Une mise à jour est une déclaration de l'ONG. Connecte+ ne contrôle ni les faits ni l'usage des fonds | Mention fixe, vocabulaire interdit, aucun badge accolé à une mise à jour (S2b) |
| Règle 6 : aucune commission | Non touchée | Aucune phrase d'ECA-11 ne parle de frais ; aucun service payant n'est créé |
| Règle 7 : paiement confirmé | Une ONG peut écrire « 5 000 $ reçus » dans un texte | La jauge vient des seuls dons `CONFIRMED`. Une mise à jour n'a pas de champ montant et ne modifie aucun total (S2a) |
| Règle 8 : états indépendants | — | Aucun nouveau statut de campagne ou de don (§6) |
| Règle 9 : ni portefeuille ni séquestre | Un compte rendu ne libère aucun fonds | Aucun lien entre mise à jour et reversement |
| Règle 10 : données par finalité | Photos et récits de bénéficiaires, dont des mineurs | S4a : attestation, défaut strict, retrait toujours possible |
| Règle 11 : configurable | Maximum de photos des offres en dur (`MAX_IMAGES_PER_OFFER`) | Toutes les limites d'ECA-11 dans `CampaignsSettings` |
| Règle 12 : journal | — | Codes d'audit au §8 |
| CDC §3.8 : rien sans action de l'utilisateur | Facebook ne part que sur `campaign_published` | Aucune diffusion automatique d'une mise à jour |
| Périmètre V1 | CDC §3.12 et NPO-002 : dans le lot 2 | Conforme. La vidéo n'est citée que par le CDC, avec « ou » |

### Contradictions relevées (non tranchées)

- **C1 — Revue avant publication ou publication directe.** CDC §3.12 : « Chaque campagne est validée par la modération avant publication » et, plus loin, « mises à jour publiées par l'ONG ». Le CDC ne dit pas si une mise à jour, une photo ou un lien ajouté **après** publication repasse en revue. Une ONG pourrait y mettre ce que la revue aurait refusé. Options : (a) publication directe et retrait a posteriori ; (b) revue de chaque ajout ; (c) directe pour le texte, revue pour les photos et la vidéo. Voir Q-ECA-11-1.
- **C2 — Promesse d'impact.** Guide des écrans §24 : « Pas de promesse d'impact non vérifiée ». Or une mise à jour libre est, par nature, une affirmation non vérifiée (« 200 enfants équipés »). Options : (a) mention « non vérifiée » visible ; (b) interdiction de toute affirmation chiffrée, impossible à contrôler automatiquement ; (c) revue humaine. Voir Q-ECA-11-3.
- **C3 — Vidéo.** CDC §3.12 : « photos ou vidéo ». CDC §5.8 et §9.4 ne prévoient que des photos et 5 Go de stockage. Le dossier client ne demande aucune vidéo de campagne. Voir §4 et Q-ECA-11-4.
- **C4 — Mineurs.** doc07 §17 : l'affichage public de données d'enfant est « Jamais ». La politique de confidentialité du dépôt (§10) dit : « Connecte+ est réservé aux personnes majeures. Nous ne collectons pas sciemment de données sur des mineurs. » Or doc03 §13 prévoit les causes Enfance et Éducation, dont les photos montrent souvent des enfants. LEG-MIN-04 est ouvert. Voir Q-ECA-11-2.
- **C5 — Donateurs ou dons.** CDC §3.12 : « nombre de donateurs ». L'API et l'écran affichent un nombre de **dons**. Hors ECA-11 (voir E1).
- **C6 — Capacité empruntée.** L'ADR 0011 définit `PUBLICATION_BLOCK` (« Publication bloquée ») et `PROFILE_EDIT_BLOCK` (« Modification du profil bloquée »). Comme les campagnes utilisent `org.edit_profile`, une ONG dont la **publication** est bloquée peut encore publier une campagne, et une ONG dont le **profil** est bloqué ne le peut pas. S1 corrige ce point, sous réserve d'accord : c'est un changement de comportement.
- **C7 — Emplacement des publications.** Le brief indique `backend/apps/social/`. Le code les place dans `backend/apps/follows/`. Sans conséquence fonctionnelle.
- **C8 — Preuve ou effacement.** Les réponses consolidées du client et doc07 §18 admettent une copie restreinte d'un contenu modéré, pour une durée justifiée. La règle 10 et doc07 demandent une minimisation renforcée pour les données d'enfant. Un même fichier peut relever des deux. Voir Q-ECA-11-10.

### Ce qui dépend d'ECA-01 (non repris ici)

| Point d'ECA-11 | Question ou story d'ECA-01 | Effet |
|---|---|---|
| Revue des ajouts après publication | S4, Q-ECA-01-4 | Si une revue est décidée, la galerie et le lien vidéo rejoignent les champs « sensibles ». Le mécanisme est construit par ECA-01, pas ici |
| Formules publiques | S6, Q-ECA-01-3 | La mention des mises à jour doit être cohérente avec l'avertissement « Connecte+ ne contrôle pas l'usage des fonds après le don » |
| Durées de conservation | Q-ECA-01-9 | Même réponse attendue que Q-ECA-11-10 |

ECA-11 peut être développée **avant** ECA-01. Pour ne pas bloquer la suite, S4a et S6 passent par des fonctions de service uniques, où ECA-01 pourra brancher sa revue.

---

## 4. Vidéo : fichier envoyé ou lien externe ?

Les chiffres sont des ordres de grandeur, à mesurer avant toute décision contraire. Hypothèses : téléphone en 1080p à 30 images par seconde, environ 130 Mo par minute ; version compressée en 720p, environ 11 Mo par minute ; 3G simulée à 1,6 Mbit/s ; photo WebP d'environ 150 Ko.

| Critère | A. Fichier envoyé à Connecte+ | B. Lecteur externe intégré (iframe) | C. Lien sortant, ouvert au clic |
|---|---|---|---|
| CDC | §3.12 l'admet. §5.8 et §9.4 ne le prévoient pas | §3.12 l'admet | §3.12 l'admet |
| Stockage | 5 Go = environ 40 minutes de vidéo brute, ou environ 33 000 photos | Aucun | Aucun |
| Traitement | Conversion et retrait du GPS des fichiers MP4 : outil lourd (ffmpeg), sur un serveur à 2 vCPU, sans Celery. Accord de l'utilisateur requis | Aucun | Aucun |
| Envoi par l'ONG en 3G | Environ 11 minutes pour une minute brute, sans reprise après coupure | Hors Connecte+ | Hors Connecte+ |
| Lecture en 3G | Environ une minute de chargement par minute de vidéo en 720p | Le lecteur se charge même si personne ne clique | Rien n'est chargé avant le clic |
| Vie privée | Bonne : aucun tiers. Mais visages et voix de bénéficiaires hébergés par nous | Mauvaise : requêtes et traceurs vers un tiers dès l'affichage (LEG-PRV-12, LEG-PRV-06). Contredit la politique de confidentialité (§9 : pas de traceurs publicitaires) | Correcte : le tiers ne voit que les personnes qui choisissent d'y aller |
| Modération | Chaque vidéo doit être regardée en entier | Le contenu peut changer après contrôle | Le contenu peut changer après contrôle |
| Compatibilité | Vidéos HEVC des iPhone illisibles sur une partie des Android | Bonne | Bonne |

**Recommandation : C, le lien sortant, livré en dernier (S6).** Il respecte la lettre du CDC (« photos **ou** vidéo »), n'ajoute ni service, ni dépendance, ni coût, et ne dépose aucun traceur sur Connecte+.

**À écarter : B.** Un lecteur « sans cookie » reste un appel à un tiers dès l'affichage.

**A reste possible plus tard**, avec un budget et une décision d'architecture. Rien dans S6 ne l'empêche.

Limites de C à accepter : la vidéo peut être modifiée ou supprimée à la source ; sa description peut appeler à des dons hors de Connecte+ ; la personne quitte le site au moment où elle pourrait donner.

---

## 5. Stories

Termes communs. **Public** : visiteur, connecté ou non. **ONG** : membre agissant pour l'organisation détentrice de la campagne. **Personnel** : équipe de Connecte+ au back-office.

Rôles proposés, identiques à ceux d'aujourd'hui (Q-ECA-11-6) :

| Action | OWNER | ADMIN | Éditeur | Analyste | Membre simple | Autre organisation |
|---|---|---|---|---|---|---|
| Lire l'espace campagnes de l'ONG | Oui | Oui | Oui | Oui | Non | 404 |
| Créer, modifier, publier, publier une mise à jour | Oui | Oui | Non (403) | Non (403) | Non (403) | 404 |
| Retirer une photo ou une mise à jour, clôturer | Oui | Oui | Non (403) | Non (403) | Non (403) | 404 |
| Lire les dons reçus | Oui | Oui | Non (403) | Non (403) | Non (403) | 404 |

---

### ECA-11-S0 — Photo actuelle : contrôles, retrait et effacement du fichier

En tant qu'ONG, je veux un message clair quand ma photo est refusée et pouvoir retirer une photo à tout moment, afin de corriger une erreur sans aide.

Réf. : CDC §4.2 ; doc10 Media ; règle 10 ; lot 2. Applications : `campaigns`, `CampaignForm.tsx`. Taille : petite. Dépend de : rien.

**Règles métier**
- Correctif de l'existant. `qa-testeur` reproduit d'abord les deux défauts du §2.
- Retirer une photo réduit l'exposition : ce geste reste permis après la clôture par l'ONG ou à l'échéance. Il est refusé quand le personnel a suspendu ou clôturé la campagne : la photo peut être la preuve du motif (audit du 25/12/2026).

**Critères d'acceptation**
- [ ] CA-1. Étant donné un fichier image de plus de 5 Mo, quand l'ONG l'envoie, alors la réponse est 400 avec une erreur sur `image`, et rien n'est enregistré.
- [ ] CA-2. Étant donné une image de plus de 16 Mpx, un PDF renommé en `.jpg` ou un fichier tronqué, quand l'ONG l'envoie, alors la réponse est 400 sur `image`, jamais 500.
- [ ] CA-3. Étant donné une photo contenant une position GPS, quand elle est enregistrée, alors le fichier servi ne contient ni EXIF ni GPS.
- [ ] CA-4. Étant donné une campagne avec une photo, quand l'ONG la remplace ou la retire, alors l'ancien fichier est absent du stockage après validation de la transaction. Si la transaction échoue, il est toujours là.
- [ ] CA-5. Étant donné une campagne `CLOSED` par l'ONG ou à son échéance, quand un OWNER retire la photo, alors la réponse est 200. S'il tente d'en envoyer une nouvelle, elle est 409 `campaign_not_editable`. Étant donné une campagne `SUSPENDED`, ou `CLOSED` par le personnel (`closed_by_staff`), le retrait est lui aussi refusé en 409 `campaign_not_editable` et le fichier reste (audit du 25/12/2026).
- [ ] CA-6. Étant donné une campagne sans photo, quand le public ouvre sa fiche, alors un visuel neutre s'affiche, sans image cassée.
- [ ] CA-7. Étant donné un retrait, alors `AuditLog` contient l'auteur, l'action et la campagne.

**Cas limites** : deux envois simultanés (le dernier écrit gagne, aucun fichier orphelin) ; photo retirée alors que Facebook l'a déjà reprise (hors de notre portée, l'aide le dit).

**Hors périmètre** : même défaut dans `follows` et `events` (E5) ; plusieurs photos (S4a).

**Questions ouvertes** : aucune.

---

### ECA-11-S1 — Capacités `campaign.*` propres

En tant que propriétaire d'une ONG, je veux que les droits sur les campagnes soient distincts de ceux du profil, afin qu'une mesure de modération n'ait que l'effet annoncé.

Réf. : CDC §3.12 ; ADR 0006 et 0011 (amendement à prévoir) ; règle 2 ; précédent ECA-06-S3 ; lot 2. Applications : `identity/capabilities.py`, `campaigns`. Taille : petite. Dépend de : rien.

**Règles métier** (proposition, sur le modèle de `event.*`)

| Capacité | Couvre | Rôles | Retirée par |
|---|---|---|---|
| `campaign.view_internal` | Lecture de l'espace campagnes | Tous sauf membre simple | Aucune mesure ciblée |
| `campaign.publish` | Créer, publier, publier ou corriger une mise à jour | OWNER, ADMIN | `PUBLICATION_BLOCK` |
| `campaign.edit` | Modifier un texte de la campagne, ajouter une photo ou un lien, rouvrir les dons | OWNER, ADMIN | `PUBLICATION_BLOCK` |
| `campaign.withdraw` | Clôturer, mettre les dons en pause, retirer une photo, un lien ou une mise à jour | OWNER, ADMIN | Aucune mesure ciblée |
| `campaign.view_donors` | Lire les dons reçus | OWNER, ADMIN | Aucune mesure ciblée |

- `campaign.view_internal` est la seule capacité permise pendant la fermeture (`CLOSING`), comme pour les événements.
- La garde de l'état du compte dans `create_donation` ne change pas : ce n'est pas un droit de l'ONG.

**Critères d'acceptation**
- [ ] CA-1. Étant donné chaque rôle et aucune mesure, quand chaque route existante est appelée, alors le résultat est identique à celui d'avant la story (test en tableau, rôle par route).
- [ ] CA-2. Étant donné une ONG sous `PUBLICATION_BLOCK`, quand un OWNER crée ou publie une campagne, alors la réponse est 403 avec le code de mesure déjà utilisé par les offres.
- [ ] CA-3. Étant donné la même ONG, quand un OWNER clôture une campagne, met les dons en pause ou retire la photo, alors l'action réussit.
- [ ] CA-4. Étant donné une ONG sous `PROFILE_EDIT_BLOCK` seulement, quand un OWNER modifie une campagne, alors l'action réussit.
- [ ] CA-5. Étant donné une ONG en `CLOSING`, alors la lecture interne répond 200 et toute écriture est refusée.
- [ ] CA-6. Étant donné deux ONG identiques, l'une avec un plan payant, alors leurs droits sur les campagnes sont identiques.
- [ ] CA-7. Le test existant qui classe toute capacité passe avec les cinq nouvelles.

**Cas limites** : changement de rôle pendant l'écriture (autorisation refaite sous transaction, déjà en place) ; organisation qui n'est plus de type ONG (403 `ngo_required` conservé, retraits permis) ; organisation en `CLOSING` ou sous suspension totale : l'ONG ne peut plus rien retirer elle-même, le personnel le fait (S3).

**Hors périmètre** : ouvrir ces droits à l'éditeur (Q-ECA-11-6) ; droits du personnel (S3, ECA-01).

**Questions ouvertes** : accord du **chef de projet** (pas du client) sur CA-2 et CA-4, qui changent le comportement actuel (C6).

---

### ECA-11-S2a — Mises à jour en texte : publication et lecture (API)

En tant qu'ONG, je veux publier des nouvelles datées de ma campagne, afin d'informer les donateurs de son avancement.

Réf. : CDC §3.12 ; NPO-002, UF-23 étape 5 ; NET-02 ; règles 3, 7, 8, 10, 11, 12 ; lot 2. Applications : `campaigns`. Taille : moyenne. Dépend de : S1.

**Règles métier**
- Une mise à jour appartient à une campagne : texte brut, date de publication, date de correction éventuelle. Pas de titre, pas de montant.
- Publication possible en `ACTIVE` et en `CLOSED`, pour rendre compte après la collecte (Q-ECA-11-5). Refusée en `DRAFT`, en `SUSPENDED` et après une clôture par le personnel (`closed_by_staff`).
- Réglages dans `CampaignsSettings` (règle 11), valeurs proposées : `update_max_length` 2 000 caractères ; `max_updates_per_day` 5 par campagne sur 24 heures glissantes.
- Une correction affiche sa date. Une suppression retire la mise à jour du public (Q-ECA-11-7).
- Une mise à jour ne modifie ni la jauge, ni le nombre de dons, ni un statut, ni la date de fin.
- Le texte passe le contrôle de mots interdits déjà utilisé par `_check_content`.

**Contrat proposé**

| Route (sous `/api/v1/`) | Accès | Réponses |
|---|---|---|
| `GET campaigns/<id>/updates/` | Public | 200 paginé, du plus récent au plus ancien : `id`, `body`, `published_at`, `edited_at` ; 404 |
| `POST campaigns/manage/<id>/updates/` | `campaign.publish`, en-tête `Idempotency-Key` | 201 ; 200 si rejeu ; 400, 403, 404, 409, 429 |
| `PATCH campaigns/manage/<id>/updates/<update_id>/` | `campaign.publish` | 200 ; 400, 403, 404, 409 |
| `DELETE campaigns/manage/<id>/updates/<update_id>/` | `campaign.withdraw` | 204 ; 403, 404 |

Codes proposés : `campaign_updates_not_allowed` (409, état de la campagne), `campaign_update_limit_reached` (429, comme `post_limit_reached`).

**Critères d'acceptation**
- [ ] CA-1. Étant donné une campagne `ACTIVE`, quand un OWNER publie un texte valide, alors la réponse est 201 et la mise à jour est première dans la liste publique.
- [ ] CA-2. Étant donné une campagne `CLOSED` par l'ONG ou à son échéance, quand un ADMIN publie, alors la réponse est 201. Si la clôture vient du personnel, elle est 409.
- [ ] CA-3. Étant donné une campagne `DRAFT` ou `SUSPENDED`, quand un OWNER publie, alors la réponse est 409 `campaign_updates_not_allowed` et rien n'est enregistré.
- [ ] CA-4. Étant donné un éditeur, un analyste ou un membre simple, quand il publie, alors 403. Étant donné un membre d'une autre organisation, alors 404.
- [ ] CA-5. Étant donné un texte vide, fait d'espaces, trop long d'un caractère ou contenant un terme interdit, alors 400 sur `body`.
- [ ] CA-6. Étant donné la même clé d'idempotence et le même texte, quand la requête est renvoyée, alors 200 avec la même mise à jour ; il n'y en a qu'une en base. Avec la même clé et un autre texte : 409 `idempotency_conflict`.
- [ ] CA-7. Étant donné `max_updates_per_day` à 5 et cinq mises à jour en 24 heures, quand l'ONG en publie une sixième, alors 429. Supprimer une mise à jour ne libère pas de place. Changer le réglage change la limite sans redéploiement.
- [ ] CA-8. Étant donné une campagne non publique (brouillon, suspendue, organisation masquée), quand le public demande ses mises à jour, alors 404, identique à une campagne inexistante.
- [ ] CA-9. La réponse publique ne contient ni auteur, ni identifiant de membre, ni donnée de donateur.
- [ ] CA-10. Étant donné une publication, une correction ou une suppression, alors le total confirmé, le nombre de dons et le statut de la campagne sont inchangés.
- [ ] CA-11. Étant donné une correction, alors `published_at` ne change pas et `edited_at` est renseigné. Un texte identique ne crée ni date de correction ni trace.
- [ ] CA-12. Étant donné une suppression, alors la mise à jour est absente de la liste publique dès la requête suivante, y compris si la campagne est `SUSPENDED`.
- [ ] CA-13. Le nombre de requêtes de la liste publique des **campagnes** et la forme de sa carte sont inchangés. La liste des mises à jour s'exécute en un nombre constant de requêtes, que la page contienne 1 ou 20 éléments.
- [ ] CA-14. Chaque écriture laisse une trace d'audit (§8), sans le texte.

**Cas limites**
- Campagne arrivée à échéance mais pas encore passée en `CLOSED` par le cron : publication permise.
- Suspension par le personnel pendant l'envoi : l'état relu sous verrou décide.
- Deux publications simultanées à la limite : une seule passe.
- Interrupteur `campaigns` coupé : lecture inchangée, publication refusée 403 `feature_disabled`. Le retrait devrait rester possible (demande à dev-A, §7).
- Organisation dormante : mêmes règles que la campagne elle-même.

**Hors périmètre** : photos (S5) ; vidéo (S6) ; notification (Q-ECA-11-8) ; commentaires du public ; revue préalable (ECA-01) ; publication automatique sur Facebook ; mises à jour programmées ; brouillons de mise à jour.

**Questions ouvertes** : Q-ECA-11-1, 5, 6, 7, 8, 9, 10. Aucune n'empêche de commencer.

---

### ECA-11-S2b — Mises à jour : écrans public et ONG

En tant que visiteur, je veux lire les nouvelles d'une campagne et savoir d'où elles viennent, afin de décider en connaissance de cause.
En tant qu'ONG, je veux écrire, corriger et retirer une mise à jour depuis mon téléphone, afin de tenir ma campagne à jour malgré un réseau faible.

Réf. : CDC §3.12, §4.4 ; guide des écrans §24 ; NET-01 ; doc07 §19 ; règle 3 ; lot 2. Applications : `CampaignDetail.tsx`, `CampaignsManage.tsx`, `hooks/use-campaigns.ts`, `fr-giving.ts`. Taille : moyenne. Dépend de : S2a.

**Règles métier**
- Mention fixe, toujours visible au-dessus de la liste : « Informations fournies par <nom de l'ONG>. Connecte+ ne les a pas vérifiées. » (Q-ECA-11-3).
- Mots interdits dans les textes d'interface de cette section : « vérifié », « approuvé », « certifié », « garanti », « recommandé », « sûr », sauf dans la mention négative ci-dessus.
- Aucun badge de vérification dans la section, même si l'ONG en a un sur son profil.
- Les adresses web et les numéros du texte ne sont pas cliquables.

**Critères d'acceptation**
- [ ] CA-1. Étant donné une campagne avec des mises à jour, quand le public ouvre la fiche, alors il voit une section « Nouvelles de la campagne », la mention fixe, puis chaque texte avec sa date complète.
- [ ] CA-2. Étant donné une mise à jour corrigée, alors « Modifiée le <date> » s'affiche.
- [ ] CA-3. Étant donné aucune mise à jour, alors la section affiche « Aucune nouvelle publiée pour le moment. », sans reproche ni alerte.
- [ ] CA-4. Étant donné un texte contenant `<b>`, `<script>` ou `https://exemple.org`, alors il s'affiche tel quel : aucun HTML interprété, aucun lien créé.
- [ ] CA-5. Étant donné un échec de chargement des mises à jour, alors le reste de la fiche et le formulaire de don restent utilisables ; la section montre un message et un bouton « Réessayer ».
- [ ] CA-6. Étant donné une ONG qui écrit, quand le réseau tombe à l'envoi, alors le texte reste dans le champ, un message le dit, et un nouvel envoi n'en crée pas deux (même clé d'idempotence).
- [ ] CA-7. Étant donné une erreur 400, 403, 409 ou 429, alors un message en français propre à chaque code s'affiche. Aucun code technique n'est montré.
- [ ] CA-8. Étant donné un retrait, alors une confirmation est demandée. Elle dit que la mise à jour disparaîtra de la page publique.
- [ ] CA-9. Étant donné un éditeur ou un analyste, alors il lit les mises à jour dans l'espace de l'ONG, sans bouton d'écriture.
- [ ] CA-10. Étant donné une campagne en brouillon ou suspendue, alors le formulaire est absent et une phrase explique pourquoi.
- [ ] CA-11. Tout le parcours se fait au clavier ; le compteur de caractères et les erreurs sont annoncés aux lecteurs d'écran ; aucun défilement horizontal à 360 px de large.
- [ ] CA-12. Tous les textes passent par l'i18n. Un test vérifie que les mots interdits sont absents des clés de la section, hors mention fixe.
- [ ] CA-13. Les réponses de l'espace ONG ne sont jamais mises en cache par le service worker (test de `cache-rules.ts`).

**Cas limites** : texte d'un seul mot de 500 caractères (retour à la ligne) ; plus d'une page de mises à jour (bouton « Voir plus ») ; ONG au nom de 150 caractères ; campagne close.

**Hors périmètre** : fil global des mises à jour ; affichage sur l'accueil ou les cartes ; partage d'une mise à jour isolée.

**Questions ouvertes** : Q-ECA-11-3. Le designer place la section par rapport au formulaire de don.

---

### ECA-11-S3 — Retrait d'une mise à jour ou d'une photo par le personnel

En tant que membre du personnel, je veux retirer un seul contenu d'une campagne, afin de protéger une personne ou de faire cesser une tromperie sans suspendre toute la collecte.

Réf. : CDC §3.17 ; doc07 §18 ; MOD-01 à 03 ; LEG-MOD-01 ; règles 10 et 12 ; lot 2. Applications : `campaigns` (routes `staff/`), back-office. Taille : petite. Dépend de : S0, S2a ; étendue à la galerie par S4a.

**Règles métier**
- Retrait **a posteriori**. Ce n'est pas la revue préalable d'ECA-01.
- Droit : `campaigns.change_campaign`, déjà utilisé pour suspendre une campagne. Aujourd'hui, seule la « Modération financière » l'a (voir E8).
- Un motif pris dans une liste est obligatoire. L'ONG voit le motif, jamais le nom de l'agent.
- L'ONG ne peut pas remettre en ligne un contenu retiré par le personnel. Elle peut en publier un autre.
- Le retrait ne change ni le statut de la campagne ni les dons.

**Critères d'acceptation**
- [ ] CA-1. Étant donné un agent autorisé et un motif, quand il retire une mise à jour, alors elle est absente de la page publique à la requête suivante.
- [ ] CA-2. Étant donné un agent sans ce droit, alors 403 `DENY_PERMISSION`. Étant donné un motif absent ou inconnu, alors 400.
- [ ] CA-3. Étant donné une mise à jour déjà retirée, quand un agent recommence, alors 200 sans nouvelle trace.
- [ ] CA-4. Étant donné un retrait, quand l'ONG ouvre son espace, alors elle voit « Retirée par Connecte+ », la date et le motif. Une tentative de correction répond 409.
- [ ] CA-5. Étant donné le retrait de la photo principale, alors la fiche, la liste et l'aperçu de partage n'y font plus référence, et le fichier est effacé du stockage (sous réserve de Q-ECA-11-10).
- [ ] CA-6. Étant donné un retrait, alors total, nombre de dons et statut sont inchangés.
- [ ] CA-7. `AuditLog` contient l'agent, la cible et le code du motif, sans texte ni adresse du fichier.
- [ ] CA-8. Le retrait fonctionne quand l'interrupteur `campaigns` est coupé et quand la campagne est `CLOSED` ou `SUSPENDED`.

**Cas limites** : l'ONG supprime pendant que l'agent retire (un seul état final, deux traces au plus) ; une photo peut rester jusqu'à 30 jours sur l'appareil de ceux qui l'ont déjà vue (E6).

**Hors périmètre** : signalement d'une campagne par le public (E3) ; sanction de l'ONG ; recours.

**Questions ouvertes** : Q-ECA-11-10. Liste des motifs : à aligner sur Q-ECA-01-7 ; liste provisoire réglable au back-office.

---

### ECA-11-S4a — Plusieurs photos sur une campagne (API)

En tant qu'ONG, je veux présenter ma campagne avec plusieurs photos, afin de montrer le lieu, l'équipe et l'avancement.

Réf. : CDC §3.12, §4.2 ; NET-04 ; LEG-MIN-04 ; règles 2, 10, 11, 12 ; lot 2. Applications : `campaigns`. Taille : moyenne. Dépend de : S0, S1.

**Règles métier**
- Modèle, à confirmer par l'architecte. Option A (recommandée) : garder `Campaign.image` comme photo principale et ajouter une table de galerie. Carte, accueil, Facebook et aperçu de partage restent inchangés. Option B : toutes les photos dans une table, la première étant la principale. Plus homogène, mais touche ces quatre lecteurs.
- Maximum réglable `max_photos_per_campaign`, principale comprise. Valeur proposée : 8, comme les offres. Le même pour toutes les ONG, sans lien avec un plan.
- Envoi photo par photo : une coupure ne fait perdre que la photo en cours.
- Ajout permis en `DRAFT` et `ACTIVE`. Refusé en `CLOSED` et `SUSPENDED`. **Retrait permis dans tous les états.**
- **Attestation obligatoire** à chaque ajout, y compris pour la photo principale. Version du texte, date et auteur sont conservés. Défaut strict en attendant Q-ECA-11-2 : aucune photo où un mineur est reconnaissable ; accord des adultes reconnaissables ; pas de nom, d'âge, d'adresse ni de document visible d'un bénéficiaire.
- Pas de détection automatique de visages : ce serait un traitement biométrique, hors périmètre.

**Contrat proposé**

| Route (sous `/api/v1/campaigns/`) | Accès | Réponses |
|---|---|---|
| `GET <id>/` | Public | Champ ajouté `photos` : `id`, `url`, `order` ; `image` conservé |
| `POST manage/<id>/photos/` (une photo, `attestation_version`) | `campaign.edit`, `Idempotency-Key` | 201 ; 200 si rejeu ; 400, 403, 404, 409 |
| `PATCH manage/<id>/photos/order/` (liste complète des identifiants) | `campaign.edit` | 200 ; 400, 409 |
| `DELETE manage/<id>/photos/<photo_id>/` | `campaign.withdraw` | 204 ; 403, 404 |

Codes proposés : `photo_limit_reached` (409, avec le maximum), `attestation_required` (400), `attestation_outdated` (409).

**Critères d'acceptation**
- [ ] CA-1. Étant donné trois photos, quand le public ouvre la fiche, alors l'API les renvoie dans l'ordre choisi, la principale en premier.
- [ ] CA-2. Étant donné un maximum de 8 et huit photos, quand l'ONG en ajoute une, alors 409 `photo_limit_reached`. Si le réglage descend à 5, les huit restent visibles et tout ajout est refusé.
- [ ] CA-3. Étant donné deux envois simultanés à une place de la limite, alors une seule photo est ajoutée.
- [ ] CA-4. Étant donné un envoi sans attestation, alors 400 `attestation_required`. Avec une version périmée : 409 `attestation_outdated`. Rien n'est enregistré dans les deux cas.
- [ ] CA-5. Étant donné un ajout réussi, alors la version de l'attestation, la date et le membre sont conservés, visibles du personnel et absents de l'API publique.
- [ ] CA-6. Étant donné un fichier refusé (taille, pixels, format, fichier tronqué), alors 400 sur le champ ; aucune ligne ni fichier créé.
- [ ] CA-7. Étant donné une photo avec EXIF et GPS, alors le fichier servi n'en contient plus. Le nom du fichier d'origine n'apparaît ni dans l'adresse ni dans l'API.
- [ ] CA-8. Étant donné un retrait dans n'importe quel état de la campagne, alors 204 et le fichier est effacé après la transaction.
- [ ] CA-9. Étant donné le retrait de la photo principale, alors la suivante la remplace. S'il n'en reste aucune, le visuel neutre s'affiche.
- [ ] CA-10. Étant donné une liste d'ordre incomplète, en double ou contenant la photo d'une autre campagne, alors 400 et l'ordre est inchangé.
- [ ] CA-11. Étant donné la même clé d'idempotence, quand l'envoi est rejoué, alors une seule photo existe.
- [ ] CA-12. La carte publique (liste et accueil) garde les mêmes champs et le même nombre de requêtes. Les photos supplémentaires n'apparaissent que sur la fiche.
- [ ] CA-13. Une campagne existante avec une photo s'affiche comme avant la migration, sans attestation rétroactive.
- [ ] CA-14. Ajout, retrait et changement d'ordre sont journalisés (§8). Le personnel peut retirer une photo de la galerie (S3 étendue).

**Cas limites** : campagne clôturée pendant l'envoi (409) ; ONG sous `PUBLICATION_BLOCK` (ajout refusé, retrait permis) ; photos déjà en ligne sans attestation (visibles du personnel comme telles) ; organisation effacée (E7).

**Hors périmètre** : légendes et texte alternatif saisis par l'ONG ; floutage intégré ; plusieurs tailles d'image (E4) ; revue des photos ajoutées (ECA-01-S4).

**Questions ouvertes** : **Q-ECA-11-2 bloque la mise en service**. Q-ECA-11-1, 9 et 10 ne bloquent pas.

---

### ECA-11-S4b — Plusieurs photos : écrans

En tant qu'ONG, je veux ajouter, ordonner et retirer mes photos depuis un téléphone, afin de préparer ma campagne même avec un réseau faible.
En tant que visiteur, je veux parcourir les photos sans charger ce que je ne regarde pas, afin d'économiser mon forfait.

Réf. : CDC §2.2, §4.1, §4.5 ; NET-04 ; guide des écrans §24 ; lot 2. Applications : `CampaignForm.tsx`, `CampaignEditor.tsx`, `CampaignDetail.tsx`. Taille : moyenne. Dépend de : S4a ; `PhotoPicker` et `PostGallery` rendus génériques par dev-A.

**Critères d'acceptation**
- [ ] CA-1. Étant donné une photo choisie, alors elle est réduite sur l'appareil avant l'envoi (`compressImage` : 1 600 px, WebP) et un aperçu s'affiche.
- [ ] CA-2. Étant donné cinq photos dont la troisième échoue, alors les quatre autres sont enregistrées ; la troisième affiche « Échec » et un bouton « Réessayer » qui ne renvoie qu'elle.
- [ ] CA-3. Étant donné la case d'attestation non cochée, alors l'envoi est impossible et le texte dit pourquoi. La case n'est jamais cochée d'avance.
- [ ] CA-4. Étant donné le maximum atteint, alors l'ajout est désactivé et la limite affichée vient de l'API, pas du code.
- [ ] CA-5. Étant donné une photo, alors l'ONG peut la définir comme principale, la déplacer et la retirer à la souris, au doigt et au clavier.
- [ ] CA-6. Étant donné une campagne close ou suspendue, alors seul le retrait est proposé.
- [ ] CA-7. Étant donné la fiche publique, alors à l'ouverture seule la photo principale est demandée au réseau ; les autres le sont au défilement ou au changement de vue (test sur les requêtes).
- [ ] CA-8. Chaque photo a un texte alternatif « Photo n sur N de la campagne <titre> ». La visionneuse se ferme avec Échap et rend le focus.
- [ ] CA-9. Étant donné une photo impossible à charger, alors un visuel neutre la remplace, sans décaler la page.
- [ ] CA-10. Le choix et la visionneuse des **offres** gardent leur comportement (tests existants verts).

**Cas limites** : une seule photo (pas de flèches) ; photo en portrait ; format HEIC non lisible par le navigateur (message clair, pas d'envoi) ; page fermée pendant un envoi (les photos déjà enregistrées restent).

**Hors périmètre** : recadrage et retouche ; envoi en arrière-plan une fois la page fermée.

**Questions ouvertes** : texte de l'attestation (Q-ECA-11-2).

---

### ECA-11-S5 — Photos dans une mise à jour

En tant qu'ONG, je veux joindre quelques photos à une nouvelle, afin de montrer l'avancement.

Réf. : CDC §3.12 ; guide des écrans §24 ; règles 10 et 11 ; lot 2. Applications : `campaigns`, écrans de S2b. Taille : petite. Dépend de : S2b, S4b.

**Règles métier**
- Maximum réglable `max_photos_per_update`, valeur proposée : 4. Mêmes contrôles et même attestation que S4a.
- Texte et photos sont publiés **ensemble ou pas du tout**. Une mise à jour sans texte est refusée.

**Critères d'acceptation**
- [ ] CA-1. Étant donné un texte et trois photos dont une invalide, quand l'ONG publie, alors 400 ; ni la mise à jour ni aucun fichier n'est conservé. Le texte et les photos valides restent dans le formulaire.
- [ ] CA-2. Étant donné une mise à jour supprimée par l'ONG ou retirée par le personnel, alors ses fichiers sont effacés du stockage (réserve : Q-ECA-11-10).
- [ ] CA-3. Étant donné une photo retirée d'une mise à jour déjà publiée, alors le texte reste et « Modifiée le » s'affiche.
- [ ] CA-4. Étant donné une page de 20 mises à jour avec 4 photos chacune, alors le nombre de requêtes SQL est le même qu'avec une seule.
- [ ] CA-5. Étant donné des photos sans attestation, alors 400 `attestation_required`. Une mise à jour sans photo n'exige aucune attestation.
- [ ] CA-6. Les photos des mises à jour ne comptent pas dans le maximum de la galerie, n'apparaissent pas sur la carte et ne servent pas à l'aperçu de partage.

**Cas limites** : rejeu après coupure (aucun doublon de photo) ; poids total de l'envoi (4 photos déjà réduites sur l'appareil).

**Hors périmètre** : ajout de photos à une mise à jour déjà publiée ; vidéo dans une mise à jour.

**Questions ouvertes** : Q-ECA-11-2 (même réserve de mise en service), Q-ECA-11-9.

---

### ECA-11-S6 — Lien vidéo externe

En tant qu'ONG, je veux indiquer l'adresse d'une vidéo déjà en ligne, afin de présenter ma cause sans l'envoyer à Connecte+.

Réf. : CDC §3.12 ; LEG-PRV-06, LEG-PRV-12 ; règles 10 et 11 ; comparaison au §4 ; lot 2. Applications : `campaigns`, écrans. Taille : petite. Dépend de : S1.

**Règles métier**
- Un seul lien par campagne, facultatif. Aucun dans les mises à jour.
- `https` seulement, vers un domaine de la liste `video_link_domains` de `CampaignsSettings`. Comparaison exacte de l'hôte. **Liste vide = fonction fermée** : c'est la valeur livrée tant que Q-ECA-11-4 est ouverte.
- Le serveur ne contacte jamais l'adresse : ni titre, ni miniature, ni suivi de redirection.
- Aucun lecteur intégré, aucune miniature du tiers.

**Critères d'acceptation**
- [ ] CA-1. Étant donné `video.exemple.org` dans la liste, quand l'ONG enregistre `https://video.exemple.org/abc`, alors 200 et la fiche montre « Voir la vidéo sur video.exemple.org ».
- [ ] CA-2. Étant donné `http://`, `javascript:`, une adresse avec identifiants (`https://x@hote`), un port explicite, un sous-domaine non listé ou `video.exemple.org.pirate.com`, alors 400 sur `video_url`.
- [ ] CA-3. Étant donné la fiche ouverte sans clic, alors aucune requête ne part vers le domaine de la vidéo (test réseau), et la page ne contient aucun `iframe`.
- [ ] CA-4. Étant donné un clic, alors un avertissement dit que l'on quitte Connecte+, que ce site a ses propres règles et que la vidéo consomme des données. Deux choix : « Continuer » et « Rester ».
- [ ] CA-5. Étant donné « Continuer », alors un nouvel onglet s'ouvre avec `rel="noopener noreferrer nofollow"`.
- [ ] CA-6. Étant donné une liste vide, alors le champ est absent du formulaire, l'API refuse un lien (400) et aucun lien n'est affiché.
- [ ] CA-7. Étant donné un domaine retiré de la liste, alors les liens existants vers ce domaine ne sont plus affichés au public. Ils réapparaissent si le domaine est remis.
- [ ] CA-8. Le retrait du lien est permis dans tous les états, à l'ONG comme au personnel. L'ajout suit les règles des photos.
- [ ] CA-9. L'ajout, le changement et le retrait sont journalisés, sans l'adresse complète (hôte seulement).

**Cas limites** : vidéo supprimée à la source (la plateforme ne le sait pas) ; adresse de plus de 500 caractères (400) ; mode hors ligne (bouton désactivé avec explication).

**Hors périmètre** : fichier vidéo ; lecteur intégré ; miniature ; contrôle du contenu de la vidéo.

**Questions ouvertes** : **Q-ECA-11-4 bloque la mise en service** (domaines autorisés). L'attestation de S4a doit-elle couvrir la vidéo ? Recommandé : oui, même texte (Q-ECA-11-2).

---

## 6. États : ce qui reste indépendant (règle 8)

| Objet | États | Ce qu'ECA-11 ne fait jamais |
|---|---|---|
| Campagne | `DRAFT`, `ACTIVE`, `CLOSED`, `SUSPENDED` (inchangés) | Changer de statut à cause d'une mise à jour, d'une photo ou d'un retrait |
| Don, paiement, remboursement | Inchangés | Dépendre d'une mise à jour. L'absence de nouvelles ne bloque ni don ni reversement |
| Mise à jour | Publiée ; supprimée par l'ONG ; retirée par le personnel | Modifier la jauge ou un total |
| Photo | Présente ou retirée | Porter un état de vérification |
| Revue de modération | Champ séparé, défini par ECA-01 | Être créée ou simulée ici |

---

## 7. Ordre, parallélisme et conflits de fichiers

1. **S0** et **S1** d'abord. S0 peut partir tout de suite. S1 modifie `identity/capabilities.py` : une seule story à la fois sur ce fichier.
2. **S2a**, puis **S2b** et **S3** en parallèle une fois le contrat figé.
3. **S4a** après S2a : les deux ajoutent une migration à `campaigns`. Ne pas les mener en parallèle.
4. **S4b** quand les composants génériques sont disponibles, puis **S5**.
5. **S6** en dernier. Elle peut être abandonnée sans effet sur le reste.

Livraison utile minimale : S0, S1, S2a, S2b, S3.

Coordination avec ECA-01 : les deux chantiers modifient `campaigns/services.py`, `models.py` et la fiche publique. Ne pas les mener en parallèle.

### Demandes à dev-A (à relayer dans `message.md`, non écrites ici)

| Fichier ou module | Demande | Pour |
|---|---|---|
| `platform_core/features.py` | Laisser passer les retraits (`DELETE`) de `campaigns` quand l'interrupteur est coupé. Aujourd'hui `allow_delete` n'est pas activé. Dans S0, le retrait passe par la modification de la campagne (`PATCH`) : il reste bloqué par l'interrupteur jusqu'à la route `DELETE` de S4a | S2a, S4a |
| `components/post-editor/PhotoPicker.tsx`, `components/post/PostGallery.tsx` | Rendre génériques : maximum en paramètre, pas de type `Post` | S4b, S5 |
| `common/tests.py` (`EXPECTED_PUBLIC`) | Ajouter la route publique des mises à jour | S2a |
| `common/demo_giving.py`, semis de démonstration | Mises à jour et galerie fictives, sans visage réel ni mineur | S2b, S4b |
| `moderation` (`TARGET_RESOLVERS`) | Rendre campagnes et mises à jour signalables (E3) | Après S3 |
| `setup_roles` | Droits sur `CampaignsSettings` et `campaigns.change_campaign` (E8) | S3 |
| `home` (PERF-1b) | Aucune modification : la carte de campagne garde sa forme | Information |

---

## 8. Journalisation (règle 12)

| Code proposé | Quand | Détails permis |
|---|---|---|
| `CAMPAIGN_UPDATE_PUBLISHED` | Publication | Longueur, nombre de photos |
| `CAMPAIGN_UPDATE_EDITED` | Correction | Noms des champs |
| `CAMPAIGN_UPDATE_DELETED` | Suppression par l'ONG | Âge en jours |
| `CAMPAIGN_UPDATE_REMOVED_BY_STAFF` | Retrait par le personnel | Code du motif |
| `CAMPAIGN_PHOTO_ADDED` | Ajout | Version de l'attestation |
| `CAMPAIGN_PHOTO_DELETED` | Retrait par l'ONG | Principale ou non |
| `CAMPAIGN_PHOTO_REMOVED_BY_STAFF` | Retrait par le personnel | Code du motif |
| `CAMPAIGN_PHOTOS_REORDERED` | Nouvel ordre ou nouvelle principale | Nombre de photos |
| `CAMPAIGN_VIDEO_LINK_CHANGED` | Ajout, changement, retrait | Hôte seulement |

Jamais dans le journal : le texte d'une mise à jour, une donnée de bénéficiaire, l'adresse d'un fichier. La modification de `CampaignsSettings` est journalisée comme les autres réglages.

---

## 9. Questions au client

Deux questions bloquent la **mise en service** d'une partie (marquées ■). Aucune ne bloque le développement.

| ID | Question | Recommandation | Comportement par défaut sans réponse |
|---|---|---|---|
| Q-ECA-11-1 | Une mise à jour, une photo ou un lien ajouté **après** la publication doit-il être examiné avant d'être visible (C1) ? | Texte : publication directe, retrait a posteriori. Photos et vidéo : même traitement que `image` dans Q-ECA-01-4 | Publication directe de tous les ajouts. Le personnel peut retirer (S3). À revoir quand ECA-01 est tranchée |
| ■ Q-ECA-11-2 | Peut-on montrer des bénéficiaires, et des mineurs ? Avec quel accord, donné par qui, et quelle preuve l'ONG doit-elle garder ? Qui valide le texte de l'attestation (LEG-MIN-04, C4) ? | Aucun mineur reconnaissable. Adultes avec leur accord. Texte validé par un juriste | Règle stricte et texte provisoire. S4a, S4b, S5 développées, **photos multiples non ouvertes au public** |
| Q-ECA-11-3 | Quelle formule exacte accompagne les mises à jour ? Comment appliquer « pas de promesse d'impact non vérifiée » (C2) ? | « Informations fournies par <ONG>. Connecte+ ne les a pas vérifiées. » À valider avec Q-ECA-01-3 | Cette formule est affichée. Aucun contrôle automatique des chiffres annoncés |
| ■ Q-ECA-11-4 | La vidéo est-elle nécessaire en V1 ? Si oui, un lien sortant suffit-il, et vers quels sites ? | Lien sortant, liste courte. Proposition : YouTube et Facebook | S6 livrée **fermée** (liste vide). Les photos suffisent au « photos **ou** vidéo » du CDC |
| Q-ECA-11-5 | L'ONG peut-elle publier après la clôture ? Pendant combien de temps ? | Oui, sans limite : c'est le moment du compte rendu | Oui, sauf clôture par le personnel |
| Q-ECA-11-6 | Qui publie au nom de l'ONG : propriétaire et administrateur seulement, ou aussi l'éditeur ? | Propriétaire et administrateur | Rôles actuels conservés |
| Q-ECA-11-7 | Une correction ou une suppression doit-elle laisser une trace visible du public ? | Correction : « Modifiée le ». Suppression : rien de visible, trace interne | Ce comportement est appliqué |
| Q-ECA-11-8 | Faut-il prévenir les donateurs ou les abonnés d'une nouvelle mise à jour (LEG-PRV-11) ? Un don peut révéler une opinion ; la notification s'affiche sur un écran verrouillé | Pas en V1. Plus tard : abonnés de l'ONG seulement, message neutre, réglable | Aucune notification |
| Q-ECA-11-9 | Les limites proposées conviennent-elles : 8 photos par campagne, 4 par mise à jour, 2 000 caractères, 5 mises à jour par jour ? | Oui, réglables au back-office | Ces valeurs sont livrées |
| Q-ECA-11-10 | Combien de temps garder un contenu supprimé ou retiré, comme preuve (LEG-PRV-05, LEG-MOD-06, C8) ? | Aucune : décision juridique | Suppression par l'ONG : texte et photos effacés ; seule reste une ligne vide datée, nécessaire au plafond quotidien (S2a CA-7). Retrait par le personnel : texte gardé hors du public, photo effacée. Aucune purge automatique. À régler avant la production |
| Q-ECA-11-11 | Une ONG peut-elle donner un numéro Mobile Money ou un lien de don extérieur dans une mise à jour ? Ces dons échappent à la confirmation signée et à la jauge | Non : l'interdire dans les conditions d'utilisation | Aucun lien cliquable, retrait possible par le personnel. Pas de blocage automatique des numéros |
| Q-ECA-11-12 | L'ONG doit-elle rendre compte de l'usage des fonds (LEG-NPO-04) ? Avec quel délai et quelle conséquence ? | Avis juridique nécessaire | Aucune obligation, aucun rappel, aucune sanction |

---

## 10. Écarts voisins, hors ECA-11

| ID | Constat | Suite proposée |
|---|---|---|
| E1 | L'écran affiche le nombre de dons, le CDC demande le nombre de donateurs (C5) | Petite tâche `campaigns`. Vérifier qu'un décompte ne trahit pas un don anonyme |
| E2 | Les abonnés d'une ONG ne sont pas prévenus d'une nouvelle campagne (CDC §3.7) | À joindre à Q-ECA-11-8 |
| E3 | Une campagne ne peut pas être signalée par le public. Le CDC §3.17 ne la cite pas non plus | À décider avec ECA-01 ; `moderation` chez dev-A |
| E4 | Une seule taille d'image est produite (1 024 px). CDC §4.5 en demande trois | Sujet transversal, `common` |
| E5 | Contrôles d'image et effacement de l'ancien fichier : mêmes défauts probables dans `follows` et `events` | À reproduire, un correctif par module |
| E6 | Le service worker garde les photos 30 jours sur l'appareil (`vite.config.ts`). Une photo retirée y reste visible | À décider : durée plus courte, ou adresse à durée limitée |
| E7 | Effacement d'une organisation (L1-24) : photos de campagnes et de mises à jour à inclure | À ajouter à L1-24 |
| E8 | Le rôle « Administrateur » ne peut pas modifier `CampaignsSettings` ni retirer un contenu de campagne. Même défaut qu'ECA-17c | À joindre à ECA-17c |
| E9 | Pas de suppression ni de corbeille pour un brouillon de campagne (CDC §3.16) | Nouvelle ligne de backlog |
| E10 | Maximum de photos des offres en dur dans le code, côté serveur et côté écran (règle 11) | dev-A |

---

## 11. Modifications proposées du CDC (texte, non appliquées)

À appliquer seulement après réponse du client et accord de l'utilisateur.

**§3.12, contenu d'une campagne** (dépend de Q-ECA-11-2 et Q-ECA-11-4)

```diff
- Campagne : cause, description, photos ou vidéo, objectif en USD ou CDF, date de fin, utilisation prévue des fonds
+ Campagne : cause, description, photos (nombre maximum réglable) et, si le client l'ouvre, un lien vers une vidéo
+ hébergée ailleurs (ouvert au clic, sans lecteur intégré), objectif en USD ou CDF, date de fin, utilisation prévue
+ des fonds. L'ONG atteste, à chaque photo, qu'aucun mineur n'est reconnaissable et que les adultes ont donné leur accord
```

**§3.12, page de campagne** (dépend de Q-ECA-11-1, 3, 5 et 7)

```diff
- Page de campagne : jauge de progression, nombre de donateurs, mises à jour publiées par l'ONG
+ Page de campagne : jauge de progression, nombre de donateurs, mises à jour datées publiées par l'ONG, y compris après
+ la clôture. Elles portent la mention « Informations fournies par <ONG>. Connecte+ ne les a pas vérifiées. »
+ Une correction est signalée par sa date. Le personnel peut retirer une mise à jour ou une photo, avec un motif
```

**§3.17, modération** (dépend de Q-ECA-11-1)

```diff
+ Retrait d'une mise à jour ou d'une photo de campagne, avec motif, sans suspendre la campagne
```
