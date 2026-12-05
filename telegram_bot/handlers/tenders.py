
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from asgiref.sync import sync_to_async
from django.conf import settings

from telegram_bot.models import TenderSearchQuery, TenderRegion, TenderScanControl
from telegram_bot.services.tender_regions import seed_regions


router = Router()

REGIONS_PAGE_SIZE = 12

COUNTRY_NAMES = {
    "BY": "🇧🇾 Беларусь",
    "RU": "🇷🇺 Россия",
}


class TenderStates(StatesGroup):
    # Добавление направления
    add_title = State()
    add_broad_keywords = State()
    add_keywords = State()
    add_exact_keywords = State()

    # Редактирование направления
    edit_title = State()
    edit_broad_keywords = State()
    edit_keywords = State()
    edit_exact_keywords = State()

    # Добавление региона
    region_add_name = State()


def is_admin(user_id):
    return bool(
        settings.TELEGRAM_ADMIN_ID
        and user_id == int(settings.TELEGRAM_ADMIN_ID)
    )


def normalize_keyword_input(value):
    """
    Нормализует список ключей.

    Пустой список можно передать символом "-" или словом "нет".
    Удаляет пустые строки и повторяющиеся ключи.
    """
    value = (value or "").strip()

    if value.lower() in {"-", "—", "нет"}:
        return ""

    keywords = list(dict.fromkeys(
        line.strip()
        for line in value.splitlines()
        if line.strip()
    ))

    return "\n".join(keywords)


def format_keyword_group(value):
    return value.strip() if value and value.strip() else "— не указаны —"


def has_any_keywords(broad, narrow, exact):
    return bool(
        normalize_keyword_input(broad)
        or normalize_keyword_input(narrow)
        or normalize_keyword_input(exact)
    )


# ============================================================
# КЛАВИАТУРЫ
# ============================================================

def main_tenders_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="➕ Добавить направление",
                    callback_data="tenders:add",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📋 Поисковые направления",
                    callback_data="tenders:list",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🌍 Регионы поиска",
                    callback_data="tenders:regions",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🤖 Автоматический поиск",
                    callback_data="tenders:autoscan",
                ),
            ],
        ]
    )


def query_actions_keyboard(query_id, is_active):
    status_text = "🔴 Отключить" if is_active else "🟢 Включить"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✏️ Редактировать",
                    callback_data=f"tq:edit:{query_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=status_text,
                    callback_data=f"tq:toggle:{query_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🗑 Удалить",
                    callback_data=f"tq:delete:{query_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ К направлениям",
                    callback_data="tenders:list",
                ),
            ],
        ]
    )


def delete_confirmation_keyboard(query_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, удалить",
                    callback_data=f"tq:delete_yes:{query_id}",
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=f"tq:view:{query_id}",
                ),
            ],
        ]
    )


def countries_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🇧🇾 Беларусь",
                    callback_data="regions:country:BY",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🇷🇺 Россия",
                    callback_data="regions:country:RU",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ В меню тендеров",
                    callback_data="tenders:menu",
                ),
            ],
        ]
    )


def region_list_keyboard(regions, country, page, total_pages):
    rows = []

    for region in regions:
        status = "🟢" if region["is_active"] else "🔴"

        rows.append([
            InlineKeyboardButton(
                text=f"{status} {region['name'][:45]}",
                callback_data=f"region:view:{region['id']}",
            ),
        ])

    navigation = []

    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="⬅️",
                callback_data=f"regions:list:{country}:{page - 1}",
            )
        )

    if page + 1 < total_pages:
        navigation.append(
            InlineKeyboardButton(
                text="➡️",
                callback_data=f"regions:list:{country}:{page + 1}",
            )
        )

    if navigation:
        rows.append(navigation)

    rows.append([
        InlineKeyboardButton(
            text="➕ Добавить регион",
            callback_data=f"region:add:{country}",
        ),
    ])

    rows.append([
        InlineKeyboardButton(
            text="⬅️ К выбору страны",
            callback_data="tenders:regions",
        ),
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def region_actions_keyboard(region_id, country, is_active):
    status_text = "🔴 Отключить" if is_active else "🟢 Включить"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=status_text,
                    callback_data=f"region:toggle:{region_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🗑 Удалить",
                    callback_data=f"region:delete:{region_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ К регионам",
                    callback_data=f"regions:list:{country}:0",
                ),
            ],
        ]
    )


def region_delete_confirmation_keyboard(region_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, удалить",
                    callback_data=f"region:delete_yes:{region_id}",
                ),
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=f"region:view:{region_id}",
                ),
            ],
        ]
    )


def region_add_cancel_keyboard(country):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="❌ Отмена",
                    callback_data=f"region:cancel:{country}",
                ),
            ],
        ]
    )


# ============================================================
# РАБОТА С ПОИСКОВЫМИ НАПРАВЛЕНИЯМИ
# ============================================================

@sync_to_async(thread_sensitive=True)
def get_queries():
    return list(
        TenderSearchQuery.objects.order_by("title").values(
            "id",
            "title",
            "broad_keywords",
            "keywords",
            "exact_keywords",
            "is_active",
        )
    )


@sync_to_async(thread_sensitive=True)
def get_query(query_id):
    return TenderSearchQuery.objects.filter(
        pk=query_id
    ).values(
        "id",
        "title",
        "broad_keywords",
        "keywords",
        "exact_keywords",
        "is_active",
    ).first()


@sync_to_async(thread_sensitive=True)
def create_query(title, broad_keywords, keywords, exact_keywords):
    return TenderSearchQuery.objects.create(
        title=title,
        broad_keywords=broad_keywords,
        keywords=keywords,
        exact_keywords=exact_keywords,
    )


@sync_to_async(thread_sensitive=True)
def update_query(
    query_id,
    title,
    broad_keywords,
    keywords,
    exact_keywords,
):
    return TenderSearchQuery.objects.filter(
        pk=query_id
    ).update(
        title=title,
        broad_keywords=broad_keywords,
        keywords=keywords,
        exact_keywords=exact_keywords,
    )


@sync_to_async(thread_sensitive=True)
def toggle_query(query_id):
    query = TenderSearchQuery.objects.filter(
        pk=query_id
    ).first()

    if not query:
        return None

    query.is_active = not query.is_active
    query.save(update_fields=["is_active", "updated_at"])

    return query.is_active


@sync_to_async(thread_sensitive=True)
def delete_query(query_id):
    deleted, _ = TenderSearchQuery.objects.filter(
        pk=query_id
    ).delete()

    return deleted


@sync_to_async(thread_sensitive=True)
def get_tender_scan_enabled():
    control, _ = TenderScanControl.objects.get_or_create(
        pk=1,
        defaults={"enabled": True},
    )
    return control.enabled


@sync_to_async(thread_sensitive=True)
def set_tender_scan_enabled(enabled):
    control, _ = TenderScanControl.objects.get_or_create(
        pk=1,
        defaults={"enabled": enabled},
    )

    if control.enabled != enabled:
        control.enabled = enabled
        control.save(update_fields=["enabled", "updated_at"])

    return control.enabled


def autoscan_keyboard(enabled):
    button_text = (
        "🔴 Выключить автопоиск"
        if enabled
        else "🟢 Включить автопоиск"
    )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=button_text,
                    callback_data="tenders:autoscan_toggle",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ В меню тендеров",
                    callback_data="tenders:menu",
                ),
            ],
        ]
    )


async def show_autoscan_control(target, edit=False):
    enabled = await get_tender_scan_enabled()

    status = (
        "🟢 ВКЛЮЧЁН"
        if enabled
        else "🔴 ВЫКЛЮЧЕН"
    )

    text = (
        "🤖 АВТОМАТИЧЕСКИЙ ПОИСК ТЕНДЕРОВ\n\n"
        f"Статус: {status}\n\n"
        "Расписание: каждые 30 минут.\n\n"
        "Если автопоиск выключен, плановые проверки "
        "не выполняются.\n\n"
        "Ручной запуск сканирования продолжает работать "
        "независимо от этой настройки."
    )

    if edit:
        await target.message.edit_text(
            text,
            reply_markup=autoscan_keyboard(enabled),
        )
    else:
        await target.answer(
            text,
            reply_markup=autoscan_keyboard(enabled),
        )


def query_keywords_text(query):
    return (
        "🔎 ШИРОКИЕ КЛЮЧИ:\n"
        f"{format_keyword_group(query['broad_keywords'])}\n\n"
        "🎯 УЗКИЕ КЛЮЧИ:\n"
        f"{format_keyword_group(query['keywords'])}\n\n"
        "📌 ТОЧНЫЕ ФРАЗЫ:\n"
        f"{format_keyword_group(query['exact_keywords'])}"
    )


async def show_tenders_panel(message):
    await message.answer(
        "📊 АДМИНИСТРИРОВАНИЕ ТЕНДЕРОВ\n\n"
        "Здесь можно управлять поисковыми направлениями "
        "и регионами поиска.",
        reply_markup=main_tenders_keyboard(),
    )


async def show_queries(target, edit=False):
    queries = await get_queries()

    if not queries:
        text = (
            "📋 Поисковых направлений пока нет.\n\n"
            "Добавьте первое направление."
        )

        keyboard = main_tenders_keyboard()

    else:
        text = "📋 ПОИСКОВЫЕ НАПРАВЛЕНИЯ\n\n"
        keyboard_rows = []

        for query in queries:
            status = (
                "🟢 Активно"
                if query["is_active"]
                else "🔴 Отключено"
            )

            text += (
                f"#{query['id']} — {query['title']}\n"
                f"Статус: {status}\n\n"
            )

            keyboard_rows.append([
                InlineKeyboardButton(
                    text=f"⚙️ {query['title'][:45]}",
                    callback_data=f"tq:view:{query['id']}",
                ),
            ])

        keyboard_rows.append([
            InlineKeyboardButton(
                text="➕ Добавить направление",
                callback_data="tenders:add",
            ),
        ])

        keyboard_rows.append([
            InlineKeyboardButton(
                text="⬅️ В меню тендеров",
                callback_data="tenders:menu",
            ),
        ])

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=keyboard_rows
        )

    if edit:
        await target.message.edit_text(
            text,
            reply_markup=keyboard,
        )
    else:
        await target.answer(
            text,
            reply_markup=keyboard,
        )


# ============================================================
# РАБОТА С РЕГИОНАМИ
# ============================================================

@sync_to_async(thread_sensitive=True)
def initialize_regions(country):
    return seed_regions(country)


@sync_to_async(thread_sensitive=True)
def get_regions_page(country, page):
    queryset = TenderRegion.objects.filter(
        country=country
    ).order_by("name")

    total = queryset.count()

    total_pages = max(
        1,
        (total + REGIONS_PAGE_SIZE - 1) // REGIONS_PAGE_SIZE,
    )

    page = max(0, min(page, total_pages - 1))

    start = page * REGIONS_PAGE_SIZE
    end = start + REGIONS_PAGE_SIZE

    regions = list(
        queryset.values(
            "id",
            "name",
            "is_active",
        )[start:end]
    )

    return regions, total, page, total_pages


@sync_to_async(thread_sensitive=True)
def get_region(region_id):
    return TenderRegion.objects.filter(
        pk=region_id
    ).values(
        "id",
        "country",
        "name",
        "is_active",
    ).first()


@sync_to_async(thread_sensitive=True)
def toggle_region(region_id):
    region = TenderRegion.objects.filter(
        pk=region_id
    ).first()

    if not region:
        return None

    region.is_active = not region.is_active

    region.save(
        update_fields=["is_active"]
    )

    return region.is_active


@sync_to_async(thread_sensitive=True)
def create_region(country, name):
    region, created = TenderRegion.objects.get_or_create(
        country=country,
        name=name,
        defaults={
            "is_active": True,
        },
    )

    return region.id, created


@sync_to_async(thread_sensitive=True)
def delete_region(region_id):
    deleted, _ = TenderRegion.objects.filter(
        pk=region_id
    ).delete()

    return deleted


async def show_regions_countries(target, edit=False):
    text = (
        "🌍 РЕГИОНЫ ПОИСКА\n\n"
        "Выберите страну, регионы которой хотите настроить."
    )

    if edit:
        await target.message.edit_text(
            text,
            reply_markup=countries_keyboard(),
        )
    else:
        await target.answer(
            text,
            reply_markup=countries_keyboard(),
        )


async def show_region_list(target, country, page=0, edit=False):
    if country not in COUNTRY_NAMES:
        return

    regions, total, page, total_pages = await get_regions_page(
        country,
        page,
    )

    active_count = sum(
        1 for region in regions if region["is_active"]
    )

    text = (
        f"🌍 РЕГИОНЫ: {COUNTRY_NAMES[country]}\n\n"
        f"Всего регионов: {total}\n"
        f"Активных на этой странице: {active_count}\n\n"
        "🟢 — участвует в поиске\n"
        "🔴 — отключён\n\n"
        f"Страница {page + 1} из {total_pages}\n\n"
        "Выберите регион для управления:"
    )

    keyboard = region_list_keyboard(
        regions,
        country,
        page,
        total_pages,
    )

    if edit:
        await target.message.edit_text(
            text,
            reply_markup=keyboard,
        )
    else:
        await target.answer(
            text,
            reply_markup=keyboard,
        )


async def show_region_details(callback, region):
    status = (
        "🟢 Участвует в поиске"
        if region["is_active"]
        else "🔴 Отключён от поиска"
    )

    await callback.message.edit_text(
        f"🌍 РЕГИОН: {region['name']}\n\n"
        f"Страна: {COUNTRY_NAMES[region['country']]}\n"
        f"Статус: {status}",
        reply_markup=region_actions_keyboard(
            region["id"],
            region["country"],
            region["is_active"],
        ),
    )


# ============================================================
# ВХОД В РАЗДЕЛ ТЕНДЕРОВ
# ============================================================

@router.message(Command("tenders"))
@router.message(F.text == "📊 Тендеры")
async def tenders_entry(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    await state.clear()
    await show_tenders_panel(message)


@router.callback_query(F.data.startswith("tenders:"))
async def tenders_menu_callback(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "⛔ Доступ запрещён.",
            show_alert=True,
        )
        return

    action = callback.data.split(":", 1)[1]

    await callback.answer()

    if action == "menu":
        await state.clear()

        await callback.message.edit_text(
            "📊 АДМИНИСТРИРОВАНИЕ ТЕНДЕРОВ\n\n"
            "Выберите действие:",
            reply_markup=main_tenders_keyboard(),
        )

    elif action == "list":
        await show_queries(callback, edit=True)

    elif action == "add":
        await state.clear()
        await state.set_state(TenderStates.add_title)

        await callback.message.answer(
            "➕ ДОБАВЛЕНИЕ ПОИСКОВОГО НАПРАВЛЕНИЯ\n\n"
            "Шаг 1 из 4.\n"
            "Введите название направления.\n\n"
            "Например: Металлообработка"
        )


    elif action == "regions":
        await state.clear()
        await show_regions_countries(callback, edit=True)

    elif action == "autoscan":
        await state.clear()
        await show_autoscan_control(callback, edit=True)

    elif action == "autoscan_toggle":
        enabled = await get_tender_scan_enabled()
        await set_tender_scan_enabled(not enabled)
        await show_autoscan_control(callback, edit=True)


# ============================================================
# КНОПКИ ПОИСКОВЫХ НАПРАВЛЕНИЙ
# ============================================================

@router.callback_query(F.data.startswith("tq:"))
async def query_callback(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "⛔ Доступ запрещён.",
            show_alert=True,
        )
        return

    parts = callback.data.split(":")

    if len(parts) != 3:
        await callback.answer("Некорректная команда.")
        return

    action = parts[1]

    try:
        query_id = int(parts[2])
    except ValueError:
        await callback.answer("Некорректный ID.")
        return

    await callback.answer()

    if action == "view":
        query = await get_query(query_id)

        if not query:
            await callback.message.edit_text(
                "Поисковое направление не найдено."
            )
            return

        status = (
            "🟢 Активно"
            if query["is_active"]
            else "🔴 Отключено"
        )

        await callback.message.edit_text(
            f"⚙️ {query['title']}\n\n"
            f"Статус: {status}\n\n"
            f"{query_keywords_text(query)}",
            reply_markup=query_actions_keyboard(
                query["id"],
                query["is_active"],
            ),
        )

    elif action == "toggle":
        result = await toggle_query(query_id)

        if result is None:
            await callback.message.edit_text(
                "Поисковое направление не найдено."
            )
            return

        query = await get_query(query_id)

        status = (
            "включено 🟢"
            if result
            else "отключено 🔴"
        )

        await callback.message.edit_text(
            f"Направление «{query['title']}» {status}.\n\n"
            f"{query_keywords_text(query)}",
            reply_markup=query_actions_keyboard(
                query_id,
                result,
            ),
        )

    elif action == "edit":
        query = await get_query(query_id)

        if not query:
            await callback.message.edit_text(
                "Поисковое направление не найдено."
            )
            return

        await state.clear()

        await state.update_data(
            edit_query_id=query_id,
        )

        await state.set_state(TenderStates.edit_title)

        await callback.message.answer(
            "✏️ РЕДАКТИРОВАНИЕ НАПРАВЛЕНИЯ\n\n"
            f"Текущее название: {query['title']}\n\n"
            "Шаг 1 из 4.\n"
            "Введите новое название:"
        )

    elif action == "delete":
        query = await get_query(query_id)

        if not query:
            await callback.message.edit_text(
                "Поисковое направление не найдено."
            )
            return

        await callback.message.edit_text(
            f"⚠️ Удалить направление «{query['title']}»?\n\n"
            "Это действие нельзя отменить.",
            reply_markup=delete_confirmation_keyboard(
                query_id
            ),
        )

    elif action == "delete_yes":
        deleted = await delete_query(query_id)

        if deleted:
            await callback.message.edit_text(
                "🗑 Поисковое направление удалено."
            )
        else:
            await callback.message.edit_text(
                "Направление уже отсутствует."
            )

        await show_queries(
            callback.message,
            edit=False,
        )


# ============================================================
# КНОПКИ РЕГИОНОВ
# ============================================================

@router.callback_query(F.data.startswith("regions:"))
async def regions_callback(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "⛔ Доступ запрещён.",
            show_alert=True,
        )
        return

    parts = callback.data.split(":")

    await callback.answer()

    if parts[1] == "country":
        country = parts[2]

        if country not in COUNTRY_NAMES:
            return

        await state.clear()

        # На случай новой установки справочник заполнится автоматически.
        await initialize_regions(country)

        await show_region_list(
            callback,
            country,
            page=0,
            edit=True,
        )

    elif parts[1] == "list":
        country = parts[2]
        page = int(parts[3])

        if country not in COUNTRY_NAMES:
            return

        await show_region_list(
            callback,
            country,
            page=page,
            edit=True,
        )


@router.callback_query(F.data.startswith("region:"))
async def region_callback(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "⛔ Доступ запрещён.",
            show_alert=True,
        )
        return

    parts = callback.data.split(":")
    action = parts[1]

    await callback.answer()

    if action == "add":
        country = parts[2]

        if country not in COUNTRY_NAMES:
            return

        await state.clear()

        await state.update_data(
            region_add_country=country
        )

        await state.set_state(
            TenderStates.region_add_name
        )

        await callback.message.answer(
            "➕ ДОБАВЛЕНИЕ РЕГИОНА\n\n"
            f"Страна: {COUNTRY_NAMES[country]}\n\n"
            "Введите название региона:",
            reply_markup=region_add_cancel_keyboard(
                country
            ),
        )

    elif action == "cancel":
        country = parts[2]

        await state.clear()

        await show_region_list(
            callback,
            country,
            page=0,
            edit=True,
        )

    elif action == "view":
        region_id = int(parts[2])
        region = await get_region(region_id)

        if not region:
            await callback.message.edit_text(
                "Регион не найден."
            )
            return

        await show_region_details(
            callback,
            region,
        )

    elif action == "toggle":
        region_id = int(parts[2])

        result = await toggle_region(region_id)

        if result is None:
            await callback.message.edit_text(
                "Регион не найден."
            )
            return

        region = await get_region(region_id)

        await show_region_details(
            callback,
            region,
        )

    elif action == "delete":
        region_id = int(parts[2])
        region = await get_region(region_id)

        if not region:
            await callback.message.edit_text(
                "Регион не найден."
            )
            return

        await callback.message.edit_text(
            f"⚠️ Удалить регион «{region['name']}»?\n\n"
            "Если к нему привязаны найденные тендеры, "
            "связь с регионом будет очищена.",
            reply_markup=region_delete_confirmation_keyboard(
                region_id
            ),
        )

    elif action == "delete_yes":
        region_id = int(parts[2])
        region = await get_region(region_id)

        if not region:
            await callback.message.edit_text(
                "Регион уже отсутствует."
            )
            return

        country = region["country"]

        deleted = await delete_region(region_id)

        if deleted:
            await callback.message.edit_text(
                f"🗑 Регион «{region['name']}» удалён."
            )
        else:
            await callback.message.edit_text(
                "Не удалось удалить регион."
            )

        await show_region_list(
            callback.message,
            country,
            page=0,
            edit=False,
        )


# ============================================================
# ДОБАВЛЕНИЕ ПОИСКОВЫХ НАПРАВЛЕНИЙ
# ============================================================

@router.message(TenderStates.add_title)
async def add_query_title(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    title = (message.text or "").strip()

    if len(title) < 2:
        await message.answer(
            "Название слишком короткое. Попробуйте ещё раз."
        )
        return

    if len(title) > 200:
        await message.answer(
            "Название не должно превышать 200 символов."
        )
        return

    await state.update_data(
        new_query_title=title
    )

    await state.set_state(
        TenderStates.add_broad_keywords
    )

    await message.answer(
        "Шаг 2 из 4 — ШИРОКИЕ КЛЮЧИ.\n\n"
        "Введите общие слова для расширенного поиска.\n"
        "Каждый ключ указывайте с новой строки.\n\n"
        "Например:\n"
        "металл\n"
        "оборудование\n"
        "изготовление\n\n"
        "Если эта группа не нужна, отправьте знак -"
    )


@router.message(TenderStates.add_broad_keywords)
async def add_query_broad_keywords(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    keywords = normalize_keyword_input(message.text)

    if len(keywords) > 10000:
        await message.answer(
            "Слишком большой список. Максимум 10000 символов."
        )
        return

    await state.update_data(
        new_query_broad_keywords=keywords
    )

    await state.set_state(
        TenderStates.add_keywords
    )

    await message.answer(
        "Шаг 3 из 4 — УЗКИЕ КЛЮЧИ.\n\n"
        "Введите конкретные направления, виды работ "
        "или названия изделий.\n"
        "Каждый ключ указывайте с новой строки.\n\n"
        "Например:\n"
        "лазерная резка\n"
        "раскрой металла\n"
        "металлообработка\n"
        "металлоконструкции\n\n"
        "Если эта группа не нужна, отправьте знак -"
    )


@router.message(TenderStates.add_keywords)
async def add_query_keywords(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    keywords = normalize_keyword_input(message.text)

    if len(keywords) > 10000:
        await message.answer(
            "Слишком большой список. Максимум 10000 символов."
        )
        return

    await state.update_data(
        new_query_keywords=keywords
    )

    await state.set_state(
        TenderStates.add_exact_keywords
    )

    await message.answer(
        "Шаг 4 из 4 — ТОЧНЫЕ ФРАЗЫ.\n\n"
        "Введите полные фразы, которые нужно дополнительно "
        "проверять при поиске.\n"
        "Каждую фразу указывайте с новой строки.\n\n"
        "Например:\n"
        "резка листового металла\n"
        "изготовление деталей по чертежам\n"
        "изготовление шнеков\n\n"
        "Если эта группа не нужна, отправьте знак -"
    )


@router.message(TenderStates.add_exact_keywords)
async def add_query_exact_keywords(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    exact_keywords = normalize_keyword_input(message.text)

    if len(exact_keywords) > 10000:
        await message.answer(
            "Слишком большой список. Максимум 10000 символов."
        )
        return

    data = await state.get_data()

    broad_keywords = data.get("new_query_broad_keywords", "")
    keywords = data.get("new_query_keywords", "")

    if not has_any_keywords(
        broad_keywords,
        keywords,
        exact_keywords,
    ):
        await message.answer(
            "Нужно указать хотя бы один ключ "
            "в одной из трёх групп.\n\n"
            "Введите точные фразы или вернитесь к добавлению "
            "направления заново."
        )
        return

    await create_query(
        title=data["new_query_title"],
        broad_keywords=broad_keywords,
        keywords=keywords,
        exact_keywords=exact_keywords,
    )

    await state.clear()

    await message.answer(
        f"✅ Направление «{data['new_query_title']}» добавлено!\n\n"
        "🔎 ШИРОКИЕ КЛЮЧИ:\n"
        f"{format_keyword_group(broad_keywords)}\n\n"
        "🎯 УЗКИЕ КЛЮЧИ:\n"
        f"{format_keyword_group(keywords)}\n\n"
        "📌 ТОЧНЫЕ ФРАЗЫ:\n"
        f"{format_keyword_group(exact_keywords)}",
        reply_markup=main_tenders_keyboard(),
    )


# ============================================================
# РЕДАКТИРОВАНИЕ ПОИСКОВЫХ НАПРАВЛЕНИЙ
# ============================================================

@router.message(TenderStates.edit_title)
async def edit_query_title(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    title = (message.text or "").strip()

    if len(title) < 2 or len(title) > 200:
        await message.answer(
            "Название должно содержать от 2 до 200 символов."
        )
        return

    await state.update_data(
        edit_query_title=title
    )

    await state.set_state(
        TenderStates.edit_broad_keywords
    )

    await message.answer(
        "Шаг 2 из 4 — ШИРОКИЕ КЛЮЧИ.\n\n"
        "Отправьте новый список широких ключей.\n"
        "Каждый ключ с новой строки.\n\n"
        "Отправьте знак -, чтобы очистить эту группу."
    )


@router.message(TenderStates.edit_broad_keywords)
async def edit_query_broad_keywords(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    keywords = normalize_keyword_input(message.text)

    if len(keywords) > 10000:
        await message.answer(
            "Слишком большой список. Максимум 10000 символов."
        )
        return

    await state.update_data(
        edit_broad_keywords=keywords
    )

    await state.set_state(
        TenderStates.edit_keywords
    )

    await message.answer(
        "Шаг 3 из 4 — УЗКИЕ КЛЮЧИ.\n\n"
        "Отправьте новый список узких ключей.\n"
        "Каждый ключ с новой строки.\n\n"
        "Отправьте знак -, чтобы очистить эту группу."
    )


@router.message(TenderStates.edit_keywords)
async def edit_query_keywords(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    keywords = normalize_keyword_input(message.text)

    if len(keywords) > 10000:
        await message.answer(
            "Слишком большой список. Максимум 10000 символов."
        )
        return

    await state.update_data(
        edit_keywords=keywords
    )

    await state.set_state(
        TenderStates.edit_exact_keywords
    )

    await message.answer(
        "Шаг 4 из 4 — ТОЧНЫЕ ФРАЗЫ.\n\n"
        "Отправьте новый список точных фраз.\n"
        "Каждую фразу с новой строки.\n\n"
        "Отправьте знак -, чтобы очистить эту группу."
    )


@router.message(TenderStates.edit_exact_keywords)
async def edit_query_exact_keywords(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    exact_keywords = normalize_keyword_input(message.text)

    if len(exact_keywords) > 10000:
        await message.answer(
            "Слишком большой список. Максимум 10000 символов."
        )
        return

    data = await state.get_data()

    broad_keywords = data.get("edit_broad_keywords", "")
    keywords = data.get("edit_keywords", "")

    if not has_any_keywords(
        broad_keywords,
        keywords,
        exact_keywords,
    ):
        await message.answer(
            "Нельзя сохранить направление без единого ключа.\n\n"
            "Укажите хотя бы один ключ в одной из трёх групп."
        )
        return

    updated = await update_query(
        query_id=data["edit_query_id"],
        title=data["edit_query_title"],
        broad_keywords=broad_keywords,
        keywords=keywords,
        exact_keywords=exact_keywords,
    )

    await state.clear()

    if updated:
        await message.answer(
            "✅ Поисковое направление обновлено!\n\n"
            "🔎 ШИРОКИЕ КЛЮЧИ:\n"
            f"{format_keyword_group(broad_keywords)}\n\n"
            "🎯 УЗКИЕ КЛЮЧИ:\n"
            f"{format_keyword_group(keywords)}\n\n"
            "📌 ТОЧНЫЕ ФРАЗЫ:\n"
            f"{format_keyword_group(exact_keywords)}",
            reply_markup=main_tenders_keyboard(),
        )
    else:
        await message.answer(
            "Не удалось обновить направление: оно не найдено.",
            reply_markup=main_tenders_keyboard(),
        )


# ============================================================
# ДОБАВЛЕНИЕ РЕГИОНОВ
# ============================================================

@router.message(TenderStates.region_add_name)
async def add_region_name(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    name = (message.text or "").strip()

    if len(name) < 2:
        await message.answer(
            "Название региона слишком короткое."
        )
        return

    if len(name) > 200:
        await message.answer(
            "Название региона не должно превышать 200 символов."
        )
        return

    data = await state.get_data()
    country = data["region_add_country"]

    try:
        region_id, created = await create_region(
            country,
            name,
        )
    except Exception:
        await message.answer(
            "Не удалось сохранить регион. Попробуйте ещё раз."
        )
        return

    await state.clear()

    if created:
        result_text = f"✅ Регион «{name}» добавлен."
    else:
        result_text = (
            f"ℹ️ Регион «{name}» уже существует. "
            "Повторная запись не создана."
        )

    await message.answer(result_text)

    await send_region_list(
        message,
        country,
        page=0,
    )


async def send_region_list(message, country, page=0):
    regions, total, page, total_pages = await get_regions_page(
        country,
        page,
    )

    active_count = sum(
        1 for region in regions if region["is_active"]
    )

    text = (
        f"🌍 РЕГИОНЫ: {COUNTRY_NAMES[country]}\n\n"
        f"Всего регионов: {total}\n"
        f"Активных на этой странице: {active_count}\n\n"
        "🟢 — участвует в поиске\n"
        "🔴 — отключён\n\n"
        f"Страница {page + 1} из {total_pages}\n\n"
        "Выберите регион для управления:"
    )

    await message.answer(
        text,
        reply_markup=region_list_keyboard(
            regions,
            country,
            page,
            total_pages,
        ),
    )


# ============================================================
# ОТМЕНА ДЕЙСТВИЙ
# ============================================================

@router.message(F.text == "❌ Отмена")
async def cancel_tender_action(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        return

    await state.clear()

    await message.answer(
        "Действие отменено.",
        reply_markup=main_tenders_keyboard(),
    )

# ============================================================
# УПРАВЛЕНИЕ АВТОМАТИЧЕСКИМ ПОИСКОМ
# ============================================================

@router.message(Command("tenders_on"))
async def tenders_autoscan_on(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    await set_tender_scan_enabled(True)

    await message.answer(
        "🟢 Автоматический поиск тендеров включён.\n\n"
        "Плановые проверки выполняются каждые 30 минут."
    )


@router.message(Command("tenders_off"))
async def tenders_autoscan_off(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    await set_tender_scan_enabled(False)

    await message.answer(
        "🔴 Автоматический поиск тендеров выключен.\n\n"
        "Плановые проверки выполняться не будут.\n"
        "Ручное сканирование остаётся доступным."
    )


@router.message(Command("tenders_status"))
async def tenders_autoscan_status(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Доступ запрещён.")
        return

    await show_autoscan_control(message)
