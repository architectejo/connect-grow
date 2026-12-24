"""Rotation des clés maîtres des soumissions (ECA-02, ADR 0013) : réenveloppe les clés de données sous la clé active.

Une ancienne clé ne se retire de l'environnement que si `--report` n'en montre plus aucune utilisation.

Deux rotations : SIMPLE (défaut) réenveloppe seulement les clés de données, sans toucher aux fichiers ni aux blobs
(rapide, suffit à retirer une ancienne clé maître). COMPLÈTE (`--full`) génère une nouvelle clé de données par
soumission et réécrit le blob ET le fichier chiffré : à utiliser si une ancienne clé maître est compromise (une copie
des données chiffrées avec l'ancienne enveloppe resterait sinon déchiffrable)."""
from django.core.management.base import BaseCommand, CommandError

from apps.tenders import crypto, key_migration


class Command(BaseCommand):
    help = "Réenveloppe les clés de données des soumissions sous la clé maître active. Idempotente."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Compte sans rien écrire.")
        parser.add_argument('--report', action='store_true', help="Décompte des soumissions par version de clé.")
        parser.add_argument('--full', action='store_true', help="Rotation complète : nouvelles clés de données, fichiers réécrits.")
        parser.add_argument('--batch', type=int, default=200, help="Taille des lots (défaut 200).")

    def handle(self, *args, **options):
        try:
            active = crypto.active_key_version()
        except crypto.EncryptionConfigError as exc:
            raise CommandError(str(exc))
        if options['report']:
            self.stdout.write(f"Version active : {active}")
            for version, count in sorted(key_migration.rotation_report().items()):
                self.stdout.write(f"{version} : {count}")
            return
        rotate = key_migration.rotate_full if options['full'] else key_migration.rotate_keys
        result = rotate(dry_run=options['dry_run'], batch=options['batch'])
        self.stdout.write(
            f"Version active : {result['active']} ; réenveloppées : {result['rotated']} ; "
            f"restantes : {result['pending']} ; en erreur : {len(result['errors'])}"
        )
        if result['errors']:
            raise CommandError("Clé de données non réenveloppable pour : " + ', '.join(result['errors']))
