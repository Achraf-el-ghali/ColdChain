"""
Initialise la chaine du froid.

    python manage.py init_coldchain
        -> cree la configuration (plage 2-8 °C, seuils op1/op2/op3)

    python manage.py init_coldchain --demo --mot-de-passe "UnMotDePasseSolide"
        -> cree aussi 3 comptes operateurs de demonstration : op1, op2, op3
           (niveaux 1, 2, 3). L'admin complete ensuite nom, prenom, e-mail et
           chat_id Telegram dans /admin -> Utilisateurs.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from DHT.models import Configuration, Operateur

DEMO = [
    ("op1", "Opérateur", "Alerte", 1),
    ("op2", "Opérateur", "Sévère", 2),
    ("op3", "Opérateur", "Critique", 3),
]


class Command(BaseCommand):
    help = "Cree la configuration et, avec --demo, les comptes op1 / op2 / op3."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true",
                            help="cree les 3 comptes operateurs op1, op2, op3")
        parser.add_argument("--mot-de-passe", dest="mot_de_passe",
                            help="mot de passe des comptes de demonstration")

    def handle(self, *args, **opts):
        conf = Configuration.get()
        self.stdout.write(self.style.SUCCESS(
            f"Configuration : {conf} ; escalade op1/op2/op3 au compteur "
            f"{conf.seuil_op1}/{conf.seuil_op2}/{conf.seuil_op3} "
            f"(modifiable dans /admin -> Configuration)"))

        if not opts["demo"]:
            return
        mdp = opts.get("mot_de_passe")
        if not mdp:
            raise CommandError("Ajoutez --mot-de-passe \"...\" pour les comptes de demonstration.")
        try:
            validate_password(mdp)
        except ValidationError as e:
            raise CommandError("Mot de passe trop faible : " + " ".join(e.messages))

        User = get_user_model()
        for username, prenom, nom, niveau in DEMO:
            user, cree = User.objects.get_or_create(
                username=username, defaults={"first_name": prenom, "last_name": nom})
            if cree:
                user.set_password(mdp)
                user.save()
            Operateur.objects.update_or_create(user=user, defaults={"niveau": niveau,
                                                                    "actif": True})
            etat = "cree" if cree else "deja present (mot de passe inchange)"
            self.stdout.write(f"  - {username} : operateur niveau {niveau}, {etat}")
        self.stdout.write(self.style.SUCCESS(
            "Comptes operateurs prets. Completez e-mail et chat_id Telegram dans /admin."))
