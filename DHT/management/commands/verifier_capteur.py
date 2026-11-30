"""
Verifie que le capteur envoie toujours des mesures (alerte "capteur hors ligne").

    python manage.py verifier_capteur              -> une verification
    python manage.py verifier_capteur --boucle 30  -> toutes les 30 s (Ctrl+C pour arreter)

Le tableau de bord fait deja cette verification a chaque rafraichissement ;
cette commande sert quand personne n'a la page ouverte (tache planifiee).
"""
import time

from django.core.management.base import BaseCommand

from DHT import services


class Command(BaseCommand):
    help = "Alerte si aucune mesure n'est arrivee depuis le delai de la configuration."

    def add_arguments(self, parser):
        parser.add_argument("--boucle", type=int, default=0,
                            help="repeter toutes les N secondes")

    def verifier(self):
        age = services.age_derniere_mesure()
        alerte = services.verifier_hors_ligne()
        if age is None:
            self.stdout.write("Aucune mesure en base.")
        elif alerte:
            self.stdout.write(self.style.WARNING(
                f"Capteur hors ligne depuis {age} s : alerte envoyee."))
        else:
            self.stdout.write(f"Derniere mesure il y a {age} s : OK (ou deja signale).")

    def handle(self, *args, **opts):
        if not opts["boucle"]:
            self.verifier()
            return
        try:
            while True:
                self.verifier()
                time.sleep(opts["boucle"])
        except KeyboardInterrupt:
            self.stdout.write("Arret.")
