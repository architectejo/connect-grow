"""Chiffre les soumissions d'appels d'offres encore en clair (ECA-02, ADR 0013). Idempotente.

Ordre : `migrate tenders 0003`, cette commande, puis `migrate` (0004 supprime les colonnes en clair)."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.tenders import crypto, key_migration


class Command(BaseCommand):
    help = "Chiffre les soumissions existantes (AES-256-GCM, ADR 0013). Idempotente."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Compte sans rien écrire.")
        parser.add_argument('--batch', type=int, default=100, help="Taille des lots (défaut 100).")
        parser.add_argument('--reverse', action='store_true', help="Retour en clair (dev et test uniquement).")
        parser.add_argument('--yes', action='store_true', help="Confirme --reverse (écrit des données en clair).")

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        try:
            crypto.keyring()
            if options['reverse']:
                if settings.DJANGO_ENV not in ('dev', 'test'):
                    raise CommandError("--reverse est réservé à DJANGO_ENV=dev ou test.")
                if not options['yes'] and not dry_run:
                    raise CommandError("--reverse écrit des montants et des PDF en clair : confirmez avec --yes.")
                result = key_migration.decrypt_existing(dry_run=dry_run)
                self.stdout.write(f"Déchiffrées : {result['decrypted']} ; en erreur : {len(result['errors'])}")
            else:
                result = key_migration.encrypt_existing(dry_run=dry_run, batch=options['batch'])
                label = "À chiffrer" if dry_run else "Chiffrées"
                count = result['remaining'] if dry_run else result['encrypted']
                self.stdout.write(f"{label} : {count} ; restantes : {result['remaining']} ; en erreur : {len(result['errors'])}")
        except (crypto.EncryptionConfigError, key_migration.MigrationToolError) as exc:
            raise CommandError(str(exc))
        if result['errors']:
            raise CommandError("Lignes laissées intactes : " + ', '.join(result['errors']))
