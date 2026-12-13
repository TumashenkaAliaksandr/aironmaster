
from html import escape

from aiogram import Bot
from asgiref.sync import sync_to_async
from django.conf import settings
from django.utils import timezone

from telegram_bot.models import Tender


def format_tender_notification(tender):
    lines = [
        "<b>🆕 НОВАЯ ЗАКУПКА</b>",
        "",
        f"<b>{escape(tender.title or 'Без названия')}</b>",
    ]

    # Процедура
    procedure_parts = []

    if tender.procedure_type:
        procedure_parts.append(tender.procedure_type)

    if tender.procedure_number:
        procedure_parts.append(
            f"№ {tender.procedure_number}"
        )

    if procedure_parts:
        lines.extend([
            "",
            "<b>📋 Процедура</b>",
            escape(" — ".join(procedure_parts)),
        ])

    # Заказчик
    customer_lines = []

    if tender.buyer:
        customer_lines.append(
            f"<b>Заказчик:</b> {escape(tender.buyer)}"
        )

    if tender.customer_unp:
        customer_id_label = (
            "ИНН"
            if tender.region and tender.region.country == "RU"
            else "УНП"
        )
        customer_lines.append(
            f"<b>{customer_id_label}:</b> {escape(tender.customer_unp)}"
        )

    if tender.customer_address:
        customer_lines.append(
            f"<b>Адрес заказчика:</b> "
            f"{escape(tender.customer_address)}"
        )

    if customer_lines:
        lines.extend([
            "",
            "<b>🏢 Заказчик</b>",
            *customer_lines,
        ])

    # Поставка и регион
    delivery_lines = []

    if tender.region:
        delivery_lines.append(
            f"<b>Регион:</b> {escape(tender.region.name)}"
        )

    if tender.delivery_place:
        delivery_lines.append(
            f"<b>Место поставки:</b> "
            f"{escape(tender.delivery_place)}"
        )

    if delivery_lines:
        lines.extend([
            "",
            "<b>📍 Поставка</b>",
            *delivery_lines,
        ])

    # Финансовые условия
    if tender.price is not None:
        price = format(tender.price, ",.2f")
        price = price.replace(",", " ")

        currency = escape(tender.currency or "")

        lines.extend([
            "",
            "<b>💰 Финансовые условия</b>",
            f"<b>Начальная цена:</b> {escape(price)} {currency}".strip(),
        ])

    # Срок окончания
    if tender.deadline:
        deadline = timezone.localtime(
            tender.deadline
        ).strftime("%d.%m.%Y %H:%M")

        lines.append(
            f"<b>Окончание приёма:</b> {escape(deadline)}"
        )

    # Классификация
    if tender.okrb:
        lines.extend([
            "",
            "<b>📑 Классификация</b>",
            f"<b>Код ОКРБ:</b> {escape(tender.okrb)}",
        ])

    # Источник
    if tender.source:
        lines.extend([
            "",
            "<b>Источник:</b> "
            f"{escape(tender.source.name)}",
        ])

    # Описание
    if tender.description:
        description = str(tender.description).strip()

        if len(description) > 1000:
            description = description[:1000].rstrip() + "…"

        lines.extend([
            "",
            "<b>📝 Дополнительная информация</b>",
            escape(description),
        ])

    # Ссылки
    links = []

    if tender.url:
        links.append(
            f'<a href="{escape(tender.url, quote=True)}">'
            "Открыть первоисточник</a>"
        )

    if tender.aggregator_url:
        links.append(
            f'<a href="{escape(tender.aggregator_url, quote=True)}">'
            "Открыть карточку AI-TENDER</a>"
        )

    if links:
        lines.extend([
            "",
            *links,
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
                message = format_tender_notification(tender)

                # Защита от превышения лимита Telegram.
                if len(message) > 4000:
                    message = message[:3990] + "…"

                await bot.send_message(
                    chat_id=settings.TELEGRAM_ADMIN_ID,
                    text=message,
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
