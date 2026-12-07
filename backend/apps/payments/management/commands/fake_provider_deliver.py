from django.core.management.base import BaseCommand, CommandError

from apps.payments import conf
from apps.payments.models import FakeProviderEntry
from apps.payments.providers.fake import deliver_entry


class Command(BaseCommand):
    help = (
        "DÉMONSTRATION : le faux fournisseur envoie ses webhooks signés (par la vue du webhook, comme un vrai "
        "fournisseur). Refuse de s'exécuter si le faux fournisseur n'est pas autorisé."
    )

    def add_arguments(self, parser):
        parser.add_argument('--payment', help="Référence du paiement (PAY-XXXXXXXX).")
        parser.add_argument('--all', action='store_true', help="Tous les envois en attente.")

    def handle(self, *args, **options):
        if not conf.fake_provider_allowed():
            raise CommandError("Faux fournisseur non autorisé (PAYMENTS_ALLOW_FAKE_PROVIDER et DJANGO_ENV != production).")
        if not (options['payment'] or options['all']):
            raise CommandError("Préciser --payment <référence> ou --all.")
        entries = FakeProviderEntry.objects.all()
        if options['payment']:
            entries = entries.filter(merchant_reference=options['payment'])
        sent = 0
        for entry in entries:
            for response in deliver_entry(entry):
                sent += 1
                self.stdout.write(f"{entry.merchant_reference} -> HTTP {response.status_code} {response.content.decode()[:80]}")
        self.stdout.write(f"{sent} webhook(s) envoyé(s).")
