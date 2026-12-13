from asgiref.sync import async_to_sync
from django.core.management.base import BaseCommand

from telegram_bot.services.ai_tender import scan_active_tenders
from telegram_bot.services.gosplan import scan_russian_tenders as scan_gosplan
from telegram_bot.services.tenderguru import scan_russian_tenders as scan_tenderguru
from telegram_bot.services.tender_notifications import (
    send_pending_tender_notifications,
)


class Command(BaseCommand):
    help = "Сканирует белорусские и российские закупки и отправляет уведомления"

    def handle(self, *args, **options):
        total = {
            "found": 0,
            "created": 0,
            "updated": 0,
            "skipped": 0,
        }
        errors = []

        self.stdout.write("Начинаю поиск закупок...")

        # 1. БЕЛАРУСЬ.
        # Основной сборщик AI-TENDER оставляем без изменений.
        self.stdout.write("\n[AI-TENDER] Сканирование...")

        try:
            result = scan_active_tenders()
            statistics = result.get("statistics", {})

            for key in total:
                value = statistics.get(key, 0)

                if isinstance(value, (int, float)):
                    total[key] += value

            source_errors = result.get("errors", [])

            if isinstance(source_errors, (list, tuple)):
                errors.extend(
                    f"AI-TENDER: {error}"
                    for error in source_errors
                )
            elif source_errors:
                errors.append(f"AI-TENDER: {source_errors}")

        except Exception as exc:
            errors.append(f"AI-TENDER: {exc}")
            self.stdout.write(self.style.ERROR(str(exc)))

        # 2. РОССИЯ — GosPlan.
        self.stdout.write("\n[GosPlan] Сканирование...")

        try:
            result = scan_gosplan()

            for key in total:
                value = result.get(key, 0)

                if isinstance(value, (int, float)):
                    total[key] += value

            source_errors = result.get("errors", [])

            if isinstance(source_errors, (list, tuple)):
                errors.extend(
                    f"GosPlan: {error}"
                    for error in source_errors
                )
            elif source_errors:
                errors.append(f"GosPlan: {source_errors}")

            self.stdout.write(
                self.style.SUCCESS(
                    f"GosPlan: найдено {result.get('found', 0)}, "
                    f"создано {result.get('created', 0)}, "
                    f"обновлено {result.get('updated', 0)}"
                )
            )

        except Exception as exc:
            errors.append(f"GosPlan: {exc}")
            self.stdout.write(self.style.ERROR(f"GosPlan: {exc}"))

        # 3. РОССИЯ — TenderGuru.
        self.stdout.write("\n[TenderGuru] Сканирование...")

        try:
            result = scan_tenderguru()

            for key in total:
                value = result.get(key, 0)

                if isinstance(value, (int, float)):
                    total[key] += value

            # У TenderGuru errors — числовой счётчик.
            error_count = result.get("errors", 0)

            if isinstance(error_count, int) and error_count:
                errors.append(
                    f"TenderGuru: внутренних ошибок — {error_count}"
                )

            # Подробности ошибок TenderGuru.
            error_details = result.get("error_details", [])

            if isinstance(error_details, (list, tuple)):
                errors.extend(
                    f"TenderGuru: {error}"
                    for error in error_details
                )

            self.stdout.write(
                self.style.SUCCESS(
                    f"TenderGuru: найдено {result.get('found', 0)}, "
                    f"создано {result.get('created', 0)}, "
                    f"обновлено {result.get('updated', 0)}"
                )
            )

        except Exception as exc:
            errors.append(f"TenderGuru: {exc}")
            self.stdout.write(self.style.ERROR(f"TenderGuru: {exc}"))

        # 4. ОБЩАЯ СТАТИСТИКА.
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Сканирование завершено"))
        self.stdout.write(f"Найдено: {total['found']}")
        self.stdout.write(f"Создано новых: {total['created']}")
        self.stdout.write(f"Обновлено: {total['updated']}")
        self.stdout.write(f"Пропущено: {total['skipped']}")

        if errors:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("Ошибки сканирования:"))

            for error in errors:
                self.stdout.write(str(error))

        # 5. УВЕДОМЛЕНИЯ.
        # Оставляем существующий механизм отправки.
        self.stdout.write("")
        self.stdout.write("Отправляю уведомления в Telegram...")

        try:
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

        except Exception as exc:
            self.stdout.write(
                self.style.ERROR(
                    f"Ошибка отправки уведомлений: {exc}"
                )
            )

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS("Обработка закупок завершена.")
        )
