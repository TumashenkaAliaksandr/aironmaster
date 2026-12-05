from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from telegram_bot.models import Tender


class Command(BaseCommand):
    help = "Помечает существующие закупки как обработанные без отправки уведомлений"

    def handle(self, *args, **options):
        # Защита от повторной инициализации
        if Tender.objects.filter(notification_sent_at__isnull=False).exists():
            raise CommandError(
                "Инициализация уже выполнялась. "
                "Повторный запуск запрещён."
            )

        with transaction.atomic():
            queryset = Tender.objects.filter(
                notification_sent_at__isnull=True
            )

            count = queryset.update(
                notification_sent_at=timezone.now()
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Инициализация завершена. "
                f"Существующих закупок помечено: {count}. "
                f"Уведомления не отправлялись."
            )
        )