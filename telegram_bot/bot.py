
from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from aiogram.fsm.storage.memory import MemoryStorage

from django.conf import settings

from telegram_bot.handlers.start import router as start_router
from telegram_bot.handlers.request import router as request_router


async def start_bot():
    if not settings.TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN не настроен в .env"
        )

    if not settings.TELEGRAM_ADMIN_ID:
        raise RuntimeError(
            "TELEGRAM_ADMIN_ID не настроен в .env"
        )

    bot = Bot(token=settings.TELEGRAM_BOT_TOKEN)

    dp = Dispatcher(storage=MemoryStorage())

    # Сначала обработчик заявок, затем остальные команды и меню.
    dp.include_router(request_router)
    dp.include_router(start_router)

    await bot.set_my_commands([
        BotCommand(
            command="start",
            description="Главное меню",
        ),
        BotCommand(
            command="search",
            description="Поиск изделий и услуг",
        ),
        BotCommand(
            command="services",
            description="Наши услуги",
        ),
        BotCommand(
            command="help",
            description="Помощь",
        ),
    ])

    me = await bot.get_me()
    print(f"Бот @{me.username} запущен!")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
