from html import escape

from aiogram import Bot
from asgiref.sync import sync_to_async
from django.conf import settings
from django.utils import timezone

from telegram_bot.models import Tender


def format_tender_notification(tender):
    lines = [
        "<b>🆕 Новая закупка</b>",
        "",
        f"<b>{escape(tender.title or 'Без названия')}</b>",
    ]

    if tender.buyer:
        lines.append(f"<b>Заказчик:</b> {escape(tender.buyer)}")

    if tender.region:
        lines.append(f"<b>Регион:</b> {escape(tender.region.name)}")

    if tender.price is not None:
        price = escape(format(tender.price, "f"))
        currency = escape(tender.currency or "")
        lines.append(f"<b>Цена:</b> {price} {currency}".strip())

    if tender.deadline:
        deadline = timezone.localtime(tender.deadline).strftime(
            "%d.%m.%Y %H:%M"
        )
        lines.append(f"<b>Окончание приёма:</b> {escape(deadline)}")

    if tender.source:
        lines.append(f"<b>Источник:</b> {escape(tender.source.name)}")

    if tender.description:
        description = str(tender.description).strip()

        if len(description) > 1000:
            description = description[:1000].rstrip() + "…"

        lines.extend([
            "",
            "<b>Дополнительно:</b>",
            escape(description),
        ])

    if tender.url:
        lines.extend([
            "",
            f'<a href="{escape(tender.url, quote=True)}">Открыть закупку</a>',
        ])

    return "\n".join(lines)


@sync_to_async(thread_sensitive=True)
def get_pending_tenders():
    return list(
        Tender.objects.filter(
            status="new",
            notification_sent_at__isnull=True,
        )
        .select_related("source", "region")
        .order_by("discovered_at", "id")
    )


@sync_to_async(thread_sensitive=True)
def mark_tender_notification_sent(tender_id):
    return Tender.objects.filter(
        pk=tender_id,
        notification_sent_at__isnull=True,
    ).update(
        notification_sent_at=timezone.now()
    )


async def send_pending_tender_notifications():
    tenders = await get_pending_tenders()

    if not tenders:
        return {
            "pending": 0,
            "sent": 0,
            "failed": 0,
            "errors": [],
        }

    if not settings.TELEGRAM_BOT_TOKEN:
        raise RuntimeError("Не задан TELEGRAM_BOT_TOKEN")

    if not settings.TELEGRAM_ADMIN_ID:
        raise RuntimeError("Не задан TELEGRAM_ADMIN_ID")

    bot = Bot(token=settings.TELEGRAM_BOT_TOKEN)

    sent = 0
    failed = 0
    errors = []

    try:
        for tender in tenders:
            try:
                await bot.send_message(
                    chat_id=settings.TELEGRAM_ADMIN_ID,
                    text=format_tender_notification(tender),
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )

                await mark_tender_notification_sent(tender.pk)
                sent += 1

            except Exception as exc:
                failed += 1
                errors.append(
                    f"Закупка ID {tender.pk}: {exc}"
                )

    finally:
        await bot.session.close()

    return {
        "pending": len(tenders),
        "sent": sent,
        "failed": failed,
        "errors": errors,
    }
