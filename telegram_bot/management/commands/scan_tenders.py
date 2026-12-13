from asgiref.sync import async_to_sync
from django.core.management.base import BaseCommand

from telegram_bot.services.ai_tender import scan_active_tenders
from telegram_bot.services.tender_notifications import (
    send_pending_tender_notifications,
)


class Command(BaseCommand):
    help = "????????? ??????????? ??????? ? ?????????? ???????????"

    def handle(self, *args, **options):
        total = {
            "found": 0,
            "created": 0,
            "updated": 0,
            "skipped": 0,
        }
        errors = []

        self.stdout.write("?????? ????? ??????????? ???????...")
        self.stdout.write("\n[AI-TENDER] ????????????...")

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

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("???????????? ?????????"))
        self.stdout.write(f"??????: {total['found']}")
        self.stdout.write(f"??????? ?????: {total['created']}")
        self.stdout.write(f"????????: {total['updated']}")
        self.stdout.write(f"????????: {total['skipped']}")

        if errors:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("????? ????????????:"))
            for error in errors:
                self.stdout.write(str(error))

        self.stdout.write("")
        self.stdout.write("???????? ??????????? ? Telegram...")

        try:
            notification_result = async_to_sync(
                send_pending_tender_notifications
            )()

            self.stdout.write("")
            self.stdout.write("???????? ???????? ???????????:")
            self.stdout.write(
                f"?????? ????????: {notification_result['pending']}"
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f"??????? ??????????: {notification_result['sent']}"
                )
            )
            self.stdout.write(
                self.style.WARNING(
                    f"????? ????????: {notification_result['failed']}"
                )
            )

            for error in notification_result.get("errors", []):
                self.stdout.write(self.style.ERROR(str(error)))

        except Exception as exc:
            self.stdout.write(
                self.style.ERROR(
                    f"????? ???????? ???????????: {exc}"
                )
            )

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS("???????? ??????? ?????????.")
        )
