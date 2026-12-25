# Lancer la démonstration de Connecte+

Pour un poste de développement uniquement. Toutes les données sont **fictives** (e-mails `example.com`, numéros `+243 000 …`, images générées sur place, prix illustratifs).

## 1. Préparer `backend/.env`

Copier `backend/.env.example` en `backend/.env` s'il n'existe pas, puis vérifier `DEBUG=True` et `DJANGO_ENV=dev`. Ajouter les variables du faux fournisseur de paiement :

```
PAYMENTS_PROVIDER=fake
PAYMENTS_ALLOW_FAKE_PROVIDER=True
PAYMENTS_FAKE_WEBHOOK_SECRET=<une chaîne au choix, propre à ce poste>
PAYMENTS_FAKE_AUTO_DELIVER=True
```

- `PAYMENTS_FAKE_AUTO_DELIVER` : pendant la démonstration, un achat est confirmé tout seul quelques secondes après (`PAYMENTS_FAKE_DELIVER_DELAY_SECONDS`, 4 par défaut), par un webhook signé. Sinon : `python manage.py fake_provider_deliver --all`.
- Sans les trois premières variables, `seed_demo` crée tout sauf les promotions et le dit.
- Facultatif, pour montrer un remboursement dans le back-office : `PAYMENTS_DEMO_STAFF_BYPASS=True`.

Ces variables sont refusées en production.

## 2. Backend (depuis `backend/`)

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py setup_roles
python manage.py seed_demo                     # ou : seed_demo --password "<mot de passe de démo>"
python manage.py createsuperuser               # facultatif : back-office http://localhost:8000/admin/
python manage.py runserver 8000
```

- `seed_demo` prend **quelques minutes** (environ 3 à 4 minutes à la première exécution sur le poste d'essai) : la lancer avant la réunion, et **avant** `runserver` (SQLite n'accepte qu'un écrivain à la fois).
- Sans `--password`, un mot de passe commun est généré et **affiché une seule fois** à la console : le noter. Il n'est écrit dans aucun fichier.
- Perdu ? Relancer `seed_demo --password "<nouveau>"` : il est appliqué à tous les comptes de démonstration.
- `seed_demo` refuse de tourner si `DEBUG` est faux ou si `DJANGO_ENV` vaut `production`.
- Relancer ne duplique rien. `--days N` (1 à 30, 21 par défaut) règle la profondeur de l'historique des graphiques.
- Pour repartir de zéro, utiliser une base neuve (par exemple `DB_NAME=demo.sqlite3` dans `.env`, puis `migrate`) plutôt que de supprimer la base de travail.

## 3. Front (depuis `frontend/`)

```bash
npm install
cp .env.example .env        # VITE_API_URL=http://localhost:8000/api/v1/
npm run dev                 # http://localhost:8080
```

## 4. Comptes créés

Connexion par e-mail, mot de passe commun.

| E-mail (`@example.com`) | Rôle |
|---|---|
| `demo.alice`, `demo.benoit` | Particuliers (achètent, notent, vendent aussi) |
| `demo.chantal`, `demo.david`, `demo.esther` | Particuliers (acheteurs) |
| `demo.prestataire` | Prestataire individuel « Patrick Services Démo » |
| `demo.gerant.tech` | Administrateur principal, « Démo Fleuve Informatique » (entreprise) |
| `demo.admin.tech`, `demo.editeur.tech` | Administrateur, Éditeur de la même organisation |
| `demo.gerant.mode` | Administrateur principal, « Boutique Exemple Mabele » |
| `demo.analyste.tech` | Analyste, « Boutique Exemple Mabele » (l'équipe de « Démo Fleuve Informatique » atteint déjà les 3 membres du plan gratuit) |
| `demo.gerant.ong` | Administrateur principal, « ONG Exemple Avenir » |
| `demo.membre.ong` | Membre de l'ONG |
| `demo.gerant.auto` | Administrateur principal, « Garage Fictif Tembo » |
| `demo.gerant.events` | Administrateur principal, « Démo Scène Events » |
| `demo.support` | Personnel, groupe **Support** (demandes d'aide) : back-office `/admin/` |
| `demo.finance` | Personnel, groupe **Finance** (paiements, remboursements) |
| `demo.verif` | Personnel, groupe **Vérification** (pièces KYB ; a validé les pièces semées) |
| `demo.admin` | Personnel, groupe **Administrateur** (interrupteurs de fonctionnalités `/admin/features`, réglages) |

Les comptes du personnel ont le mot de passe commun (`--password`) et l'accès au back-office ; leurs droits viennent des groupes de `setup_roles` (lancé aussi par `seed_demo`).

## 5. Parcours à montrer

1. **Visiteur** : accueil, marketplace (`/marketplace`) avec filtres par commune et catégorie, prix en USD, en CDF et « sur devis ». Les emplacements « Sponsorisé » sont distincts des résultats.
2. **Fiche d'offre** : « Ordinateur portable reconditionné 14 pouces » (galerie, quatre avis, réponse du vendeur, partage).
3. **Annuaire et page d'organisation** (`/businesses`) : « Démo Fleuve Informatique » (publications, offres, abonnés, note).
4. **Particulier** (`demo.alice`) : favoris, suivi (`/following`), notifications de publications, messagerie (`/messages`).
5. **Administrateur principal** (`demo.gerant.tech`) : choisir le contexte de l'organisation, tableau de bord (graphiques de vues, contacts), équipe et rôles, demandes reçues, publications, promotion active (`/billing`).
6. **Droits par rôle** : se connecter en `demo.analyste.tech`, contexte « Boutique Exemple Mabele » (statistiques sans publication), puis `demo.membre.ong` (espace interne seulement).
7. **Achat d'une promotion en direct** (`demo.gerant.auto`) : « Promouvoir » depuis une offre, numéro de test terminé par `0001` (succès) ou `0002` (échec), par exemple `+243000000001` ; suivre le paiement jusqu'à la confirmation.
8. **Plans** (`/plans`) : prix et quotas **de démonstration**, non validés par le client.

## Modules récents : scénarios pas à pas

`seed_demo` les prépare tous, pour que la démonstration ne parte d'aucun écran vide. Tous les interrupteurs de fonctionnalités (back-office, « Interrupteurs ») sont allumés.

**Près de moi (localisation).** Les offres et les organisations de Kinshasa ont une position approximative (communes variées, arrondie à la grille du réglage « géolocalisation » ; la position exacte n'est jamais enregistrée ni publique) et `demo.alice` a donné son consentement.
1. Se connecter en `demo.alice`, ouvrir la marketplace, choisir « Près de moi ». Les résultats sont triés par distance, arrondie.
2. Retirer le consentement dans les paramètres : « Près de moi » se désactive (et les empreintes de provenance du compte sont supprimées). Le redonner pour rejouer.

**Diffusion sur Facebook (page fictive).** « Démo Fleuve Informatique » est reliée à une page fictive (fournisseur `fake`, jeton fictif : rien n'est publié chez Meta).
1. `demo.gerant.tech`, contexte de l'organisation, écran de diffusion sociale : la page connectée et ses options (événements, campagnes, emplois).
2. Trois publications sont en file : deux envoyées, **une en échec** avec son motif. Cliquer « Relancer » : elle repasse en attente.
3. Lancer `python manage.py publish_social_posts` (voir plus bas) : elle part. Publier un emploi ou un événement crée une nouvelle publication.

**Support.** `demo.alice` a deux demandes : une ouverte, une résolue avec la réponse du personnel.
1. `demo.alice` : Aide, « Mes demandes » ; lire la réponse, ouvrir une nouvelle demande.
2. `demo.support` : back-office (ou écran du personnel), liste des demandes, répondre à la demande ouverte, changer son statut. Alice reçoit une notification (après `dispatch_outbox`).

**Notifications push et préférences.** `demo.alice` a un abonnement push **fictif** (endpoint HTTPS inventé : rien n'est envoyé à un vrai navigateur ; `WEBPUSH_PROVIDER=fake`) et des préférences : push coupé pour « Annonce bientôt expirée », e-mail coupé pour « Nouveau commentaire », résumé quotidien actif.
1. `demo.alice` : Paramètres, notifications : constater les réglages ; les modifier.
2. Résumé quotidien : `python manage.py send_daily_digest` (e-mail affiché dans la console du serveur en développement).

**Pièces de vérification (KYB) et badges précis.** « Démo Fleuve Informatique », « Boutique Exemple Mabele » et « ONG Exemple Avenir » ont leurs pièces exigées validées par `demo.verif`, à des dates de décision variées.
1. Page publique d'une de ces organisations : les badges disent précisément ce qui a été vérifié (par exemple « Existence juridique vérifiée (RCCM) »), jamais « sûr » ni « recommandé ».
2. `demo.gerant.tech`, écran de vérification : état de chaque pièce.
3. **Expiration** : `seed_demo` règle lui-même la durée de validité des pièces exigées (12 mois, via le service d'identité, journalisée dans l'AuditLog) avant de valider les pièces. Les décisions semées ayant 10, 60, 150 et 340 jours, les badges ont des échéances variées dont une dans environ 20 jours. Hors démonstration, la durée se règle dans le back-office (« Pièces exigées par type d'organisation », champ « Validité en mois ») ; sans durée, aucun badge n'expire.

**Personnel.** Se connecter à `/admin/` en `demo.support` (demandes d'aide uniquement) puis en `demo.finance` (paiements) : chaque compte ne voit que les écrans de son groupe. `demo.verif` : validation des pièces ; `demo.admin` : changement des interrupteurs et des réglages de la plateforme.

### Commandes planifiées à lancer à la main

En production elles sont lancées par cron ; pendant la démonstration, depuis `backend/` :

```bash
python manage.py dispatch_outbox        # diffuse les événements en attente (notifications, publications en file, etc.)
python manage.py publish_social_posts   # envoie (ou reprend) les publications sociales en file
python manage.py send_daily_digest      # résumé quotidien par e-mail (un par compte et par jour)
```

## Messagerie et notifications en direct

`python manage.py runserver 8000` lance **Daphne** : il sert à la fois l'API et les WebSocket (`/ws/messaging/`, `/ws/notifications/`). Rien d'autre à installer ni à configurer (pas de Redis). À la ligne de démarrage, vérifier la mention « Starting ASGI/Daphne ».

Scénario (deux navigateurs, ou une fenêtre privée) :

1. Fenêtre A : `demo.alice`, ouvrir une offre de « Démo Fleuve Informatique », envoyer un message, puis aller sur `/messages` et ouvrir la conversation.
2. Fenêtre B : `demo.gerant.tech`, choisir le contexte de l'organisation, ouvrir `/messages` : répondre. La réponse apparaît chez Alice **sans recharger**, sous le nom de l'organisation ; la pastille des messages et la cloche se mettent à jour.
3. `demo.admin.tech` voit la même boîte d'équipe (un message lu par un membre est lu pour l'équipe). `demo.editeur.tech` n'y a pas accès.
4. Repli : arrêter puis relancer le serveur ; le bandeau « Réception en direct indisponible » s'affiche, puis la connexion revient seule. Sans WebSocket, la conversation s'actualise toutes les 5 s.

Limites : **une seule instance** de serveur (couche de diffusion en mémoire) ; ce qui est créé par un autre processus (commande cron, `fake_provider_deliver`) n'est pas poussé en direct, il apparaît à l'actualisation périodique.

## 6. Limites à connaître

- Les badges de vérification viennent de pièces fictives validées par le compte `demo.verif` : ils illustrent le fonctionnement, pas une vérification réelle. Leur date d'expiration dépend de la durée de validité réglée en back-office (voir plus haut).
- La page Facebook, l'abonnement push et les publications sociales sont fictifs ; le fournisseur `meta` n'a jamais été utilisé.
- Les vues, partages et contacts journaliers des graphiques sont **simulés** ; ils ne correspondent pas un à un aux demandes de contact visibles.
- Pour la démonstration, les comptes, contacts et avis sont antidatés afin de respecter les délais du droit d'avis.
- Aucun paiement réel : le faux fournisseur ne débite rien.
- Un particulier qui vient d'être inscrit ne peut pas noter tout de suite (délais réels) : utiliser les comptes semés.
