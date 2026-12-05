from django.core.management import call_command
from django.core.management.base import BaseCommand
from telegram_bot.models import TenderScanControl


class Command(BaseCommand):
    help = (
        "Запускает автоматическое сканирование тендеров, "
        "если оно включено."
    )

    def handle(self, *args, **options):
        control, _ = TenderScanControl.objects.get_or_create(
            pk=1,
            defaults={"enabled": True},
        )

        if not control.enabled:
            self.stdout.write(
                self.style.WARNING(
                    "Автоматический поиск выключен. "
                    "Сканирование пропущено."
                )
            )
            return

        self.stdout.write(
            self.style.SUCCESS(
                "Автоматический поиск включён. "
                "Запускаю сканирование..."
            )
        )

        call_command("scan_tenders")
