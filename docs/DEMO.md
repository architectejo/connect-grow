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
| `demo.admin.tech`, `demo.editeur.tech`, `demo.analyste.tech` | Administrateur, Éditeur, Analyste de la même organisation |
| `demo.gerant.mode` | Administrateur principal, « Boutique Exemple Mabele » |
| `demo.gerant.ong` | Administrateur principal, « ONG Exemple Avenir » |
| `demo.membre.ong` | Membre de l'ONG |
| `demo.gerant.auto` | Administrateur principal, « Garage Fictif Tembo » |
| `demo.gerant.events` | Administrateur principal, « Démo Scène Events » |

## 5. Parcours à montrer

1. **Visiteur** : accueil, marketplace (`/marketplace`) avec filtres par commune et catégorie, prix en USD, en CDF et « sur devis ». Les emplacements « Sponsorisé » sont distincts des résultats.
2. **Fiche d'offre** : « Ordinateur portable reconditionné 14 pouces » (galerie, quatre avis, réponse du vendeur, partage).
3. **Annuaire et page d'organisation** (`/businesses`) : « Démo Fleuve Informatique » (publications, offres, abonnés, note).
4. **Particulier** (`demo.alice`) : favoris, suivi (`/following`), notifications de publications, messagerie (`/messages`).
5. **Administrateur principal** (`demo.gerant.tech`) : choisir le contexte de l'organisation, tableau de bord (graphiques de vues, contacts), équipe et rôles, demandes reçues, publications, promotion active (`/billing`).
6. **Droits par rôle** : se connecter en `demo.analyste.tech` (statistiques sans publication) puis `demo.membre.ong` (espace interne seulement).
7. **Achat d'une promotion en direct** (`demo.gerant.auto`) : « Promouvoir » depuis une offre, numéro de test terminé par `0001` (succès) ou `0002` (échec), par exemple `+243000000001` ; suivre le paiement jusqu'à la confirmation.
8. **Plans** (`/plans`) : prix et quotas **de démonstration**, non validés par le client.

## Messagerie et notifications en direct

`python manage.py runserver 8000` lance **Daphne** : il sert à la fois l'API et les WebSocket (`/ws/messaging/`, `/ws/notifications/`). Rien d'autre à installer ni à configurer (pas de Redis). À la ligne de démarrage, vérifier la mention « Starting ASGI/Daphne ».

Scénario (deux navigateurs, ou une fenêtre privée) :

1. Fenêtre A : `demo.alice`, ouvrir une offre de « Démo Fleuve Informatique », envoyer un message, puis aller sur `/messages` et ouvrir la conversation.
2. Fenêtre B : `demo.gerant.tech`, choisir le contexte de l'organisation, ouvrir `/messages` : répondre. La réponse apparaît chez Alice **sans recharger**, sous le nom de l'organisation ; la pastille des messages et la cloche se mettent à jour.
3. `demo.admin.tech` voit la même boîte d'équipe (un message lu par un membre est lu pour l'équipe). `demo.editeur.tech` et `demo.analyste.tech` n'y ont pas accès.
4. Repli : arrêter puis relancer le serveur ; le bandeau « Réception en direct indisponible » s'affiche, puis la connexion revient seule. Sans WebSocket, la conversation s'actualise toutes les 5 s.

Limites : **une seule instance** de serveur (couche de diffusion en mémoire) ; ce qui est créé par un autre processus (commande cron, `fake_provider_deliver`) n'est pas poussé en direct, il apparaît à l'actualisation périodique.

## 6. Limites à connaître

- Aucun badge de vérification n'est semé (il faudrait des pièces et une décision du personnel). Ne pas le promettre à partir de ces données.
- Les vues, partages et contacts journaliers des graphiques sont **simulés** ; ils ne correspondent pas un à un aux demandes de contact visibles.
- Pour la démonstration, les comptes, contacts et avis sont antidatés afin de respecter les délais du droit d'avis.
- Aucun paiement réel : le faux fournisseur ne débite rien.
- Un particulier qui vient d'être inscrit ne peut pas noter tout de suite (délais réels) : utiliser les comptes semés.
