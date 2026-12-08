"""Résumé quotidien par e-mail des notifications non lues (CDC 3.15). Idempotent : un seul envoi par jour et par utilisateur."""
from django.core.management.base import BaseCommand

from apps.notifications import digest


class Command(BaseCommand):
    help = "Envoie à chaque utilisateur ayant des notifications non lues sur 24 h (canal e-mail activé) un résumé."

    def handle(self, *args, **options):
        counts = digest.send_daily_digest()
        self.stdout.write(f"Envoyés : {counts['sent']} ; ignorés : {counts['skipped']} ; échecs : {counts['failed']}")
