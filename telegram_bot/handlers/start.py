from aiogram import Router, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile,
)

from asgiref.sync import sync_to_async

from telegram_bot.keyboards.main import get_main_keyboard
from telegram_bot.services.catalog import (
    get_products_page,
    get_product,
    get_services,
    search_catalog,
)
from django.conf import settings

from webapp.models import FooterInfo, ServicesContact


router = Router()

PAGE_SIZE = 4


def products_keyboard(page, pages):
    buttons = []

    if page > 0:
        buttons.append(
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=f"products_page:{page - 1}",
            )
        )

    if page + 1 < pages:
        buttons.append(
            InlineKeyboardButton(
                text="Вперёд ➡️",
                callback_data=f"products_page:{page + 1}",
            )
        )

    rows = []

    if buttons:
        rows.append(buttons)

    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


@sync_to_async(thread_sensitive=True)
def get_contacts_data():
    footer = FooterInfo.objects.first()
    service_contacts = list(ServicesContact.objects.all())

    return {
        "address": footer.address if footer else "",
        "phone_one": footer.phone_one if footer else "",
        "phone_two": footer.phone_two if footer else "",
        "email": settings.REQUEST_EMAIL,
        "services": [
            {
                "name": contact.name,
                "phone_one": contact.phone_one,
                "phone_two": contact.phone_two,
            }
            for contact in service_contacts
        ],
    }


@router.message(CommandStart())
async def start_handler(message: Message):
    user_is_admin = bool(
        settings.TELEGRAM_ADMIN_ID
        and message.from_user.id == int(settings.TELEGRAM_ADMIN_ID)
    )

    await message.answer(
        f"Здравствуйте, {message.from_user.first_name}!\n\n"
        "Добро пожаловать в Aironmaster! 🤖\n\n"
        "Здесь вы можете посмотреть наши изделия и услуги, "
        "узнать контакты или отправить заявку.\n\n"
        "Выберите нужный раздел:",
        reply_markup=get_main_keyboard(is_admin=user_is_admin),
    )


@router.message(Command("help"))
async def help_handler(message: Message):
    await message.answer(
        "🤖 Помощь по боту Aironmaster\n\n"
        "/start — главное меню\n"
        "/search название — поиск изделий и услуг\n"
        "/services — наши услуги\n"
        "/help — помощь\n\n"
        "/tenders — управление тендерами (администратор)\n"
        "/tenders_on — включить автопоиск\n"
        "/tenders_off — выключить автопоиск\n"
        "/tenders_status — статус автопоиска\n"
        "Также используйте кнопки меню."
    )


@router.message(Command("search"))
async def search_handler(
    message: Message,
    command: CommandObject,
):
    query = (command.args or "").strip()

    if len(query) < 2:
        await message.answer(
            "🔎 Чтобы найти изделие или услугу, отправьте команду "
            "с поисковым запросом.\n\n"
            "Например:\n"
            "/search шнек\n"
            "/search лазерная резка"
        )
        return

    result = await search_catalog(query)

    if not result["products"] and not result["services"]:
        await message.answer(
            f"По запросу «{query}» ничего не найдено."
        )
        return

    await message.answer(f"🔎 Результаты поиска: {query}")

    for product in result["products"]:
        text = f"🛠 {product['name']}"
        if product["description"]:
            text += f"\n\n{product['description'][:700]}"

        if product["image"]:
            data, filename = product["image"]
            await message.answer_photo(
                BufferedInputFile(data, filename=filename),
                caption=text[:1024],
            )
        else:
            await message.answer(text[:4000])

    for service in result["services"]:
        text = f"⚙️ {service['name']}"
        if service["description"]:
            text += f"\n\n{service['description'][:700]}"
        await message.answer(text[:4000])


@router.message(Command("services"))
@router.message(F.text == "🛠 Наши услуги")
async def services_handler(message: Message):
    services = await get_services()

    if not services:
        await message.answer("Список услуг пока пуст.")
        return

    await message.answer("⚙️ Наши услуги Aironmaster:")

    for service in services:
        text = f"⚙️ {service['name']}"

        if service["description"]:
            text += f"\n\n{service['description'][:600]}"

        if service["technology"]:
            text += f"\n\nТехнология:\n{service['technology'][:300]}"

        if service["photos"]:
            data, filename = service["photos"][0]
            await message.answer_photo(
                BufferedInputFile(data, filename=filename),
                caption=text[:1024],
            )
        else:
            await message.answer(text[:4000])


async def send_products(message, page=0):
    result = await get_products_page(page, PAGE_SIZE)

    if not result["items"]:
        await message.answer("В каталоге пока нет изделий.")
        return

    await message.answer(
        f"🛠 Каталог изделий\n"
        f"Страница {result['page'] + 1} из {result['pages']}\n"
        f"Всего изделий: {result['total']}"
    )

    for product in result["items"]:
        text = f"🛠 {product['name']}"

        if product["mission"]:
            text += f"\n\nПредназначение: {product['mission']}"

        if product["description"]:
            text += f"\n\n{product['description'][:600]}"

        if product["image"]:
            data, filename = product["image"]
            await message.answer_photo(
                BufferedInputFile(data, filename=filename),
                caption=text[:1024],
            )
        else:
            await message.answer(text[:4000])

    keyboard = products_keyboard(result["page"], result["pages"])

    if keyboard:
        await message.answer(
            "Перейти к другой странице:",
            reply_markup=keyboard,
        )


@router.message(F.text == "🛠 Посмотреть изделия")
async def products_handler(message: Message):
    await send_products(message)


@router.callback_query(F.data.startswith("products_page:"))
async def products_page_handler(callback: CallbackQuery):
    page = int(callback.data.split(":")[1])

    await callback.answer()
    await send_products(callback.message, page)


@router.message(F.text == "📞 Контакты")
async def contacts_handler(message: Message):
    data = await get_contacts_data()

    text = "📞 Контакты Aironmaster\n\n"

    if data["address"]:
        text += f"📍 Адрес:\n{data['address'].replace('<br/>', chr(10))}\n\n"

    if data["phone_one"]:
        text += f"☎️ Телефон: {data['phone_one']}\n"

    if data["phone_two"]:
        text += f"☎️ Телефон: {data['phone_two']}\n"

    if data["email"]:
        text += f"✉️ Email: {data['email']}\n"

    if data["services"]:
        text += "\nДополнительные контакты:\n"
        for contact in data["services"]:
            text += f"\n{contact['name']}\n"
            text += f"Телефон: {contact['phone_one']}\n"
            if contact["phone_two"]:
                text += f"Телефон: {contact['phone_two']}\n"

    text += "\n🌐 https://aironmaster.by/"

    await message.answer(text)

