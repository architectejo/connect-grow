"""Contenu FICTIF de la démonstration (commande `seed_demo`). Rien ici n'est une règle métier ni une valeur réelle.

Noms, personnes et entreprises sont inventés et portent « Démo », « Exemple » ou « Fictif ». E-mails en
`example.com`, numéros en `+243 000 ...` (préfixe non attribué à un opérateur). Les prix sont illustratifs.
"""

EMAIL_DOMAIN = 'example.com'

# clé : (nom complet, numéro, commune)
ACCOUNTS = {
    'alice': ("Alice Démo", '+243000000101', 'Gombe'),
    'benoit': ("Benoît Exemple", '+243000000102', 'Limete'),
    'chantal': ("Chantal Fictive", '+243000000103', 'Lemba'),
    'david': ("David Essai", '+243000000104', 'Ngaliema'),
    'esther': ("Esther Modèle", '+243000000105', 'Kalamu'),
    'prestataire': ("Patrick Prestataire Démo", '+243000000201', 'Bandalungwa'),
    'gerant.tech': ("Grâce Gérante Démo", '+243000000301', 'Gombe'),
    'gerant.mode': ("Merveille Gérante Démo", '+243000000302', 'Kasa-Vubu'),
    'gerant.ong': ("Olivier Responsable Démo", '+243000000303', 'Makala'),
    'gerant.auto': ("Arsène Gérant Démo", '+243000000304', 'Limete'),
    'gerant.events': ("Ruth Organisatrice Démo", '+243000000305', 'Kintambo'),
    'admin.tech': ("Hervé Administrateur Démo", '+243000000401', 'Barumbu'),
    'editeur.tech': ("Sarah Éditrice Démo", '+243000000402', 'Lingwala'),
    'analyste.tech': ("Junior Analyste Démo", '+243000000403', 'Matete'),
    'membre.ong': ("Naomie Membre Démo", '+243000000404', 'Ngaba'),
    'support': ("Samuel Support Démo", '+243000000501', 'Gombe'),
    'finance': ("Fanny Finance Démo", '+243000000502', 'Gombe'),
    'verif': ("Vincent Vérificateur Démo", '+243000000503', 'Gombe'),
    'admin': ("Adèle Administratrice Démo", '+243000000504', 'Gombe'),
}

ROLE_LABELS = {
    'alice': "Particulier (acheteuse, vend aussi un article)",
    'benoit': "Particulier (acheteur, vend aussi un article)",
    'chantal': "Particulier (acheteuse)",
    'david': "Particulier (acheteur)",
    'esther': "Particulier (acheteuse)",
    'prestataire': "Prestataire individuel",
    'gerant.tech': "Administrateur principal, Démo Fleuve Informatique",
    'gerant.mode': "Administrateur principal, Boutique Exemple Mabele",
    'gerant.ong': "Administrateur principal, ONG Exemple Avenir",
    'gerant.auto': "Administrateur principal, Garage Fictif Tembo",
    'gerant.events': "Administrateur principal, Démo Scène Events",
    'admin.tech': "Administrateur, Démo Fleuve Informatique",
    'editeur.tech': "Éditeur, Démo Fleuve Informatique",
    'analyste.tech': "Analyste, Boutique Exemple Mabele",
    'membre.ong': "Membre, ONG Exemple Avenir",
    'support': "Personnel : groupe Support (demandes d'aide)",
    'finance': "Personnel : groupe Finance (paiements, remboursements)",
    'verif': "Personnel : groupe Vérification (pièces KYB)",
    'admin': "Personnel : groupe Administrateur (interrupteurs, réglages)",
}

ORGANIZATIONS = (
    {
        'key': 'tech', 'owner': 'gerant.tech', 'name': "Démo Fleuve Informatique", 'type': 'ENTREPRISE',
        'commune': 'Gombe', 'categories': ('electronique', 'services'), 'color': (23, 92, 211),
        'description': "Entreprise fictive de démonstration : vente et réparation de matériel informatique.",
        'team': (('admin.tech', 'ADMIN'), ('editeur.tech', 'EDITOR')),
        'posts': (
            "Nouvel arrivage d'ordinateurs portables reconditionnés, testés dans notre atelier.",
            "Notre atelier de réparation est ouvert du lundi au samedi, de 8 h à 17 h.",
            "Conseil du mois : sauvegardez vos fichiers avant toute mise à jour importante.",
        ),
    },
    {
        'key': 'mode', 'owner': 'gerant.mode', 'name': "Boutique Exemple Mabele", 'type': 'BOUTIQUE',
        'commune': 'Kasa-Vubu', 'categories': ('mode',), 'color': (193, 74, 44),
        'description': "Boutique fictive de démonstration : pagnes, couture sur mesure et accessoires.",
        'team': (('analyste.tech', 'ANALYST'),),
        'posts': (
            "La nouvelle collection de pagnes est en boutique.",
            "Couture sur mesure : comptez une semaine pour un ensemble complet.",
        ),
    },
    {
        'key': 'ong', 'owner': 'gerant.ong', 'name': "ONG Exemple Avenir", 'type': 'ONG',
        'commune': 'Makala', 'categories': ('education',), 'color': (21, 128, 94),
        'description': "ONG fictive de démonstration : alphabétisation et initiation au numérique.",
        'team': (('membre.ong', 'MEMBER'),),
        'posts': (
            "Les inscriptions aux ateliers d'initiation au numérique sont ouvertes.",
            "Merci aux bénévoles de la dernière journée de lecture à Makala.",
        ),
    },
    {
        'key': 'auto', 'owner': 'gerant.auto', 'name': "Garage Fictif Tembo", 'type': 'ENTREPRISE',
        'commune': 'Limete', 'categories': ('vehicules', 'services'), 'color': (71, 85, 105),
        'description': "Garage fictif de démonstration : entretien, diagnostic et pièces détachées.",
        'team': (),
        'posts': ("Diagnostic électronique disponible sur rendez-vous.",),
    },
    {
        'key': 'events', 'owner': 'gerant.events', 'name': "Démo Scène Events", 'type': 'ORGANISATEUR_EVENEMENTS',
        'commune': 'Kintambo', 'categories': ('services',), 'color': (126, 34, 171),
        'description': "Organisateur fictif de démonstration : sonorisation et animation de cérémonies.",
        'team': (),
        'posts': ("Le calendrier des mariages se remplit : réservez votre date tôt.",),
    },
)

PROVIDER = {
    'account': 'prestataire', 'name': "Patrick Services Démo", 'categories': ('services',),
    'bio': "Prestataire fictif de démonstration : électricité domestique et petits travaux.",
}

# (vendeur, titre, catégorie, commune, type, prix, devise, état). Prix None = « sur devis ».
# vendeur : clé d'organisation, 'provider', ou clé de compte (vente à titre personnel).
OFFERS = (
    ('tech', "Ordinateur portable reconditionné 14 pouces", 'electronique', 'Gombe', 'PRODUIT', '280', 'USD', 'RECONDITIONNE'),
    ('tech', "Imprimante laser monochrome pour bureau", 'electronique', 'Gombe', 'PRODUIT', '150', 'USD', 'NEUF'),
    ('tech', "Routeur Wi-Fi pour maison ou petit bureau", 'electronique', 'Gombe', 'PRODUIT', '125000', 'CDF', 'NEUF'),
    ('tech', "Réparation d'ordinateurs et de portables", 'services', 'Gombe', 'SERVICE', '45000', 'CDF', None),
    ('tech', "Installation d'un réseau informatique d'entreprise", 'services', 'Limete', 'SERVICE', None, 'USD', None),
    ('tech', "Écran 24 pouces pour poste de travail", 'electronique', 'Gombe', 'PRODUIT', '95', 'USD', 'OCCASION'),
    ('mode', "Ensemble en pagne cousu sur mesure", 'mode', 'Kasa-Vubu', 'SERVICE', '85000', 'CDF', None),
    ('mode', "Chemise homme en tissu wax", 'mode', 'Kasa-Vubu', 'PRODUIT', '35000', 'CDF', 'NEUF'),
    ('mode', "Sac à main artisanal en tissu", 'mode', 'Kalamu', 'PRODUIT', '18', 'USD', 'NEUF'),
    ('mode', "Pagne imprimé, lot de six yards", 'mode', 'Kasa-Vubu', 'PRODUIT', '60000', 'CDF', 'NEUF'),
    ('mode', "Tenues de cérémonie pour cortège complet", 'mode', 'Kasa-Vubu', 'SERVICE', None, 'CDF', None),
    ('ong', "Atelier d'initiation au numérique pour débutants", 'education', 'Makala', 'SERVICE', '10000', 'CDF', None),
    ('ong', "Cours du soir d'alphabétisation pour adultes", 'education', 'Makala', 'SERVICE', '0', 'CDF', None),
    ('ong', "Formation bureautique pour associations", 'education', 'Selembao', 'SERVICE', None, 'USD', None),
    ('auto', "Entretien complet de votre voiture", 'services', 'Limete', 'SERVICE', '60', 'USD', None),
    ('auto', "Diagnostic électronique de véhicule", 'vehicules', 'Limete', 'SERVICE', '70000', 'CDF', None),
    ('auto', "Batterie de voiture 70 ampères", 'vehicules', 'Limete', 'PRODUIT', '90', 'USD', 'NEUF'),
    ('auto', "Réparation de carrosserie après accrochage", 'vehicules', 'Masina', 'SERVICE', None, 'USD', None),
    ('events', "Location de sonorisation pour fête", 'services', 'Kintambo', 'SERVICE', '120', 'USD', None),
    ('events', "Animation de mariage avec maître de cérémonie", 'services', 'Ngaliema', 'SERVICE', None, 'USD', None),
    ('events', "Chaises et tentes à louer pour cérémonie", 'services', 'Kintambo', 'SERVICE', '150000', 'CDF', None),
    ('provider', "Installation électrique pour la maison", 'services', 'Bandalungwa', 'SERVICE', None, 'USD', None),
    ('provider', "Dépannage électrique à domicile", 'services', 'Bandalungwa', 'SERVICE', '25000', 'CDF', None),
    ('alice', "Vélo de ville en bon état", 'sport', 'Gombe', 'PRODUIT', '70', 'USD', 'OCCASION'),
    ('benoit', "Table à manger en bois avec six chaises", 'immobilier', 'Limete', 'PRODUIT', '320000', 'CDF', 'OCCASION'),
    ('benoit', "Haltères réglables pour la maison", 'sport', 'Lemba', 'PRODUIT', '40', 'USD', 'OCCASION'),
)

# Titres mis en avant : davantage de vues, favoris, et cible de la promotion d'offre.
FLAGSHIP_OFFER = "Ordinateur portable reconditionné 14 pouces"
PROMOTED_ORGANIZATION = 'mode'

# (auteur, titre de l'offre, note offre, note vendeur, commentaire, réponse du vendeur ou None)
REVIEWS = (
    ('alice', FLAGSHIP_OFFER, 5, 5, "Portable propre et rapide, explications claires à la remise.",
     "Merci pour votre retour, à bientôt à la boutique."),
    ('benoit', FLAGSHIP_OFFER, 4, 5, "Bon appareil, la batterie tient environ quatre heures.", None),
    ('chantal', FLAGSHIP_OFFER, 4, 4, "Conforme à la description, je recommande.", None),
    ('david', FLAGSHIP_OFFER, 5, 4, "Livré avec le chargeur, tout fonctionne bien.", None),
    ('alice', "Chemise homme en tissu wax", 4, 4, "Belle coupe et tissu agréable à porter.", None),
    ('chantal', "Ensemble en pagne cousu sur mesure", 5, 5, "Couture soignée et délai respecté.",
     "Merci, ce fut un plaisir de coudre votre ensemble."),
    ('esther', "Sac à main artisanal en tissu", 3, 4, "Joli sac, la fermeture pourrait être plus solide.", None),
    ('david', "Entretien complet de votre voiture", 4, 4, "Travail sérieux, explications avant les réparations.", None),
    ('esther', "Dépannage électrique à domicile", 5, 5, "Intervention rapide et panne réglée le jour même.", None),
)

# Contacts sans avis : alimentent la messagerie et les demandes reçues.
EXTRA_CONTACTS = (
    ('esther', FLAGSHIP_OFFER),
    ('benoit', "Location de sonorisation pour fête"),
    ('chantal', "Vélo de ville en bon état"),
)

CONTACT_MESSAGE = "Bonjour, cette annonce est-elle toujours disponible ?"
CONTACT_REPLY = "Bonjour, oui. Vous pouvez passer cette semaine."

# (compte, cible) : cible = clé d'organisation ou 'provider'.
FOLLOWS = (
    ('alice', 'tech'), ('alice', 'mode'), ('alice', 'ong'), ('benoit', 'tech'), ('benoit', 'auto'),
    ('chantal', 'tech'), ('chantal', 'mode'), ('chantal', 'provider'), ('david', 'tech'), ('david', 'events'),
    ('esther', 'mode'), ('esther', 'ong'),
)

# Événements fictifs (DEMO-D). `in_days` : jours à partir du lancement de la commande ; `hours` : durée.
# `types` : (nom, prix, devise, quota). Aucun type = entrée libre. Prix illustratifs.
EVENTS = (
    {'key': 'concert', 'category': 'culture-divertissement',
     'organizer': 'events', 'title': "Concert de démonstration au bord du fleuve",
     'commune': 'Gombe', 'venue': "Espace Culturel Exemple", 'in_days': 12, 'hours': 4, 'color': (126, 34, 171),
     'types': (("Standard", '10', 'USD', 200), ("VIP", '25', 'USD', 30))},
    {'key': 'numerique', 'category': 'formation-atelier',
     'organizer': 'tech', 'title': "Matinée découverte du numérique (démo)",
     'commune': 'Gombe', 'venue': "Salle Fictive Fleuve", 'in_days': 5, 'hours': 3, 'color': (23, 92, 211),
     'types': (("Inscription gratuite", '0', 'CDF', 60),)},
    {'key': 'defile', 'category': 'culture-divertissement',
     'organizer': 'mode', 'title': "Défilé de pagnes Exemple Mabele",
     'commune': 'Kasa-Vubu', 'venue': "Cour Exemple Mabele", 'in_days': 20, 'hours': 3, 'color': (193, 74, 44),
     'types': (("Entrée", '15000', 'CDF', 120),)},
    {'key': 'lecture', 'category': 'cause-association',
     'organizer': 'ong', 'title': "Journée de lecture ouverte à tous (démo)",
     'commune': 'Makala', 'venue': "Centre Exemple Avenir", 'in_days': 8, 'hours': 6, 'color': (21, 128, 94),
     'types': ()},
    {'key': 'atelier', 'category': 'formation-atelier',
     'organizer': 'provider', 'title': "Atelier : sécurité électrique à la maison (démo)",
     'commune': 'Bandalungwa', 'venue': "Atelier Fictif Patrick", 'in_days': 33, 'hours': 2, 'color': (180, 130, 20),
     'types': (("Participant", '5', 'USD', 15),)},
    {'key': 'salon', 'category': 'business-networking',
     'organizer': 'events', 'title': "Salon du mariage : édition de démonstration",
     'commune': 'Kintambo', 'venue': "Pavillon Exemple", 'in_days': 45, 'hours': 8, 'color': (90, 40, 130),
     'types': (("Visiteur", '3', 'USD', 500),)},
)

# (compte, événement, type de billet, quantité) : obtenus par le vrai parcours (webhook signé pour les payants).
TICKET_ORDERS = (
    ('alice', 'concert', "Standard", 2),
    ('benoit', 'concert', "VIP", 1),
    ('chantal', 'defile', "Entrée", 1),
    ('alice', 'numerique', "Inscription gratuite", 1),
    ('david', 'numerique', "Inscription gratuite", 2),
)
