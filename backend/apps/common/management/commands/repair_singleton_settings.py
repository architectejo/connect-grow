"""Répare les réglages à ligne unique créés hors de la clé `SINGLETON_ID` (lignes orphelines). Idempotent.

À lancer une fois après le déploiement qui force la clé des réglages (ECA-03 Q1), d'abord avec `--dry-run`.
"""
from django.core.management.base import BaseCommand

from apps.common.singletons import AMBIGUOUS, CONFLICT, REPAIRED, repair_singleton_rows


class Command(BaseCommand):
    help = ("Recopie à la clé unique la seule ligne orpheline d'un réglage quand la ligne unique manque, puis la "
            "supprime (journalisé) ; signale sans rien écraser les autres cas.")

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Affiche les réparations sans rien écrire.")

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        report = repair_singleton_rows(dry_run=dry_run)
        if not report:
            self.stdout.write("Aucune ligne de réglages orpheline.")
            return
        for item in report:
            ids = ', '.join(item.orphan_ids)
            if item.outcome == REPAIRED:
                verb = "serait réparé" if dry_run else "réparé"
                self.stdout.write(self.style.SUCCESS(
                    f"{item.label} : {verb} (ligne orpheline {ids} recopiée à la clé unique puis supprimée)."))
            elif item.outcome == CONFLICT:
                self.stdout.write(self.style.WARNING(
                    f"{item.label} : ligne unique présente et ligne(s) orpheline(s) {ids} ; rien n'est écrasé, "
                    "à trancher à la main dans le back-office."))
            elif item.outcome == AMBIGUOUS:
                self.stdout.write(self.style.WARNING(
                    f"{item.label} : plusieurs lignes orphelines ({ids}) et aucune ligne unique ; rien n'est "
                    "choisi, à trancher à la main."))
        repaired = sum(1 for item in report if item.outcome == REPAIRED)
        left = len(report) - repaired
        done = "à réparer (simulation, rien n'est écrit)" if dry_run else "réparé(s)"
        self.stdout.write(f"{repaired} réglage(s) {done}, {left} cas à trancher à la main.")
