import json
from datetime import datetime

from aiogram import BaseMiddleware
from aiogram.types import Message
from django.conf import settings


ALLOWED_COMMANDS = {
    "/start",
    "/help",
    "/search",
    "/services",
}

ALLOWED_BUTTONS = {
    "📝 Отправить заявку",
    "🛠 Посмотреть изделия",
    "🛠 Наши услуги",
    "📞 Контакты",
}


def log_rejected_message(message: Message) -> None:
    user = message.from_user
    chat = message.chat

    content_type = getattr(message, "content_type", "unknown")
    if hasattr(content_type, "value"):
        content_type = content_type.value

    forward_origin = getattr(message, "forward_origin", None)

    payload = {
        "logged_at": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "message_date": (
            message.date.isoformat()
            if message.date
            else None
        ),
        "message_id": message.message_id,
        "user_id": user.id if user else None,
        "username": user.username if user else None,
        "first_name": user.first_name if user else None,
        "last_name": user.last_name if user else None,
        "chat_id": chat.id,
        "chat_type": chat.type,
        "content_type": str(content_type),
        "text": (message.text or message.caption or "")[:4000],
        "forwarded": forward_origin is not None,
        "forward_origin_type": (
            type(forward_origin).__name__
            if forward_origin
            else None
        ),
    }

    if message.contact:
        payload["contact"] = {
            "phone_number": message.contact.phone_number,
            "first_name": message.contact.first_name,
            "last_name": message.contact.last_name,
            "user_id": message.contact.user_id,
        }

    print(
        "[INBOUND_REJECTED] "
        + json.dumps(payload, ensure_ascii=False, default=str),
        flush=True,
    )


class InboundMessageGuard(BaseMiddleware):

    async def __call__(self, handler, event, data):
        if not isinstance(event, Message):
            return await handler(event, data)

        user = event.from_user

        if user is None:
            return None

        # Администраторы не ограничиваются.
        admin_ids = settings.TELEGRAM_ADMIN_ID

        if isinstance(admin_ids, int):
            admin_ids = [admin_ids]

        if user.id in admin_ids:
            return await handler(event, data)

        # Во время оформления заявки разрешаем необходимые сообщения.
        state = data.get("state")
        current_state = await state.get_state() if state else None

        if current_state and current_state.startswith("RequestStates:"):
            return await handler(event, data)

        # Вне заявки разрешены только предусмотренные команды.
        text = (event.text or "").strip()

        if text:
            command = text.split(maxsplit=1)[0].split("@", 1)[0]

            if command in ALLOWED_COMMANDS:
                return await handler(event, data)

            if text in ALLOWED_BUTTONS:
                return await handler(event, data)

        # Записываем отклонённое сообщение в лог.
        log_rejected_message(event)

        # Остальные сообщения обычных пользователей игнорируем.
        return None