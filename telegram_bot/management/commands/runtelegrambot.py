import asyncio
from django.core.management.base import BaseCommand
from telegram_bot.bot import start_bot


class Command(BaseCommand):
    help = "Запуск Telegram-бота Aironmaster"

    def handle(self, *args, **options):
        self.stdout.write(
            self.style.SUCCESS("Запуск Telegram-бота Aironmaster...")
        )

        try:
            asyncio.run(start_bot())
        except KeyboardInterrupt:
            self.stdout.write(
                self.style.WARNING("Telegram-бот остановлен.")
            )
