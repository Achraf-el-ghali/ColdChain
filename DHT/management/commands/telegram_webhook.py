"""
Branche le bouton "J'ai vu" des alertes Telegram sur le site en ligne.

    python manage.py telegram_webhook --url https://achraf.pythonanywhere.com/telegram/webhook/
    python manage.py telegram_webhook --info
    python manage.py telegram_webhook --supprimer

Il faut TELEGRAM_TOKEN et TELEGRAM_WEBHOOK_SECRET dans .env, et une adresse
HTTPS publique (le site PythonAnywhere). Attention : tant que le webhook est
actif, getUpdates ne fonctionne plus ; l'operateur envoie /start au bot et le
bot lui repond son chat_id.
"""
import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Configure le webhook Telegram (bouton J'ai vu)."

    def add_arguments(self, parser):
        parser.add_argument("--url", help="adresse HTTPS de /telegram/webhook/")
        parser.add_argument("--info", action="store_true")
        parser.add_argument("--supprimer", action="store_true")

    def appel(self, methode, **params):
        if not settings.TELEGRAM_TOKEN:
            raise CommandError("TELEGRAM_TOKEN est vide dans .env")
        rep = requests.post(f"https://api.telegram.org/bot{settings.TELEGRAM_TOKEN}/{methode}",
                            json=params, timeout=15)
        data = rep.json()
        if not data.get("ok"):
            raise CommandError(f"Telegram a refuse : {data.get('description')}")
        return data.get("result")

    def handle(self, *args, **opts):
        if opts["supprimer"]:
            self.appel("deleteWebhook")
            self.stdout.write(self.style.SUCCESS("Webhook supprime (getUpdates refonctionne)."))
        elif opts["url"]:
            if not opts["url"].startswith("https://"):
                raise CommandError("Telegram exige une adresse https://")
            if not settings.TELEGRAM_WEBHOOK_SECRET:
                raise CommandError("TELEGRAM_WEBHOOK_SECRET est vide dans .env")
            self.appel("setWebhook", url=opts["url"],
                       secret_token=settings.TELEGRAM_WEBHOOK_SECRET,
                       allowed_updates=["message", "callback_query"])
            self.stdout.write(self.style.SUCCESS(f"Webhook actif : {opts['url']}"))
        info = self.appel("getWebhookInfo")
        self.stdout.write(f"URL : {info.get('url') or '(aucune)'} | en attente : "
                          f"{info.get('pending_update_count')} | derniere erreur : "
                          f"{info.get('last_error_message') or '-'}")
