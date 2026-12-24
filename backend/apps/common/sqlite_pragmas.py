"""Réglages de connexion SQLite appliqués à chaque nouvelle connexion (ADR 0001, ADR 0013).

`PRAGMA secure_delete = ON` : SQLite écrase de zéros le contenu supprimé ou remplacé au lieu de laisser les anciennes
valeurs dans les pages libres du fichier de base. Utile pour les données effacées ou réécrites (montants et notes en
clair avant chiffrement, anciennes clés de données enveloppées après une rotation complète). Ne couvre pas le journal de
transaction (fichier `-journal` supprimé sans réécriture) ni les sauvegardes : voir les limites de l'ADR 0013.

Sans effet sous un autre moteur (MySQL) : le récepteur ne fait rien si la connexion n'est pas SQLite.
"""
from django.db.backends.signals import connection_created
from django.dispatch import receiver


@receiver(connection_created, dispatch_uid='common.sqlite_secure_delete')
def enable_sqlite_secure_delete(sender, connection, **kwargs):
    if connection.vendor != 'sqlite':
        return
    with connection.cursor() as cursor:
        cursor.execute('PRAGMA secure_delete = ON')
