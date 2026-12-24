# Plan ECA-05 — Billets par e-mail, PDF téléchargeable, politique de remboursement à l'achat

Réf. : CDC v1.2 §3.10 ; EVT-005, EVT-007, UF-21 ; LEG-EVT-01, LEG-EVT-02, LEG-EVT-06, LEG-AC-04, LEG-AC-07 (doc12) ;
règles 7, 8, 9, 10, 11 et 12 ; ADR 0001 (SQLite, portabilité), ADR 0003 (outbox) ; contrat `docs/specs/DEMO-D-contrat-api.md`.

## 1. Existant et choix retenus

Constats faits dans le code :

- `events.services._issue` est le **seul** endroit qui crée des billets : au paiement confirmé par le fournisseur, ou
  aussitôt pour un billet gratuit. Le QR contient `tokens.build_token` (HMAC, clé `EVENTS_TICKET_SECRET`).
- L'e-mail du compte est facultatif, et **rien ne le vérifie** (`phone_verified` existe, pas d'équivalent pour l'e-mail).
  Un compte peut donc porter l'adresse d'un tiers. L'écran Paramètres affiche l'e-mail sans permettre de l'ajouter.
- Le seul envoi d'e-mail est le résumé quotidien (`notifications/digest.py`). `EMAIL_TIMEOUT` n'est pas réglé : un
  serveur SMTP muet bloquerait la commande.
- L'interpréteur du projet (`D:\Projects\cp\.env`) n'a ni générateur de PDF, ni encodeur de QR. Pillow seul ne suffit pas.
- Aucune politique de remboursement n'est stockée. Les CGU renvoient pourtant aux « conditions affichées au moment de
  l'achat » (`legal_texts/cgu.md`, ligne 93).

| Sujet | Choix | § |
|---|---|---|
| PDF | ReportLab, généré à la demande, jamais stocké | 2 |
| QR du PDF | Même jeton qu'à l'écran, billets `VALID` seulement | 2 |
| E-mail | File `TicketEmail` dans `events`, écrite par `_issue`, envoyée par une commande cron | 3 |
| Adresse non vérifiée | Avis sans billet ni QR ; le PDF n'est joint que pour une adresse vérifiée | 3 |
| Politique | Texte de la plateforme (back-office) et conditions facultatives de l'organisateur, versionnés | 4 |
| Acceptation | Case à cocher côté front ; le serveur garde la version et la date, sans bloquer par défaut | 4 |

## 2. PDF et QR

### 2.1 Bibliothèque

| Option | Poids, licence | Windows et Linux | Verdict |
|---|---|---|---|
| **ReportLab 4.5.1** | 4,65 Mo installés ; BSD ; dépend de Pillow (présent) et de `charset-normalizer` (à ajouter) | Paquet `py3-none-any`, aucune compilation | **Retenu** : PDF **et** encodeur QR dans une seule dépendance |
| segno + PDF écrit à la main | 0,28 Mo ; BSD | Pur Python | Écarté : un générateur de PDF maison à maintenir (polices, accents) |
| fpdf2 (+ segno) | LGPL-3.0 (non mesuré ici) | Pur Python | Écarté : deux dépendances, licence plus contraignante |
| WeasyPrint | BSD (non mesuré ici) | Exige Pango, bibliothèque native, pénible sous Windows | Écarté |
| Pillow seul | Présent | Oui | Écarté : pas d'encodeur QR, texte en image donc non accessible |
| PDF produit par le navigateur | — | — | Écarté : ne donne pas de pièce jointe à l'e-mail |

ReportLab n'est **pas une dépendance lourde** au sens de `CLAUDE.md` §1 : ni service, ni framework, ni composant natif.
L'accord préalable de l'utilisateur n'est donc pas requis, mais il doit en être informé (§11, U1).

Essai fait hors dépôt, sur une machine saturée, avec des jetons fictifs :

- l'encodeur de ReportLab produit un QR relu correctement 20 fois sur 20 (version 5, correction M) ;
- 1 billet : 0,24 s et 44 Ko ; 10 billets : 2,0 s et 67 Ko ;
- le composant `QrCodeWidget` tracé module par module prend 4,6 s pour 10 billets : **ne pas l'utiliser**. Prendre
  `reportlab.graphics.barcode.qrencoder` et tracer les modules noirs en un seul chemin (même principe que `qrPath` du front) ;
- le jeton n'apparaît pas en clair dans le fichier, même décompressé.

### 2.2 Règles du PDF (`events/pdf.py`, nouveau)

- `build_tickets_pdf(tickets) -> bytes`, en mémoire, une page A5 par billet. Rien n'est écrit sur disque : aucun fichier
  privé à protéger, et la date affichée est toujours la bonne.
- **Contenu** : Connecte+, titre, date et heure de Kinshasa, lieu, adresse, commune et ville, organisateur, type de billet,
  code court, « Billet 2 sur 3 », QR d'au moins 50 mm avec sa marge, date d'édition, et deux phrases : « Ne partagez pas ce
  billet : seule la première présentation est acceptée. » et « La validité est contrôlée à l'entrée. »
- **Jamais** : nom, téléphone, e-mail, prix, lien de participation en ligne (ECA-06 S5), jeton en texte, jeton ou code dans
  les métadonnées. Titre du document : « Billet Connecte+ ».
- **Même jeton** que l'écran (`tokens.build_token`), donc même contrôle à l'entrée. Aucun changement de `tokens.py`,
  `check_in` ni `verify_ticket`.
- **Texte de l'organisateur** : écrit avec `drawString` et `simpleSplit`. Interdiction d'utiliser `Paragraph`, qui
  interprète un balisage (une faille d'exécution de code y a été publiée, CVE-2023-33733). Pas d'affiche dans le PDF.
- **Police** Vera, fournie par ReportLab : elle couvre le français, pas `ɛ` ni `ɔ` (lingala) ni les emojis. Remplacer
  `ɛ` par `e`, `ɔ` par `o`, et retirer les autres caractères absents de la police.

### 2.3 États

| Situation | PDF | E-mail |
|---|---|---|
| Billet `VALID` | Oui | Oui |
| Billet `USED` ou `CANCELLED` (annulation, remboursement total confirmé) | 409 `no_valid_ticket` | Non envoyé |
| Commande dont une partie des billets est utilisée | Billets `VALID` seulement | Idem |
| Événement reporté | Oui, nouvelle date et mention « Reporté » avec l'ancienne date. Le QR ne change pas | Nouvel e-mail (05e) |
| Événement annulé | Non : les billets sont déjà `CANCELLED` | Avis d'annulation sans pièce jointe (05e) |
| Remboursement demandé mais non confirmé | Le billet reste `VALID` tant que `payments` n'a pas confirmé (règle 8, existant) | Idem |
| Événement terminé, billet non utilisé | Oui | Non envoyé |

## 3. E-mail

### 3.1 Déclenchement

| Option | Verdict |
|---|---|
| Envoi dans la requête ou dans `on_payment_succeeded` | Refusé : attente SMTP sous le verrou de l'événement, pas de reprise |
| Abonné de l'outbox qui envoie l'e-mail | Refusé : ADR 0003 §2.5 interdit l'envoi externe dans la transaction d'un abonné |
| File générique d'e-mails dans `notifications` | Écartée : elle stockerait des textes et des pièces, donc des QR, en base |
| **Ligne `TicketEmail` écrite par `_issue`, dans la même transaction, puis commande cron** | **Retenue** |

La règle 7 est tenue par construction : sans billet émis, pas de ligne, donc pas d'e-mail. Aucun événement de domaine
n'est ajouté : rien de nouveau dans l'outbox ni dans `platform_core`.

### 3.2 Envoi (`events/emails.py` et commande `send_ticket_emails`)

- Cron chaque minute avec `flock`, options `--limit 100` et `--max-seconds 50` (modèle : `send_push`).
- Prise en charge par `UPDATE` conditionnel `PENDING -> SENDING` avec un jeton de verrou (modèle : `platform_core._claim`).
  Une ligne restée `SENDING` plus de 10 minutes est reprise.
- **Tout est relu à l'envoi** : billets, événement, adresse, réglages. Le PDF est construit hors transaction.
- **Échec** : nouvelle tentative après `min(60 s x 2^(n-1), 1 h)`, 8 tentatives (environ 2 h), puis `FAILED`. Adresse refusée
  par le serveur : `FAILED` immédiat. Ligne de plus de 48 h jamais envoyée : `SKIPPED`, raison `expired`.
- **Réglage `ticket_email_enabled` à faux** : aucune ligne écrite, commande sans effet, renvoi refusé en 503.
- **Idempotence** : `dedup_key` unique, donc une seule ligne par émission, même si l'événement de paiement est rejoué.
- **Limite assumée** : un arrêt entre l'acceptation SMTP et l'écriture de `SENT` peut produire un doublon. On préfère un
  doublon (même QR, une seule entrée possible) à une perte. Un `Message-ID` stable, dérivé de la ligne, le rend repérable.
- `last_error` ne garde que la classe de l'exception, jamais son message (il peut citer l'adresse).

### 3.3 À qui et quoi

| Compte | Envoi | Contenu |
|---|---|---|
| Sans e-mail | `SKIPPED`, raison `no_email` | L'écran propose le PDF et l'ajout d'une adresse |
| E-mail **non vérifié** | Avis | « Vos billets sont disponibles dans Connecte+ » et un lien. Ni titre, ni date, ni code, ni QR, ni pièce jointe |
| E-mail **vérifié** | Billets | Titre, date, lieu, type, nombre de billets, lien vers la commande, PDF joint |
| Compte désactivé ou sous sanction bloquante | `SKIPPED`, raison `account_inactive` | — |

Un QR donne l'entrée à qui le présente en premier. L'envoyer à une adresse jamais vérifiée le donnerait au tiers qui la
détient. L'autre option, joindre le PDF à toute adresse, est plus simple mais expose à ce risque et au harcèlement par
e-mail via des billets gratuits. Elle est écartée sauf avis contraire de l'utilisateur (§11, U3).

- Message en texte brut, sans nom, numéro, montant ni jeton. Le lien exige une connexion ; il ne contient aucun jeton.
- Les retours à la ligne du titre sont retirés avant usage dans l'objet (sinon Django refuse l'envoi).
- E-mail transactionnel : il ne dépend pas de la préférence « résumé quotidien ». En-tête `Auto-Submitted: auto-generated`.
- **Renvoi manuel** : par l'acheteur seulement, vers l'adresse de son compte seulement (pas d'adresse libre). Plafonds en
  base, réglables : 3 par commande et 10 par compte sur 24 h. Un envoi déjà en attente est renvoyé tel quel, sans nouvelle ligne.

### 3.4 Transport (`notifications/services.py`, module de dev-B)

```python
def email_channel(user_id) -> str                     # 'none' | 'unverified' | 'verified'
def send_transactional_email(*, user_id, subject, text, attachments=(), require_verified=False, message_key='',
                             connection=None) -> None  # lève EmailUnavailable, EmailRefused (définitif), EmailSendError
```

- `events` ne voit jamais l'adresse. `require_verified=True` est obligatoire dès qu'un PDF est joint : l'adresse est
  recontrôlée au moment de l'envoi, même si elle vient de changer.
- L'adresse vient de `identity.services.get_email_contact(user_id)` (nouveau) : `email` et `verified`, ou `None` si le compte
  est inactif. Tant que 05d n'est pas livré, `verified` vaut toujours faux.
- **Garde** : hors `dev` et `test`, un envoi avec pièce jointe est refusé si `EMAIL_BACKEND` est `console` ou `filebased`.
  Ces moteurs écriraient le PDF, donc un QR utilisable, dans les journaux du conteneur ou sur le disque. Avertissement
  `notifications.W001` au démarrage. Pas d'erreur bloquante : la CI et le démarrage actuels ne changent pas.
- `settings.py` (partagé, lignes ajoutées en fin de section) : `EMAIL_TIMEOUT` (10 s) et `FRONT_PUBLIC_URL` (repli sur
  `SOCIAL_PUBLIC_BASE_URL`). Compléter `.env.example` et `.env.production.example`.

## 4. Politique de remboursement

### 4.1 Où la définir

| Option | Verdict |
|---|---|
| Réglage global seul | Insuffisant : EVT-007 et UF-21 parlent de règles « configurables » par événement |
| Texte par événement seul | Insuffisant : un organisateur peut l'oublier, l'acheteur ne verrait rien |
| **Les deux** : texte de la plateforme toujours affiché, conditions de l'organisateur facultatives | **Retenue** |

Texte libre dans les deux cas. Pas de règle calculée (« remboursable jusqu'à J-2 ») : aucun parcours de demande par
l'acheteur n'existe encore, et la règle juridique n'est pas connue.

**Texte par défaut**, modifiable au back-office. Il décrit ce que le logiciel fait déjà, sans promettre de délai ni de droit :

> Événement annulé : les billets payés ne sont plus valables et une demande de remboursement est ouverte. Elle est examinée
> avant d'être transmise au fournisseur de paiement. Événement reporté : le billet reste valable à la nouvelle date. Pour
> toute autre demande, consultez les conditions de l'organisateur ou contactez-le.

### 4.2 Version acceptée

- `RefundPolicyVersion` : table en ajout seul, adressée par son contenu. `digest` = SHA-256 des deux textes. Un texte modifié
  donne un nouveau `digest`, donc une nouvelle version, sans numéro à gérer (LEG-AC-04, LEG-AC-07).
- La commande pointe la version en vigueur et la date d'acceptation. Un changement ultérieur ne touche pas les commandes passées.
- L'organisateur peut modifier ses conditions après publication : cela ne vaut que pour les achats suivants. L'écran le dit.
- **Affichage** avant le bouton de paiement, billets payants seulement, avec la case « J'ai lu et j'accepte la politique de
  remboursement ». Le front l'exige toujours.
- **Serveur non bloquant par défaut** : sans acceptation transmise, la commande passe, garde la version affichée et
  `accepted_at` vaut `null`. Le réglage `refund_policy_acceptance_required` (faux au départ) rend l'acceptation obligatoire.
  Il évite de casser `seed_demo` et les tests, et laisse le client répondre à Q-ECA-05-4.
- Une version transmise mais **périmée** est toujours refusée (409), avant toute réservation et tout paiement.

## 5. Modèle et migrations (`events`)

ECA-17 livre `0004_default_max_per_order`. Les numéros suivants sont indicatifs : ECA-06 ajoute aussi des migrations. Prendre
le numéro libre au moment du développement, une seule story `events` à la fois côté backend.

**`0005_refund_policy`** (05b)

| Modèle | Champ | Type |
|---|---|---|
| `Event` | `refund_conditions` | `TextField(max_length=2000, blank, default='')` |
| `EventsSettings` | `refund_policy_text` | `TextField(max_length=3000, default=DEFAULT_REFUND_POLICY)` |
| `EventsSettings` | `refund_policy_acceptance_required` | `BooleanField(default=False)` |
| `RefundPolicyVersion` (nouveau) | `digest`, `platform_text`, `organizer_text` | `CharField(64, unique)`, `TextField`, `TextField(blank)` |
| `TicketOrder` | `refund_policy` | `ForeignKey(RefundPolicyVersion, PROTECT, null=True)` (même domaine) |
| `TicketOrder` | `refund_policy_accepted_at` | `DateTimeField(null=True)` |

**`0006_ticket_email`** (05c)

| Modèle | Champ | Type |
|---|---|---|
| `EventsSettings` | `ticket_email_enabled` | `BooleanField(default=False)` : à activer quand le SMTP est prêt |
| `EventsSettings` | `email_resends_per_order_per_day`, `email_resends_per_account_per_day` | `PositiveSmallIntegerField`, 3 et 10 |
| `TicketEmail` (nouveau) | `order` | `ForeignKey(TicketOrder, CASCADE, related_name='emails')` |
| | `kind` | `CharField(10)` : `ISSUED`, `RESENT`, `POSTPONED`, `CANCELLED` |
| | `dedup_key` | `CharField(100, unique)` : `issued:<commande>`, `resent:<commande>:<n>`, `postponed:<commande>:<séquence>`, `cancelled:<commande>` |
| | `status`, `reason` | `CharField(10)` : `PENDING`, `SENDING`, `SENT`, `SKIPPED`, `FAILED` ; `CharField(30)` code |
| | `with_pdf`, `attempts`, `next_attempt_at`, `sent_at` | booléen, entier, dates |
| | `locked_at`, `locked_by`, `last_error` | date, `CharField(64)`, `CharField(100)` |

Index `(status, next_attempt_at)` et `(order, created_at)`. Aucune adresse, aucun jeton, aucun texte n'est stocké.

- **Portabilité** : unicités inconditionnelles, longueurs explicites, ORM seul.
- **Données** : aucune migration de données. Les commandes existantes gardent `refund_policy = null` et aucun e-mail rétroactif.
- **Retour arrière** : `migrate events 0004` supprime les colonnes et tables. Après mise en production, cela détruirait la preuve
  d'acceptation : à ne plus faire sans accord.
- **Admin** : `RefundPolicyVersion` et `TicketEmail` en lecture seule. Les réglages sont déjà journalisés avec l'ancien et le
  nouveau texte (`SingletonSettingsAdminMixin`).

## 6. Contrat d'API (figé pour 05a, 05b, 05c)

Préfixe `/api/v1/events/`. Toutes ces routes exigent un compte connecté et ignorent `X-Context`. Un objet d'un tiers reçoit le
même `404 not_found` qu'un objet absent. Erreurs `{"detail", "code"}` ou erreurs de champ DRF.

### 6.1 PDF (05a)

| Route | Réponse 200 |
|---|---|
| `GET tickets/<uuid>/pdf/` | Le billet, `billet-TKT-XXXXXXXX.pdf` |
| `GET orders/<uuid>/pdf/` | Tous les billets `VALID` de la commande, `billets-<8 premiers caractères de l'id>.pdf` |

En-têtes : `Content-Type: application/pdf`, `Content-Disposition: attachment`, `Cache-Control: private, no-store`,
`X-Content-Type-Options: nosniff`.

| Statut | `code` | Cas |
|---|---|---|
| 401 | `not_authenticated` | Sans jeton |
| 404 | `not_found` | Billet ou commande absent ou d'un tiers |
| 409 | `no_valid_ticket` | Billet utilisé ou annulé ; commande non confirmée ou sans billet valide |
| 429 | `throttled` | Plus de 60 PDF par heure et par compte (limiteur déclaré dans `events`, modèle `PurchaseThrottle`) |

Le client envoie `Accept: application/pdf, application/json`. **Avec `application/pdf` seul, DRF répond 406** (vérifié sur une
vue aux réglages par défaut). Voir la dette D1, §10.

### 6.2 Politique (05b)

`EventDetail` et `ManagedEvent` gagnent `refund_policy`, qui vaut `null` si l'événement n'a aucun type payant actif :

```json
"refund_policy": {"version": "<64 caractères hexadécimaux>", "platform_text": "…", "organizer_text": ""}
```

- `version` est opaque. `EventCard` ne change pas : l'accueil et les listes n'ont rien à adapter.
- `ManagedEvent` gagne `"refund_conditions": "…"`. `POST manage/` et `PATCH manage/<id>/` acceptent `refund_conditions`
  (facultatif, 2000 caractères au plus, vide accepté, mots interdits refusés comme pour la description).

`POST <id>/orders/` accepte un champ de plus :

```json
{"ticket_type_id": "uuid", "quantity": 2, "accepted_refund_policy": "<version>", "payment": {"method": "MPESA", "msisdn": "+243XXXXXXXXX"}}
```

| Cas (type payant) | Réponse |
|---|---|
| Version en vigueur | Commande créée, `accepted_at` renseigné |
| Champ absent, réglage faux | Commande créée, `accepted_at: null` |
| Champ absent, réglage vrai | `400 {"accepted_refund_policy": ["Acceptez la politique de remboursement pour continuer."]}` |
| Version différente | `409 refund_policy_changed`, avec `refund_policy` (objet à jour) ; ni réservation, ni paiement |
| Rejeu de la même `Idempotency-Key` | Champ ignoré, commande d'origine renvoyée |

Type gratuit : champ ignoré, `refund_policy: null`.

### 6.3 `Order` : champs ajoutés

Présents dans `POST <id>/orders/` et `GET orders/<id>/`, **absents** de la liste `GET orders/` (ni poids ni requêtes en plus) :

```json
"refund_policy": {"version": "…", "platform_text": "…", "organizer_text": "", "accepted_at": "2026-12-24T10:00:00+01:00"},
"email_delivery": {"status": "SENT", "reason": "", "with_pdf": true, "sent_at": "2026-12-24T10:01:12+01:00", "can_resend": true}
```

- `refund_policy` : `null` pour un billet gratuit ou une commande antérieure.
- `email_delivery` : `null` si l'envoi est désactivé ou si la commande n'est pas `CONFIRMED`. `status` : `NONE` (jamais demandé),
  `PENDING` (couvre aussi `SENDING`), `SENT`, `SKIPPED`, `FAILED`. `reason` : `no_email`, `account_inactive`, `no_valid_ticket`,
  `event_ended`, `address_refused`, `send_failed`, `expired` ou vide.

### 6.4 Renvoi (05c)

`POST orders/<uuid>/email/`, corps vide. Réponse `202 {"email_delivery": {…}}`.

| Statut | `code` | Cas |
|---|---|---|
| 404 | `not_found` | Commande absente ou d'un tiers |
| 409 | `no_valid_ticket` | Aucun billet valide, ou événement terminé |
| 409 | `email_missing` | Compte sans e-mail |
| 429 | `email_resend_limit` | Plafond atteint ; `Retry-After` arrondi à la minute supérieure |
| 503 | `ticket_email_disabled` | Envoi désactivé |

### 6.5 Vérification de l'e-mail (05d, `identity`) : proposition, à figer après la fusion d'ECA-04b

| Route | Corps | Réponse et erreurs |
|---|---|---|
| `GET accounts/me/` | | Ajoute `email_verified` (lecture seule) |
| `POST accounts/me/email/code/` | vide | `202` ; `409 email_missing`, `409 email_already_verified`, `429`, `503 email_send_failed` |
| `POST accounts/me/email/verify/` | `{"code": "123456"}` | `200 {"email", "email_verified": true}` ; `400 code_invalid` (neutre) ; `429` |

- `User.verified_email` garde l'adresse prouvée ; `email_verified` est vrai si elle est égale à `email`. Tout changement
  d'adresse, admin compris, annule ainsi la vérification sans code particulier.
- Code à 6 chiffres haché, 10 minutes, 3 tentatives, usage unique (règles d'`OtpCode`), dans une table propre liée au compte.
  Le code, plutôt qu'un lien, prouve que la même personne tient la session et la boîte.
- L'ajout d'une adresse passe par `PATCH accounts/me/` (existant) ; il manque l'écran. Changer une adresse déjà vérifiée doit
  exiger le mot de passe actuel, comme pour le téléphone.

## 7. Découpage en livraisons

| ID | Contenu | Agent | Taille | Dépend de |
|---|---|---|---|---|
| ECA-05a | PDF : `events/pdf.py`, deux routes, `requirements.txt` | dev-backend | S | ECA-17 |
| ECA-05b | Politique : modèle, migration, services, sérialiseurs, admin | dev-backend | M | 05a (mêmes fichiers) |
| ECA-05c | E-mail : modèle, migration, `emails.py`, commande, renvoi, transport `notifications` | dev-backend | M | 05b (mêmes fichiers), 05a (PDF) |
| ECA-05d | Vérification de l'e-mail et écran Paramètres | dev-backend, dev-frontend | M | ECA-04b (migrations `identity`) |
| ECA-05e | E-mails de report et d'annulation (deux abonnés dans `events/subscribers.py`) | dev-backend | S | 05c |
| ECA-05f | Front des livraisons a, b et c | dev-frontend | M | Contrat §6 |
| ECA-05g | Audit de 05a, 05c et 05d ; relecture de tout ; recette | auditeur-securite, relecteur-code, qa-testeur | — | Chaque livraison |

- **En parallèle** : 05f avec 05a (contrat figé, données simulées) ; 05d avec 05b et 05c (autre application).
- **En série** : 05a, 05b, 05c, 05e touchent les mêmes fichiers d'`events`. Une seule story `events` à la fois, ECA-06 comprise.
- **Chacune est livrable seule** : sans 05d, l'e-mail part comme avis sans billet et le PDF reste téléchargeable.

**Fichiers backend**
- 05a : `events/pdf.py`, `views.py`, `urls.py`, `services.py` (`valid_tickets_for_pdf`), `tests_pdf.py`, `requirements.txt`.
- 05b : `events/policy.py`, `models.py`, `services.py` (`_reserve`, sous le verrou de l'événement ; `_check_content`),
  `serializers.py`, `admin.py`, `tests_refund_policy.py`.
- 05c : `events/emails.py`, `models.py`, `services.py` (`_issue`, `request_resend`), `serializers.py`, `views.py`, `urls.py`,
  `management/commands/send_ticket_emails.py`, `tests_ticket_emails.py` ; `notifications/services.py` et `checks.py` ;
  `identity/services.py` (`get_email_contact`) ; `settings.py`, `.env*.example`, `backend/cron/crontab`.

**Fichiers frontend (05f)**
- `lib/recruitment.ts` : corriger l'en-tête `Accept` de `downloadPrivatePdf`, puis réutiliser `usePrivateDownload`.
- `TicketCard.tsx` : « Télécharger le PDF » si `showsQr(ticket)`. `EventOrder.tsx` : « Télécharger mes billets », politique
  acceptée, état de l'e-mail et bouton « Renvoyer ».
- `TicketPurchase.tsx` : politique et case dans les `children` de `PaymentForm`, sans modifier ce composant partagé. Sur
  `refund_policy_changed`, afficher le nouveau texte, décocher la case et ne rien renvoyer automatiquement.
- `EventForm.tsx` : champ « Conditions de remboursement ». `api/types.ts` (fin de fichier), `fr-events.ts`, `EVENT_CODES`.
- Aucun changement du service worker : `isTicketingPrivateRequest` couvre déjà ces routes (ajouter le test).

## 8. Critères d'acceptation et tests

**05a — PDF**
- [ ] CA-1. Le titulaire d'un billet `VALID` reçoit un fichier commençant par `%PDF-` avec les quatre en-têtes du §6.1.
- [ ] CA-2. La grille du QR du PDF code exactement le `qr_token` renvoyé par l'API ; ce jeton est accepté par `check_in`.
- [ ] CA-3. Un tiers, l'organisateur et un membre de son équipe reçoivent 404 ; un anonyme reçoit 401.
- [ ] CA-4. Billet `USED`, `CANCELLED`, commande en attente ou remboursée : 409 `no_valid_ticket`.
- [ ] CA-5. Commande de 3 billets dont 1 utilisé : 2 pages.
- [ ] CA-6. Le fichier décompressé ne contient ni le jeton, ni le nom, le téléphone ou l'e-mail du titulaire.
- [ ] CA-7. Après un report, le même billet affiche la nouvelle date et la mention « Reporté », avec le même jeton.
- [ ] CA-8. Un titre avec `<font>`, accents, `ɛ` et emoji produit un PDF sans erreur, balises affichées telles quelles.

**05b — Politique**
- [ ] CA-9. La fiche d'un événement payant expose la politique ; celle d'un événement gratuit renvoie `null`.
- [ ] CA-10. Un achat avec la version en vigueur garde cette version et la date. Modifier ensuite le texte de la plateforme ou de
  l'organisateur ne change rien à la commande.
- [ ] CA-11. Une version périmée donne 409, sans commande, sans réservation et sans paiement créés.
- [ ] CA-12. Réglage faux : l'achat sans acceptation passe avec `accepted_at: null`. Réglage vrai : 400, aucune commande.
- [ ] CA-13. Deux événements aux textes identiques partagent une seule `RefundPolicyVersion`.
- [ ] CA-14. La modification du texte de la plateforme est dans l'`AuditLog`, avec l'ancien et le nouveau texte.

**05c — E-mail**
- [ ] CA-15. Commande `PENDING_PAYMENT`, webhook non signé ou montant discordant : aucune ligne `TicketEmail`.
- [ ] CA-16. Webhook signé reçu deux fois et événement rejoué : une ligne, un message.
- [ ] CA-17. Adresse vérifiée : PDF joint. Adresse non vérifiée : ni pièce jointe, ni titre, ni date, ni code dans le message.
- [ ] CA-18. Sans e-mail, compte désactivé, billets annulés entre-temps : `SKIPPED` avec la bonne raison, aucun message.
- [ ] CA-19. Échec SMTP simulé : l'achat reste confirmé, la ligne est reprise à l'échéance, puis `FAILED` après 8 tentatives.
- [ ] CA-20. Deux exécutions simultanées n'envoient qu'un message ; une ligne `SENDING` périmée est reprise.
- [ ] CA-21. Le 4e renvoi en 24 h reçoit 429 avec `Retry-After` ; un double clic ne crée qu'une ligne.
- [ ] CA-22. Après un parcours complet, la chaîne `CPT1.` et l'adresse sont absentes de l'outbox, de l'`AuditLog`, de
  `TicketEmail` et des journaux (`assertLogs`).
- [ ] CA-23. Hors `dev` et `test`, avec le moteur `console`, l'envoi avec pièce jointe est refusé.

**05d, 05e, 05f**
- [ ] CA-24 (05d). Changer d'adresse remet `email_verified` à faux ; un code expiré, faux ou réutilisé donne la même erreur.
- [ ] CA-25 (05e). Un report envoie un e-mail par commande avec la nouvelle date ; deux reports rapprochés n'envoient que le
  dernier. Une annulation envoie un avis sans pièce jointe et sans promettre un remboursement effectué.
- [ ] CA-26 (05f). Le bouton de paiement reste inactif tant que la case n'est pas cochée ; aucune case pour un billet gratuit.
- [ ] CA-27 (05f). Hors ligne, les boutons PDF et « Renvoyer » sont désactivés avec un message.

**Commandes** : tests ciblés `apps.events`, `apps.notifications`, `apps.identity`, `apps.common` ; `makemigrations --check --dry-run` ;
`migrate` sur base vierge ; front `npm run lint && npm run test && npm run build`. Suite complète avant le push de 05c, qui touche
`settings.py` et une migration. Le nombre de requêtes de `GET orders/` et `GET tickets/` ne doit pas augmenter.

## 9. Demandes à dev-A et zones partagées

`payments` : **aucune modification nécessaire**. À lui demander, sans bloquer :

1. Une lecture publique du remboursement d'un paiement (statut, montant, devise, total ou partiel). Aujourd'hui `events` ne
   sait afficher que « demande ouverte », pas « approuvé » ni « remboursé » (règle 8, fin du parcours UF-21).
2. Confirmer le comportement voulu en cas de remboursement **partiel** : aujourd'hui les billets restent valables.

`common` : ajouter `send_ticket_emails` à `SCHEDULED_COMMANDS` (`common/tests.py`), en même temps que la ligne de
`backend/cron/crontab`. `seed_demo` devra transmettre `accepted_refund_policy` si le réglage devient obligatoire. Rien à ajouter à
`EXPECTED_PUBLIC` ni à `platform_core`. Prévenir aussi dev-A pour `requirements.txt` et `settings.py`.

## 10. Risques et dettes

**Risques de sécurité**

| Risque | Mesure |
|---|---|
| Le PDF est un titre au porteur : qui le copie peut entrer le premier | Phrase d'avertissement, second scan refusé (existant), pas de PDF pour un tiers ni pour l'équipe |
| E-mail d'un tiers sur le compte | Pas de billet sans adresse vérifiée ; contrôle refait à l'envoi |
| Envois abusifs vers une victime | Une ligne par commande, plafonds de renvoi, avis neutre |
| QR dans les journaux | Garde sur le moteur d'e-mail, erreurs réduites à leur classe, aucun jeton en base |
| Injection par le titre ou les conditions | Pas de `Paragraph`, objet nettoyé, texte brut partout |
| Charge processeur des PDF | 60 par heure et par compte ; surveiller si `max_tickets_per_order` dépasse 20 |

- **Rotation de `EVENTS_TICKET_SECRET`** : elle invalide désormais les PDF déjà envoyés ou imprimés, alors que l'écran se met à
  jour seul. Procédure devops : ne changer la clé qu'en cas de fuite, puis demander aux titulaires de télécharger à nouveau.
- **Rebonds SMTP** : non traités en V1. `SENT` signifie « accepté par le serveur d'envoi », pas « lu ». L'écran le dit ainsi.
- **Serveur de démonstration** : adresses en `example.com`. Garder `ticket_email_enabled` à faux, ou le moteur `dummy`.

**Dettes constatées, hors de ce plan**

- **D1.** `downloadPrivatePdf` envoie `Accept: application/pdf`, que DRF refuse en 406 par défaut. Le téléchargement des CV et des
  documents d'appels d'offres est donc probablement cassé. Non reproduit sur ces routes : à vérifier. 05f corrige la fonction commune.
- **D2.** `events.order.refundRequested` dit « auprès de l'organisateur », alors que c'est le personnel financier de Connecte+ qui
  approuve. À corriger selon la réponse à Q-ECA-05-5.
- **D3.** `legal_texts/confidentialite.md` parle d'un « billet nominatif » ; aucun nom n'y figure. Ajouter aussi l'envoi par e-mail
  et le prestataire d'envoi (LEG-PRV-06, LEG-PRV-07).
- **D4.** Demande de remboursement par l'acheteur et choix après un report : L2-04, non couvert ici.

## 11. Questions

Aucune ne bloque le développement. Le comportement par défaut s'applique tant que la réponse manque.

**Au client**

| ID | Question | Recommandation | Par défaut |
|---|---|---|---|
| Q-ECA-05-1 | Annulation (LEG-EVT-02) : remboursement intégral ? Délai ? Qui supporte les frais du fournisseur ? | Intégral, délai annoncé, frais à trancher avec le juriste | Demande ouverte pour le montant payé, aucun délai affiché |
| Q-ECA-05-2 | Report : l'acheteur peut-il choisir le remboursement ? Pendant combien de temps ? | Oui, dans un délai court réglable (à développer avec L2-04) | Billet valable à la nouvelle date, pas de choix proposé |
| Q-ECA-05-3 | L'organisateur peut-il écrire ses propres conditions, même « non remboursable » ? Quel texte prévaut ? | Oui, sans réduire le minimum fixé par la plateforme | Les deux textes affichés, sans clause de priorité |
| Q-ECA-05-4 | Faut-il une acceptation explicite, ou une simple mention suffit-elle ? | Case à cocher, version conservée | Case à l'écran, non exigée par le serveur |
| Q-ECA-05-5 | Qui répond à l'acheteur pour un remboursement : l'organisateur ou Connecte+ ? | Organisateur d'abord, Connecte+ pour l'annulation | Texte par défaut du §4.1 |
| Q-ECA-05-6 | Le billet doit-il porter un nom (LEG-EVT-06) ? | Non en V1 : moins de données, billets achetés pour des proches | Aucun nom |

Le texte par défaut du §4.1 est à faire valider avec les CGU. La vente publique de billets reste conditionnée à LEG-EVT-01 et 02.

**À l'utilisateur**

| ID | Point | Recommandation |
|---|---|---|
| U1 | Ajout de ReportLab 4.5.1 (BSD, non lourd) à `requirements.txt` | Pour information, développement possible sans attendre |
| U2 | Fournisseur d'envoi, domaine expéditeur, SPF, DKIM et DMARC : service externe, **accord requis** | Choisir avant d'activer `ticket_email_enabled` ; tout le reste se développe et se teste sans |
| U3 | Adresse non vérifiée : avis sans billet, alors que le CDC dit « envoyé par e-mail » | Garder l'avis, et livrer 05d pour rendre l'envoi complet |
| U4 | Priorité de 05d : les comptes créés par téléphone n'ont pas d'e-mail et aucun écran ne permet d'en ajouter un | La livrer juste après 05c ; sans elle, presque personne ne recevra ses billets par e-mail |
