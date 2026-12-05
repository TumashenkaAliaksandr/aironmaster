from asgiref.sync import async_to_sync
from django.core.management.base import BaseCommand

from telegram_bot.services.ai_tender import scan_active_tenders
from telegram_bot.services.tender_notifications import (
    send_pending_tender_notifications,
)


class Command(BaseCommand):
    help = "Сканирует закупки и отправляет уведомления о новых совпадениях"

    def handle(self, *args, **options):
        self.stdout.write("Начинаю поиск закупок...")

        # 1. Сканируем источники и сохраняем найденные закупки.
        result = scan_active_tenders()

        statistics = result.get("statistics", {})
        errors = result.get("errors", [])

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Сканирование завершено"))
        self.stdout.write(f"Найдено: {statistics.get('found', 0)}")
        self.stdout.write(f"Создано новых: {statistics.get('created', 0)}")
        self.stdout.write(f"Обновлено: {statistics.get('updated', 0)}")
        self.stdout.write(f"Пропущено: {statistics.get('skipped', 0)}")

        if errors:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("Ошибки сканирования:"))

            for error in errors:
                self.stdout.write(str(error))

        # 2. Отправляем уведомления о новых закупках.
        self.stdout.write("")
        self.stdout.write("Отправляю уведомления в Telegram...")

        notification_result = async_to_sync(
            send_pending_tender_notifications
        )()

        self.stdout.write("")
        self.stdout.write("Результат отправки уведомлений:")
        self.stdout.write(
            f"Ожидало отправки: {notification_result['pending']}"
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Успешно отправлено: {notification_result['sent']}"
            )
        )
        self.stdout.write(
            self.style.WARNING(
                f"Ошибок отправки: {notification_result['failed']}"
            )
        )

        for error in notification_result["errors"]:
            self.stdout.write(self.style.ERROR(error))

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS("Обработка закупок завершена.")
        )
