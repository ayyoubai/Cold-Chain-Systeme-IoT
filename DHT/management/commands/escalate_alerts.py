"""
Commande d'escalade automatique des alertes.

Usages :
    python manage.py escalate_alerts
        Envoie une seule fois les messages arrivés à échéance.

    python manage.py escalate_alerts --force
        Force immédiatement l'étape suivante (utile pour tester).

    python manage.py escalate_alerts --watch
        Boucle en continu (une vérification toutes les 5 secondes).
"""

import time

from django.core.management.base import BaseCommand

from DHT import alerts


class Command(BaseCommand):
    help = "Fait progresser la chaîne d'alerte des incidents (Opérateur 1 -> 2 -> 3)."

    def add_arguments(self, parser):
        parser.add_argument(
            '--watch',
            action='store_true',
            help='Surveille en continu au lieu de faire une seule passe.'
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force l’envoi immédiat de l’étape suivante.'
        )
        parser.add_argument(
            '--interval',
            type=int,
            default=5,
            help='Intervalle de vérification en mode --watch (secondes).'
        )

    def handle(self, *args, **options):
        alerts.ensure_operator_profiles()

        delay = alerts.reminder_delay()
        self.stdout.write(
            self.style.SUCCESS(
                f"Opérateurs configurés : "
                f"{', '.join(alerts.operator_label(op) for op in alerts.operators_by_rank().values())}"
            )
        )
        self.stdout.write(f"Délai de relance : {delay} secondes")

        if not options['watch']:
            count = alerts.check_pending_escalations(force=options['force'])
            self.stdout.write(
                self.style.SUCCESS(f"{count} escalade(s) traitée(s).")
            )
            return

        interval = max(1, options['interval'])
        self.stdout.write(
            self.style.WARNING(
                f"Surveillance active (vérification toutes les {interval}s). "
                "Ctrl+C pour arrêter."
            )
        )

        try:
            while True:
                count = alerts.check_pending_escalations(force=options['force'])
                if count:
                    self.stdout.write(
                        self.style.SUCCESS(f"{count} escalade(s) traitée(s).")
                    )
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write(self.style.WARNING('\nArrêt de la surveillance.'))
