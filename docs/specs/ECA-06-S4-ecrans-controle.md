# ECA-06-S4 : Spécification d'écran, équipe de contrôle et « Mes contrôles »

- **Date :** 24/12/2026 ; **auteur :** designer-ux ; **destinataire :** dev-frontend (S4-F)
- **Sources :** `docs/suivi/stories/ECA-06.md` (S4, CA-1 à CA-13) ; `docs/suivi/plans/ECA-06-S1-S3-S4-S7.md` §4 (contrat amendé le 24/12/2026) ; CDC §3.10 ; parcours client UF-20 (EVT-006).
- **Hors périmètre :** contrôle hors ligne (S8), lecture du QR sur Safari et Firefox (écart E1), contrôleurs extérieurs à l'organisation (Q-ECA-06-8).
- **Aucune dépendance nouvelle.**

## 0. Écrans

| ID | Écran | Route | Fichier |
|---|---|---|---|
| C1 | Panneau « Équipe de contrôle » | dans `/events/manage/:id` | `components/events/EventStaffPanel.tsx` (neuf) |
| C1a | Fenêtre « Désigner un membre » (2 étapes) | fenêtre de C1 | `components/events/AssignStaffDialog.tsx` (neuf, `React.lazy`) |
| C1b | Confirmation « Retirer du contrôle » | fenêtre de C1 | dans `EventStaffPanel.tsx` |
| C2 | « Mes contrôles » | `/events/check-ins` (neuve, `lazy`) | `pages/MyCheckIns.tsx` (neuf) |
| C3 | Contrôle des entrées | `/events/manage/:id/scan` (existante) | `pages/EventCheckIn.tsx`, `components/events/CheckInScanner.tsx` (modifiés) |

## 1. Qui voit quoi

| Personne | C1 Équipe de contrôle | C2 dans le menu | C3 Contrôle |
|---|---|---|---|
| Administrateur principal, administrateur | Oui | Oui | Oui, par le rôle. Compteur « entrées sur billets émis » |
| Éditeur | Non | Oui | Oui, par le rôle. Même compteur |
| Analyste non désigné | Non | Oui (liste vide) | Refus 403 |
| Analyste désigné | Non | Oui | Oui |
| Membre désigné | Non (la fiche gérée lui est refusée) | Oui | Oui. Compteur « entrées » seul |
| Membre non désigné | Non | Oui (liste vide) | 404 |
| Ancien membre, étranger | Non | Seulement s'il appartient à une autre organisation | 404 |
| Prestataire seul | Non (panneau absent, CA-9) | Non | Oui, pour ses propres événements |

**Affichage de C1**, toutes conditions réunies :
- `active.confirmed` (sinon rien : pas de requête vouée au refus) ;
- `event.organizer.type === "ORGANIZATION"` et `event.organizer.id === active.id` ;
- `event.manage_staff` dans `capabilities` **ou** dans `restricted_capabilities` du contexte (voir 2.5) ;
- `event.status !== "CANCELLED"`.

**Entrée de menu C2** (`AccountShell`, tableau `items`) : juste après « Mes billets », icône `ScanLine`, clé `nav.myCheckIns`. Visible si le compte appartient à au moins une organisation : `contexts.some(c => c.type === "ORGANIZATION") || unavailable.length > 0`. Cette information est déjà chargée : **aucune requête de plus**. Indépendante du profil actif. Masquée tant que `contexts` n'est pas reçu. Pas d'entrée dans `BottomNav`, `Navbar` ni « Découvrir ».

**Correction liée, même fichier :** donner `capability: "event.view_internal"` à l'entrée `/events/manage`. Aujourd'hui, un Membre voit « Mes événements », l'ouvre et reçoit un refus ; il le confondrait avec « Mes contrôles ».

---

## 2. C1 : panneau « Équipe de contrôle »

### 2.1 Objectif et place

Un administrateur choisit qui scanne à l'entrée, sans donner de droit de gestion. **Action principale :** « Désigner un membre ».

Dans `EventEditor`, colonne de droite, **sous `TicketTypesPanel`** (mobile : formulaire, actions, billets, **équipe**, bilan). Même habillage que les autres panneaux : `section` `rounded-2xl border bg-card p-5 shadow-soft`, `h2` relié par `aria-labelledby`.

### 2.2 Structure (mobile 360 px)

```
┌──────────────────────────────────┐
│ Équipe de contrôle               │ h2, tabIndex -1
│ Les membres désignés scannent …  │ intro
│ [ + Désigner un membre         ] │ min-h-11, pleine largeur
│ ┌──────────────────────────────┐ │
│ │ Marie K.                     │ │ nom, 1 ligne, title
│ │ [Membre]                     │ │ RoleBadge
│ │ Dans l'équipe depuis le 9 …  │ │ joined_at
│ │ Désigné(e) le 12 décembre …  │ │ assigned_at
│ │ [ Retirer ]                  │ │ min-h-11, icône UserMinus
│ └──────────────────────────────┘ │
│ ⓘ Connecte+ n'envoie pas de …    │ bloc « Prévenir » (2.4)
│ [Partager le message] [Copier]   │
└──────────────────────────────────┘
```

**Bureau (≥ 768 px) :** bouton « Désigner un membre » à droite du titre ; « Retirer » à droite de chaque ligne ; pas de tableau (colonne de 420 px).

- Liste : `GET manage/<id>/staff/?page_size=100`, bouton « Voir plus » si `next`. Pas d'avatar : une ligne de moins.
- Éditeur, administrateur ou administrateur principal désigné : ajouter sous le nom `events.staff.hasRole`.
- **Homonymes :** « Marie K. » peut désigner deux personnes. La date d'arrivée dans l'équipe (`joined_at`) est donc toujours affichée, au jour près (`formatLongDate`), dans la liste, dans l'écran de choix et dans la confirmation de retrait : `events.staff.memberSince`. `team.since` (mois et année) ne suffit pas ici.

### 2.3 C1a : « Désigner un membre » (`ResponsiveDialog`)

**Étape 1, choisir.** `GET accounts/organizations/<organizer.id>/members/?page_size=100`, lancé à l'ouverture seulement.

- Hook neuf `useMembersForStaff(orgId)`, clé `[...teamKeys.members(orgId), "staff-picker"]` : elle suit les invalidations de l'équipe sans se mélanger à la liste de 20 par page.
- Le serveur trie les administrateurs d'abord. Le front regroupe les lignes chargées en deux sous-listes d'un seul `RadioGroup` :
  1. `events.staff.groupNeeds` : `MEMBER`, `ANALYST` ;
  2. `events.staff.groupRole` : `EDITOR`, `ADMIN`, `OWNER` (choix permis, mais inutile pour scanner ; l'événement apparaît alors dans leurs « Mes contrôles »).
- Ligne : radio, nom, « (vous) » si `is_self`, `RoleBadge`, `events.staff.memberSince`. Toute la ligne est le `Label`, `min-h-14`.
- Déjà désigné (`membership_id` présent dans la liste de C1) : radio désactivé, texte `events.staff.already`.
- Aucun choix présélectionné. Aucun champ de recherche : l'API n'en a pas, et filtrer les seules lignes chargées tromperait.
- Si la liste ne contient que l'utilisateur : ajouter `events.staff.onlyYou` au-dessus.
- Sous la liste, toujours visible : `events.staff.notInList` et lien « Ouvrir l'équipe » vers `/organizations/<id>/team`.
- Barre collée en bas de la fenêtre (`sticky bottom-0`) : « Annuler », « Désigner » (désactivé sans choix).

États de la liste : `Skeleton` × 4 ; erreur : `ErrorState` `team.loadError` + « Réessayer » ; suite : `team.loadMore`.

**Étape 2, prévenir** (après `201` ou `200`). Le contenu est remplacé dans la même fenêtre ; focus sur le titre de l'étape.
- Titre `events.staff.doneTitle` (`201`) ou `events.staff.alreadyTitle` (`200`).
- Bloc « Prévenir » (2.4), puis « Désigner une autre personne » (retour à l'étape 1) et « Terminer ».

**Envoi :** `useAssignStaff(eventId)`, `networkMode: "always"`, `retry: false`, bouton désactivé pendant l'appel. L'envoi répété est sans danger (`200`, une seule désignation) : le texte réseau invite donc à réessayer.

### 2.4 Bloc « Prévenir » (`NotifyStaffBlock`, neuf)

La désignation n'envoie **aucune notification**. L'organisateur est invité à prévenir la personne à deux endroits : à l'étape 2 de C1a (au bon moment), et sous la liste de C1 dès qu'il y a une désignation (rappel, report).

- Texte `events.staff.notifyText`.
- Si `navigator.share` existe : « Partager le message ». Sinon : lien WhatsApp de `shareTargets()` (ne pas afficher Facebook ni X : ce message n'est pas public, donc pas de `ShareMenu`).
- « Copier le message » : presse-papiers, avec le repli `execCommand` de `CopyLinkField` (extraire `copyText` dans `lib/share.ts`).
- Message : `events.staff.shareText`, lien `<origine>/events/check-ins`. **Jamais** le nom de la personne désignée ni un téléphone.
- **Brouillon** (`event.status === "DRAFT"`) : pas de bouton, texte `events.staff.notifyDraft`. `my-check-ins/` ne montre pas les brouillons : la personne trouverait une liste vide.

Composant séparé car utilisé deux fois et testable seul.

### 2.5 États de C1

| État | Rendu |
|---|---|
| Chargement | `Skeleton` `h-20`, bouton « Désigner » déjà actif |
| Vide | Texte `events.staff.empty` dans `rounded-xl bg-muted/50 p-4` (comme « Types de billets »), pas d'`EmptyState` |
| Erreur | `ErrorState` `className="py-8"` avec « Réessayer » ; le reste de la fiche ne change pas |
| Hors ligne | Liste en mémoire ; boutons désactivés, `common.offlineAction` relié par `aria-describedby` |
| Événement terminé (`ends_at` passé) | Pas de bouton « Désigner » ni de bloc « Prévenir » ; texte `events.staff.ended` ; « Retirer » reste (le serveur accepte encore un scan) |
| Changements d'équipe bloqués (`event.manage_staff` dans `restricted_capabilities`) | `RestrictionNotice measure="TEAM_CHANGES_BLOCK"` à la place du bouton. La liste et « Retirer » restent : le serveur les permet sous cette mesure, seul l'ajout est refusé |
| Plafond de désignations atteint | Connu seulement au refus `409` (tableau suivant) : le bouton « Désigner un membre » reste. Le nombre vient du serveur, jamais du front |
| Organisation en fermeture, suspendue ou archivée | Le profil n'est plus actif : la fiche est refusée et `ContextLostAlert` (existant) l'explique. Refus reçu pendant l'usage : tableau suivant |

**Refus à la désignation** (`FormAlert` dans la fenêtre, choix conservé) :

| Réponse | Rendu |
|---|---|
| `400 membership_id` | `events.staff.errMember`, sans dire pourquoi (CA-8) ; liste des membres rechargée |
| `403 DENY_PERMISSION` | Fenêtre fermée, `toast` `errors.deny.PERMISSION.org` ; `contexts` se recharge déjà seul et le panneau disparaît |
| `403 DENY_RESTRICTION` | `RestrictionNotice` dans la fenêtre |
| `403 DENY_SECURITY`, `DENY_OBJECT_STATE` | `describeApiError` (**pas** `describeEventError`, dont le texte accuse le compte) |
| `404` | Fenêtre fermée, `toast` `events.manage.notFoundTitle`, fiche rechargée |
| `409 event_not_editable` | `events.staff.errEvent`, fiche rechargée |
| `409 event_staff_limit_reached` | `events.staff.errLimit`, `count` = `limit` de la réponse (champ absent : `describeApiError`) ; « Désigner » désactivé jusqu'à la fermeture ; liste de C1 rechargée. Aucune mention d'un plan : le plafond est le même pour tous (règle 2) |
| `409 event_staff_not_supported` | Inatteignable ; code et texte ajoutés à `EVENT_CODES` |
| `429` | `team.retryLater`, bouton bloqué (`useRateBlock`) |
| Réseau, délai dépassé | `events.staff.errNetwork` |
| Autre code | `describeApiError`, qui affiche le message du serveur |

### 2.6 C1b : retirer (`AlertDialog`)

Titre `events.staff.removeTitle`, puis `events.staff.memberSince` et `events.staff.removeBody`. Si le rôle est `EDITOR`, `ADMIN` ou `OWNER`, ajouter `events.staff.removeRoleNote` : le retrait ne lui ôte pas le contrôle. Boutons : « Garder » (focus initial), « Retirer » (destructif).

`204` : ligne retirée, `toast` et annonce `events.staff.removed`, focus sur le `h2` du panneau. `404` : `toast.info` `events.staff.gone`, liste rechargée. Autres refus : comme 2.5.

---

## 3. C2 : « Mes contrôles » (`/events/check-ins`)

### 3.1 Objectif

La personne désignée retrouve ses événements et ouvre le contrôle en deux gestes. **Action principale :** « Contrôler les entrées ». Écran personnel : même contenu quel que soit le profil actif, `X-Context` jamais envoyé.

Les droits par **rôle** n'y figurent pas (contrat) : un éditeur non désigné y voit une liste vide et passe par « Mes événements ».

### 3.2 Structure

`AccountShell` + `PageHeader` (`events.eyebrow`, `events.myCheckIns.title`, `events.myCheckIns.description`), puis une carte par événement, dans l'ordre du serveur. Bureau : `md:grid-cols-2`.

```
┌──────────────────────────────────┐
│ 20 décembre à 18:00,             │ <time>, font-semibold
│ jusqu'à 23:00                    │
│ Concert au Palais du Peuple      │ h2, 2 lignes au plus
│ Palais du Peuple                 │ venue_name (icône MapPin)
│ Organisé par Démo Scène          │ events.by
│ [Reporté]                        │ seulement si POSTPONED
│ ◷ Contrôle ouvert                │ ou « … ouvre le … », « Terminé le … »
│ [ ⛶ Contrôler les entrées      ] │ min-h-12, pleine largeur
└──────────────────────────────────┘
```

- Fin un autre jour (`kinshasaDay` différent) : `events.myCheckIns.range`.
- Bouton : `default` si le contrôle est ouvert, `outline` sinon, **toujours actif** (l'horloge du téléphone peut être fausse ; le serveur tranche). Nom accessible : `events.myCheckIns.openNamed`. Lien vers `/events/manage/<id>/scan` avec `state: { from: "check-ins" }`.
- **Événement terminé** (`ends_at` passé) : il reste dans la liste pendant une durée réglée au back-office (12 h par défaut), car une soirée peut déborder et le serveur accepte encore les billets (passé ce délai, la désignation ne permet plus le contrôle). La ligne d'état devient `events.myCheckIns.ended` ; le bouton ne change pas. Le front n'applique ni n'affiche cette durée : il montre ce que le serveur renvoie.
- Pas d'image, de prix, ni de lien vers la fiche gérée.
- Si `BarcodeDetector` est absent et la liste non vide : `Alert` d'information `events.myCheckIns.noScanner` en tête. La personne le découvre avant le jour J, pas à la porte.

### 3.3 États

| État | Rendu |
|---|---|
| Chargement | 2 `Skeleton` `h-52 rounded-2xl` |
| Vide | `EmptyState` icône `ScanLine`, `events.myCheckIns.empty`, `events.myCheckIns.emptyHint` ; bouton « Actualiser » (`refetch`). Si `canOrganize(active, "checkin")` : lien « Mes événements ». Si `unavailable.length > 0` : ajouter `events.myCheckIns.unavailableHint` |
| Erreur | `ErrorState` + « Réessayer » |
| Hors ligne, liste chargée | Liste conservée, `OfflineBanner` global |
| Hors ligne, rien de chargé | `ErrorState` avec `events.myCheckIns.offline`. **Piège :** hors ligne, React Query met la requête en pause (`isLoading` et `isError` faux) ; tester `isPending && !online` avant « vide », sinon l'écran affirme à tort qu'il n'y a aucun contrôle |
| Suite | « Voir plus » (`events.loadMore`), comme `MyTickets` |
| Désignation retirée, membre parti, événement annulé, en corbeille, ou terminé depuis plus longtemps que la durée réglée | L'événement disparaît au chargement suivant, sans message |

Hook `useMyCheckIns` : `useInfiniteQuery`, clé `["events", "my-check-ins"]` (hors de `manage` : ne se vide pas au changement de profil), `staleTime: 0`, **`refetchOnWindowFocus: true`** (exception voulue : la personne revient de WhatsApp et aucune notification ne l'avertit). `lib/cache-rules.ts` : `my-check-ins` en réseau seul.

---

## 4. C3 : contrôle des entrées

### 4.1 Accès

L'écran ne lit plus le profil actif pour s'ouvrir : il suit la réponse de `GET manage/<id>/check-in/` (`useCheckInInfo`, clé `["events", "check-in", id]`, hors de `manage`). `useManagedEvent` n'est plus appelé (CA-4).

- `refetchInterval: 60_000` (pas en arrière-plan) : met à jour le compteur et détecte un retrait ou une annulation entre deux scans.
- **Piège :** après un premier succès, React Query garde `data` quand un rechargement échoue. Tester l'erreur d'abord : un 403 ou un 404 l'emporte sur `data` ; une erreur réseau ou 5xx est ignorée si `data` existe (le contrôle continue).
- **Piège :** une fonction coupée répond aussi **403** (`feature_disabled`), mais seulement aux envois (`check-in/`, `verify/`) : cette lecture-ci reste ouverte. Lire le code, pas le seul statut : ce n'est pas un accès perdu (4.4).

| Réponse de `check-in/` | Écran (sans scanner) | Sortie |
|---|---|---|
| Chargement | `Skeleton h-64` | |
| `404` ou `403 DENY_*` **après** un premier succès | Accès perdu (4.5) | « Mes contrôles » |
| `404`, jamais ouvert | `AccessDenied` `events.scan.notFoundTitle`, `events.scan.notFound` : même texte dans tous les cas (inconnu, étranger, non désigné) | « Mes contrôles » |
| `403 DENY_PERMISSION` (analyste) | `AccessDenied` `events.scan.denied`, `events.scan.deniedHint` | « Retour à l'événement » |
| `403 DENY_OBJECT_STATE` (fermeture, archivée) | `AccessDenied` `events.scan.unavailableTitle`, `events.scan.orgState` | « Mes contrôles » |
| `403 DENY_SECURITY` (organisation suspendue ou compte limité) | `AccessDenied` `events.scan.unavailableTitle`, `events.scan.orgSecurity` : ne dit jamais lequel des deux | « Mes contrôles » |
| Réseau, 5xx, hors ligne sans données | `ErrorState` + « Réessayer » | |
| `event.status = CANCELLED` | `AccessDenied` `events.cancelledTitle`, `events.scan.cancelled` | selon 4.2 |
| `event.status = DRAFT` | `AccessDenied` `events.scan.unavailableTitle`, `events.scan.draft` | selon 4.2 |
| `PUBLISHED`, `POSTPONED` | Scanner (4.2) | |

### 4.2 Structure mobile, de haut en bas

`AccountShell hideMobileNav` : la rangée d'onglets prendrait la place du résultat. Bureau : `mx-auto max-w-xl`, même ordre.

1. Lien retour, `min-h-11`. « Mes contrôles » si `location.state?.from === "check-ins"` ou si le profil actif n'a pas `event.view_internal` ; sinon « Retour à l'événement ».
2. `PageHeader` `className="mb-4"` : `events.scan.title`, titre, « date · lieu » ; `EventStatusBadge` si `POSTPONED`.
3. Compteur, `text-lg font-bold tabular-nums`, sans `aria-live` :
   - profil actif avec `event.view_internal` **et** bilan reçu : `events.scan.counter` (existant) ;
   - sinon : `events.scan.checkedIn` d'après `checked_in`. Un bilan en erreur (événement d'une autre organisation) ne s'affiche jamais comme une erreur.
   - Le bilan n'est **pas demandé** sans `event.view_internal`.
4. Une bande d'information au plus (4.3).
5. `CheckInScanner` réordonné :
   1. aperçu vidéo, `aspect-[4/3]` (carré à partir de `sm`) ; à l'activation, `scrollIntoView({ block: "start" })` avec une marge pour la barre du haut ;
   2. **zone de résultat** (4.4), juste sous la vidéo ;
   3. « Activer / Arrêter la caméra », `min-h-12`, pleine largeur ;
   4. case « vérifie seulement » et son bandeau (inchangés) ;
   5. saisie manuelle : `Collapsible` fermé (`events.scan.manualToggle`) si la caméra est disponible, ouvert sinon.

**Pourquoi réordonner :** aujourd'hui le résultat s'affiche sous le formulaire, donc hors de l'écran sur un petit téléphone. Le contrôleur devrait faire défiler après chaque billet.

### 4.3 Bandes d'information (au-dessus du scanner)

| Cas | Texte | Effet |
|---|---|---|
| Hors ligne (`!useOnlineStatus()`), prioritaire | `events.scan.offline` | Aucun envoi : la boucle caméra saute la lecture, boutons désactivés. L'aperçu reste, reprise automatique. Rien n'est mis en file |
| Maintenant < `check_in_opens_at` | `events.scan.notOpen` | **Le scanner reste actif** : l'horloge du téléphone peut être fausse et le serveur refuse sans consommer le billet. Ne pas cocher « vérifie seulement » d'office : une case oubliée laisserait entrer sans enregistrer |
| Maintenant > `ends_at` | `events.scan.ended` | Scanner actif (le serveur accepte) |

Réévaluer l'heure chaque minute (minuterie locale : un rechargement identique ne provoque pas de rendu).

### 4.4 Zone de résultat

- Conteneur unique, **toujours monté**, `role="status" aria-live="assertive"`, `min-h-28` : les boutons ne bougent pas sous le pouce et le lecteur d'écran annonce à coup sûr. Au repos : `events.scan.ready`. Pendant l'appel : `events.scan.checking` avec `Loader2`.
- Le résultat reste jusqu'au scan suivant. Après une saisie manuelle : `scrollIntoView({ block: "nearest" })`.
- **Plein soleil :** fonds pleins au lieu des teintes à 10 %, titre `text-2xl font-extrabold`, icône 40 px, textes internes en couleur héritée (retirer `text-foreground`). Contrastes calculés depuis `index.css`, thème clair :

| Résultat | Classes | Contraste | Icône |
|---|---|---|---|
| Entrée valide | `bg-success text-success-foreground` | 5,2 | `CheckCircle2` |
| Déjà utilisé | `bg-sun text-sun-foreground` | 6,9 | `AlertTriangle` |
| Annulé, invalide, non reconnu | `bg-destructive text-destructive-foreground` | 5,2 | `ShieldX`, `XCircle` |
| Authentique (vérification seule) | `bg-info text-info-foreground` | 4,5 | `ScanSearch` |
| Pas encore ouvert, fonction coupée, réseau, autre erreur | `bg-foreground text-background` | > 15 | `Clock`, `WifiOff`, `AlertTriangle` |

Titre et icône changent avec le résultat : la couleur n'est jamais seule.

**Nouveaux cas** (`classifyCheckIn`, et `classifyVerification` pour les trois derniers) :

| Réponse au scan | Résultat |
|---|---|
| `409 check_in_not_open` | `not_open` : `events.scan.result.not_open`, date tirée de `opens_at` |
| `ticket_cancelled` | Inchangé ; relire `check-in/` aussitôt (l'événement vient peut-être d'être annulé) |
| `404`, ou `403 DENY_*` | `access_lost` : écran 4.5. **Jamais** « Introuvable » dans la zone de résultat : on croirait que le billet est en cause |
| `403 feature_disabled` | `feature_off` : `events.scan.result.feature_off`. Le scanner **reste** : billetterie coupée, « Valider l'entrée » est refusé sans consommer le billet, mais « Vérifier le billet » répond encore (comportement actuel, Q-ECA-06-13). Ne pas basculer d'office en « vérifie seulement » |
| Pas de réponse | `network` : `events.scan.result.network` |

**Réponse perdue.** En 3G, le serveur peut valider un billet sans que la réponse arrive ; le même QR est renvoyé 4 s plus tard et donne « déjà utilisé ». Le porteur légitime serait refusé. Donc :
- garder en mémoire (`useRef`, jamais dans un stockage) le dernier code resté sans réponse ;
- si ce même code revient « déjà utilisé », ajouter `events.scan.result.already_used.uncertain` sous l'heure. Le résultat reste orange : le front ne déclare jamais une entrée valide.

**Délai.** `apiClient` n'a pas de délai maximal et la caméra est bloquée pendant l'appel. Passer `{ timeout: 10_000 }` à `check-in/` et `verify/` (les tests existants qui vérifient les arguments exacts de `post` sont à compléter). Un nouvel envoi ne crée jamais deux entrées.

**Compteur.** Après `accepted` : `checked_in + 1` dans le cache (`setQueryData`), sans requête. Bilan : comportement actuel. Le rechargement de 60 s corrige les écarts entre plusieurs portes.

**Plafond.** Le seul plafond au scan est le quota horaire de « Vérifier le billet » (`429`, déjà géré : bouton bloqué, délai affiché). Il ne touche pas « Valider l'entrée ».

### 4.5 Accès perdu pendant le contrôle (CA-5, CA-6)

Déclenché par un scan, une vérification ou le rechargement de 60 s. Couvre : désignation retirée, membre parti ou retiré, événement en corbeille, organisation en fermeture ou suspendue.

1. Caméra arrêtée, scanner démonté, plus aucun envoi.
2. Bloc `role="alert"`, `tabIndex={-1}`, qui prend le focus : `AccessDenied` `events.scan.lostTitle`, `events.scan.lostText`. Si un **scan de validation** l'a provoqué, ajouter `events.scan.lostTicket` (vrai : la transaction est annulée).
3. Sortie : « Mes contrôles » ; `["events", "my-check-ins"]` invalidé.

Le motif exact n'est pas donné : l'écran ne le connaît pas et ne doit pas le supposer.

### 4.6 À la porte, d'une main

| Besoin | Règle | Livraison |
|---|---|---|
| Lire sans défiler, au soleil | 4.2 et 4.4 | S4-F |
| Pouce | Boutons `min-h-12`, pleine largeur, 8 px d'écart au moins ; « Valider » avant « Vérifier » | S4-F |
| Sans regarder | `navigator.vibrate` : 100 ms si accepté, `[100, 80, 100, 80, 100]` sinon ; ignoré s'il est absent | S4-F |
| Écran qui s'éteint | `navigator.wakeLock` tant que la caméra tourne, repris au retour au premier plan, ignoré s'il est absent | Peut attendre S8b |

---

## 5. Données affichées

| Écran | Champs | Jamais |
|---|---|---|
| C1 | `StaffAssignment.display_name`, `role`, `joined_at`, `assigned_at` ; choix : `OrganizationMember.display_name`, `role`, `joined_at`, `is_self` | téléphone, e-mail, nom complet, identifiants |
| C2 | `MyCheckIn.event` (`title`, `status`, `starts_at`, `ends_at`, `venue_name`), `organizer.display_name`, `check_in_opens_at` | ventes, prix, nombre d'entrées |
| C3 | `CheckInInfo.event`, `check_in_opens_at`, `checked_in` ; résultat du scan : code court, type, heure | recettes, billets émis (sauf rôle qui a déjà le bilan), nom ou contact du détenteur, liste de billets |

Aucune de ces réponses n'est mise en cache hors ligne ni écrite dans un stockage. Le contenu du QR n'est ni affiché ni journalisé.

## 6. Textes (`fr-events.ts`, sauf mention)

`nav.myCheckIns` (`fr.ts`) : « Mes contrôles ».

### 6.1 `events.staff.*`

| Clé | Texte |
|---|---|
| `title` | Équipe de contrôle |
| `intro` | Les membres désignés scannent les billets de cet événement. Ils ne voient ni les ventes, ni les recettes, ni la liste des participants, et ne peuvent rien modifier. Les éditeurs et les administrateurs contrôlent déjà grâce à leur rôle. |
| `assign` | Désigner un membre |
| `empty` | Personne n'est désigné. Seuls les éditeurs et les administrateurs peuvent contrôler les entrées. |
| `since` | Désigné(e) le {{date}} |
| `memberSince` | Dans l'équipe depuis le {{date}} |
| `hasRole` | Contrôle aussi grâce à son rôle. |
| `ended` | Cet événement est terminé : vous ne pouvez plus désigner de membre. |
| `pickTitle` | Désigner un membre |
| `pickDescription` | La personne pourra contrôler les entrées de cet événement seulement. |
| `groupNeeds` | Ont besoin d'une désignation |
| `groupRole` | Contrôlent déjà grâce à leur rôle |
| `already` | Déjà désigné(e) |
| `onlyYou` | Vous êtes la seule personne de l'équipe. |
| `notInList` | La personne n'est pas dans la liste ? Invitez-la d'abord dans l'équipe, avec le rôle Membre. |
| `openTeam` | Ouvrir l'équipe |
| `confirm` | Désigner |
| `doneTitle` | {{name}} peut contrôler les entrées |
| `alreadyTitle` | {{name}} était déjà désigné(e) |
| `another` | Désigner une autre personne |
| `done` | Terminer |
| `notifyText` | Connecte+ n'envoie pas de notification. Prévenez vous-même la personne : elle trouvera l'événement dans « Mes contrôles ». Faites de même en cas de report ou d'annulation. |
| `notifyDraft` | Cet événement est un brouillon. Il apparaîtra dans « Mes contrôles » de la personne après sa publication : prévenez-la à ce moment-là. |
| `share` | Partager le message |
| `shareWhatsapp` | Envoyer sur WhatsApp |
| `copy` | Copier le message |
| `copied` | Message copié |
| `copyFailed` | Copie impossible. Prévenez la personne par téléphone ou par message. |
| `shareText` | Bonjour, vous êtes désigné(e) pour contrôler les entrées de « {{title}} », le {{date}}, {{venue}}. Connectez-vous à Connecte+ et ouvrez « Mes contrôles » : |
| `remove` | Retirer |
| `removeNamed` (nom accessible) | Retirer {{name}} du contrôle |
| `removeTitle` | Retirer {{name}} du contrôle ? |
| `removeBody` | {{name}} ne pourra plus valider de billets pour cet événement grâce à cette désignation, dès maintenant. Les entrées déjà enregistrées sont conservées. Sa place dans l'organisation ne change pas. |
| `removeRoleNote` | Son rôle ({{role}}) lui permet toujours de contrôler les entrées. |
| `keep` | Garder |
| `removed` | La désignation de {{name}} est retirée. |
| `gone` | Cette désignation n'existe plus. |
| `errMember` | Ce membre ne peut pas être désigné. Choisissez une autre personne. |
| `errEvent` | Cet événement est annulé ou terminé : la désignation n'est plus possible. |
| `errLimit_one` | Une personne est déjà désignée pour cet événement : c'est le maximum. Retirez-la avant d'en désigner une autre. |
| `errLimit_other` | {{count}} personnes sont déjà désignées pour cet événement : c'est le maximum. Retirez-en une avant d'en désigner une autre. |
| `errNetwork` | Connexion perdue. Réessayez : une personne n'est jamais désignée deux fois. |

### 6.2 `events.myCheckIns.*`

| Clé | Texte |
|---|---|
| `title` | Mes contrôles |
| `description` | Les événements pour lesquels vous êtes désigné(e) au contrôle des entrées. |
| `range` | Du {{start}} au {{end}} |
| `open` | Contrôle ouvert |
| `opensAt` | Le contrôle ouvre le {{date}} |
| `ended` | Terminé le {{date}}. Vous pouvez encore contrôler les entrées. |
| `action` | Contrôler les entrées |
| `openNamed` | Contrôler les entrées de « {{title}} » |
| `noScanner` | Ce navigateur ne lit pas les QR codes avec la caméra. Pour le jour de l'événement, ouvrez Connecte+ dans Chrome sur un téléphone Android. |
| `empty` | Aucun contrôle à venir |
| `emptyHint` | Quand un administrateur vous désigne, l'événement apparaît ici dès sa publication. Il y reste quelques heures après sa fin. |
| `unavailableHint` | Les événements d'une organisation suspendue, en fermeture ou archivée n'apparaissent pas. |
| `refresh` | Actualiser |
| `offline` | Reconnectez-vous pour voir vos contrôles. |

### 6.3 `events.scan.*` (ajouts et changements)

| Clé | Texte |
|---|---|
| `backToMine` | Mes contrôles |
| `checkedIn_one` | {{count}} entrée enregistrée |
| `checkedIn_other` | {{count}} entrées enregistrées |
| `manualToggle` | Saisir le code à la main |
| `ready` | Prêt. Présentez un billet devant la caméra ou saisissez son code. |
| `offline` | Pas de connexion : aucun billet ne peut être validé. Le contrôle reprendra au retour du réseau. |
| `notOpen` | Le contrôle ouvre le {{date}}. Avant, aucune entrée n'est enregistrée. Vous pouvez déjà essayer la caméra : le billet reste valable. |
| `ended` | Cet événement est terminé depuis le {{date}}. Une entrée validée maintenant sera quand même enregistrée. |
| `notFoundTitle` | Contrôle introuvable |
| `notFound` | Cet événement n'existe pas, ou vous n'êtes pas désigné(e) pour contrôler ses entrées. |
| `denied` (existante, devient le titre) | Votre rôle ne permet pas de contrôler les entrées. |
| `deniedHint` | Un administrateur de l'organisation peut vous désigner pour cet événement. |
| `orgState` | L'organisation est en cours de fermeture ou archivée. Le contrôle des entrées n'est plus possible. Contactez ses responsables. |
| `orgSecurity` | Le compte ou l'organisation est limité pour le moment. Contactez un responsable de l'organisation. |
| `cancelled` | L'organisateur a annulé cet événement. Les billets ne donnent plus accès. |
| `draft` | Cet événement n'est pas encore publié. |
| `lostTitle` | Vous n'avez plus accès à ce contrôle |
| `lostText` | Votre accès a été retiré ou l'événement n'est plus disponible. Contactez un responsable de l'organisation. |
| `lostTicket` | Le dernier billet n'a pas été validé. |
| `result.not_open.title` | Contrôle pas encore ouvert |
| `result.not_open.text` | Le contrôle ouvre le {{date}}. Le billet n'est pas consommé. |
| `result.feature_off.title` | Fonction momentanément coupée |
| `result.feature_off.text` | Connecte+ a coupé cette fonction pour le moment. Aucune entrée n'est enregistrée et le billet reste valable. |
| `result.network.title` | Pas de réponse |
| `result.network.text` | Le billet est peut-être déjà enregistré. Scannez-le de nouveau. |
| `result.already_used.uncertain` | Un envoi précédent de ce billet est resté sans réponse. Si l'heure ci-dessus est celle de maintenant, c'est votre scan : l'entrée est enregistrée. |
| `unavailable` | Supprimée (remplacée par `cancelled` et `draft`) |

`events.errors.event_staff_not_supported` : « Seule une organisation peut désigner une équipe de contrôle. »

## 7. Accessibilité, réseau, conformité

- **Cibles :** 44 px au moins, 48 px sur C3. Les boutons `size="sm"` (36 px) ne conviennent pas à « Retirer ».
- **Focus :** C1a s'ouvre sur le premier radio actif ; fermeture : retour au déclencheur ; retrait : `h2` du panneau. C3 ne déplace **jamais** le focus après un scan, seulement en 4.5.
- **Annonces :** une région `sr-only` `aria-live="polite"` montée dans C1 (désigné, retiré, copié). Erreurs en `role="alert"`.
- **Zoom 200 % :** titres sur plusieurs lignes, aucune hauteur fixe sauf minimale.
- **Réseau :** aucune image. C1 : 1 requête ; membres à l'ouverture de la fenêtre seulement. C2 : 1 requête. C3 : 1 requête, puis 1 par minute ; bilan seulement avec `event.view_internal`. Aucune action différée ni relance automatique d'un `POST` par la couche réseau.
- **Règle 2 :** aucun plan ni prix. **Règle 4 :** aucune statistique par contrôleur. **Règle 10 :** §5. **Règles 3 et 5 :** sans objet (ni badge de vérification, ni promotion). **Règle 12 :** journal côté serveur.

**Tests front attendus :** visibilité de C1 selon rôle, type d'organisateur et `confirmed` ; entrée de menu selon `contexts` ; C2 hors ligne sans données ≠ vide ; C3 sous profil personnel, sans appel à `summary/` ni à `manage/<id>/` ; 404 au scan → accès perdu, caméra arrêtée ; `feature_disabled` ≠ accès perdu, et « Vérifier le billet » reste utilisable ; `TEAM_CHANGES_BLOCK` : liste et « Retirer » présents, « Désigner » absent ; plafond atteint avec le nombre du serveur ; événement terminé encore listé ; `check_in_not_open` ; réponse perdue puis « déjà utilisé » ; `cache-rules` pour `my-check-ins`.

## 8. Décisions et questions

**Écarts tranchés** (contrat amendé, plan §4) :

1. **Retrait sous `TEAM_CHANGES_BLOCK` :** la liste reste lisible et le retrait permis ; seul l'ajout est refusé.
2. **Plafond :** réglage du back-office (20 par défaut), refus `409 event_staff_limit_reached` avec `limit`.
3. **Événement terminé :** gardé dans « Mes contrôles » pendant une durée réglable (12 h par défaut). La règle de scan ne change pas.
4. **Homonymes :** `joined_at` ajouté à `StaffAssignment`. Dette : même nom abrégé, même rôle et même jour d'arrivée restent indiscernables.
5. **Billetterie coupée :** vérifié dans le code, `GET check-in/` n'est **pas** bloqué ; seules les écritures le sont. Le scanner reste donc affiché (4.4).
6. **Confirmés :** 404 pour un membre non désigné ; aucune notification à la personne désignée ; retrait toujours permis sous blocage des changements d'équipe.

**Questions pour l'utilisateur :**

1. Le contrôleur n'est prévenu ni du report ni de l'annulation d'un événement. Le rappel fait à l'organisateur (2.4) s'applique en V1. Faut-il une notification dans une story à part ?
2. Q-ECA-06-8 reste ouverte : un bénévole doit d'abord rejoindre l'équipe comme Membre. Il voit alors l'espace interne et la liste de l'équipe. Est-ce accepté ?
