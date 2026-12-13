
import asyncio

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
from django.db.models import Q

from telegram_bot.models import (
    TenderSearchQuery,
    TenderRegion,
    TenderScanControl,
    Tender,
)
from telegram_bot.services.tender_regions import seed_regions
from telegram_bot.services.ai_tender import scan_active_tenders
from telegram_bot.services.gosplan import scan_russian_tenders as scan_gosplan
from telegram_bot.services.tenderguru import scan_russian_tenders as scan_tenderguru


router = Router()

REGIONS_PAGE_SIZE = 12
TENDERS_PAGE_SIZE = 5

TENDER_STATUS_NAMES = {
    "new": "🆕 Новая",
    "viewed": "👁 Просмотрена",
    "archived": "📦 В архиве",
}

TENDER_STATUS_FILTERS = {
    "all": "Все статусы",
    "new": "🆕 Новые",
    "viewed": "👁 Просмотренные",
    "archived": "📦 Архив",
}

COUNTRY_FILTERS = {
    "all": "🌍 Все страны",
    "BY": "🇧🇾 Беларусь",
    "RU": "🇷🇺 Россия",
}

COUNTRY_NAMES = {
    "BY": "🇧🇾 Беларусь",
    "RU": "🇷🇺 Россия",
}

# Не допускаем одновременного запуска нескольких ручных сканирований.
MANUAL_SCAN_LOCK = asyncio.Lock()


# ============================================================
# РУЧНОЙ ПОИСК ТЕНДЕРОВ
# ============================================================

@sync_to_async(thread_sensitive=True)
def run_manual_tender_scan(country):
    """
    Запускает сборщики только выбранной страны.

    BY — только AI-TENDER.
    RU — только GosPlan и TenderGuru.
    """

    statistics = {
        "queries": 0,
        "keywords": 0,
        "found": 0,
        "created": 0,
        "updated": 0,
        "skipped": 0,
    }

    errors = []

    if country == "BY":
        collectors = [
            ("AI-TENDER", scan_active_tenders, True),
        ]

    elif country == "RU":
        collectors = [
            ("GosPlan", scan_gosplan, False),
            ("TenderGuru", scan_tenderguru, False),
        ]

    else:
        return {
            "statistics": statistics,
            "errors": ["Не выбрана страна поиска."],
        }

    for source_name, collector, nested_result in collectors:
        try:
            result = collector()

            if not isinstance(result, dict):
                errors.append(
                    f"{source_name}: некорректный формат результата."
                )
                continue

            if nested_result:
                source_statistics = result.get("statistics", {})
            else:
                source_statistics = result

            if not isinstance(source_statistics, dict):
                errors.append(
                    f"{source_name}: некорректная статистика."
                )
                continue

            for key in statistics:
                value = source_statistics.get(key, 0)

                if isinstance(value, (int, float)):
                    statistics[key] += value

            source_errors = result.get("errors", [])

            if isinstance(source_errors, (list, tuple)):
                for error in source_errors:
                    errors.append(f"{source_name}: {error}")

            elif isinstance(source_errors, int):
                if source_errors > 0:
                    errors.append(
                        f"{source_name}: внутренних ошибок — {source_errors}"
                    )

            elif source_errors:
                errors.append(
                    f"{source_name}: {str(source_errors)}"
                )

        except Exception as exc:
            errors.append(f"{source_name}: {exc}")

    return {
        "statistics": statistics,
        "errors": errors,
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


# ============================================================
# ОБЩИЕ ФУНКЦИИ
# ============================================================

def is_admin(user_id):
    """
    Поддерживает несколько ID администраторов в settings.py:
    TELEGRAM_ADMIN_ID = [83027638, 479972135]
    """
    return bool(
        settings.TELEGRAM_ADMIN_ID
        and user_id in settings.TELEGRAM_ADMIN_ID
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
                    text="📑 Найденные закупки",
                    callback_data="tenders:found",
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
                    text="🔍 Запустить поиск сейчас",
                    callback_data="tenders:scan",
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


def scan_country_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🇧🇾 Искать в Беларуси",
                    callback_data="tenders:scan_by",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🇷🇺 Искать в России",
                    callback_data="tenders:scan_ru",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="tenders:menu",
                ),
            ],
        ]
    )


# ============================================================
# ПОЛУЧЕНИЕ НАЙДЕННЫХ ЗАКУПОК
# ============================================================

@sync_to_async(thread_sensitive=True)
def get_tenders_page(country, status, page):
    queryset = Tender.objects.select_related(
        "source",
        "region",
    ).all()

    if country in ("BY", "RU"):
        queryset = queryset.filter(region__country=country)

    if status in ("new", "viewed", "archived"):
        queryset = queryset.filter(status=status)

    total = queryset.count()

    total_pages = max(
        1,
        (total + TENDERS_PAGE_SIZE - 1) // TENDERS_PAGE_SIZE,
    )

    page = max(0, min(page, total_pages - 1))

    start = page * TENDERS_PAGE_SIZE
    end = start + TENDERS_PAGE_SIZE

    tenders = list(
        queryset.order_by("-discovered_at", "-id")[start:end]
    )

    return tenders, total, page, total_pages


@sync_to_async(thread_sensitive=True)
def get_tender_details(tender_id):
    return Tender.objects.select_related(
        "source",
        "region",
    ).filter(pk=tender_id).first()


# ============================================================
# КЛАВИАТУРА И СПИСОК НАЙДЕННЫХ ЗАКУПОК
# ============================================================

def found_tenders_keyboard(country, status, page, tenders, total_pages):
    keyboard = []

    # Фильтр по стране.
    country_row = []

    for code, name in COUNTRY_FILTERS.items():
        label = f"✓ {name}" if country == code else name

        country_row.append(
            InlineKeyboardButton(
                text=label,
                callback_data=f"found:country:{code}:{status}:0",
            )
        )

    keyboard.append(country_row)

    # Фильтр по статусу.
    status_row = []

    for code, name in TENDER_STATUS_FILTERS.items():
        label = f"✓ {name}" if status == code else name

        status_row.append(
            InlineKeyboardButton(
                text=label,
                callback_data=f"found:status:{country}:{code}:0",
            )
        )

    keyboard.append(status_row)

    # Кнопки отдельных закупок.
    for tender in tenders:
        title = tender.title or "Без названия"

        if len(title) > 48:
            title = title[:45] + "..."

        keyboard.append([
            InlineKeyboardButton(
                text=f"#{tender.pk} | {title}",
                callback_data=(
                    f"tender:view:{tender.pk}:{country}:{status}:{page}"
                ),
            )
        ])

    # Переключение страниц.
    pagination = []

    if page > 0:
        pagination.append(
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=f"found:page:{country}:{status}:{page - 1}",
            )
        )

    if page + 1 < total_pages:
        pagination.append(
            InlineKeyboardButton(
                text="Вперёд ➡️",
                callback_data=f"found:page:{country}:{status}:{page + 1}",
            )
        )

    if pagination:
        keyboard.append(pagination)

    keyboard.append([
        InlineKeyboardButton(
            text="↩️ В панель управления",
            callback_data="tenders:menu",
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


async def show_tenders_list(
    message,
    country="all",
    status="all",
    page=0,
    edit=False,
):
    tenders, total, page, total_pages = await get_tenders_page(
        country,
        status,
        page,
    )

    country_name = COUNTRY_FILTERS.get(country, "Все страны")
    status_name = TENDER_STATUS_FILTERS.get(status, "Все статусы")

    text = (
        "📑 **НАЙДЕННЫЕ ЗАКУПКИ**\n\n"
        f"Страна: {country_name}\n"
        f"Статус: {status_name}\n"
        f"Всего закупок: {total}\n"
        f"Страница: {page + 1} из {total_pages}\n\n"
    )

    if not tenders:
        text += "По выбранным фильтрам закупок пока нет."
    else:
        text += "Выберите закупку для просмотра подробностей:"

    keyboard = found_tenders_keyboard(
        country,
        status,
        page,
        tenders,
        total_pages,
    )

    if edit:
        await message.edit_text(
            text,
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
    else:
        await message.answer(
            text,
            reply_markup=keyboard,
            parse_mode="Markdown",
        )


# ============================================================
# КЛАВИАТУРЫ ПОИСКОВЫХ НАПРАВЛЕНИЙ
# ============================================================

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


# ============================================================
# КЛАВИАТУРЫ РЕГИОНОВ
# ============================================================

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


# ============================================================
# УПРАВЛЕНИЕ АВТОМАТИЧЕСКИМ ПОИСКОМ
# ============================================================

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

    status = "🟢 ВКЛЮЧЁН" if enabled else "🔴 ВЫКЛЮЧЕН"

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


# ============================================================
# ОТОБРАЖЕНИЕ ПОИСКОВЫХ НАПРАВЛЕНИЙ
# ============================================================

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
            status = "🟢 Активно" if query["is_active"] else "🔴 Отключено"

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
    region.save(update_fields=["is_active"])

    return region.is_active


@sync_to_async(thread_sensitive=True)
def create_region(country, name):
    region, created = TenderRegion.objects.get_or_create(
        country=country,
        name=name,
        defaults={"is_active": True},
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

    # Первый шаг ручного поиска — выбор страны.
    elif action == "scan":
        await state.clear()

        await callback.message.edit_text(
            "🌍 ВЫБОР СТРАНЫ ДЛЯ ПОИСКА\n\n"
            "Выберите одну страну.\n"
            "Поиск будет выполняться только по выбранной стране.",
            reply_markup=scan_country_keyboard(),
        )

    # Ручной поиск только по Беларуси или только по России.
    elif action in ("scan_by", "scan_ru"):
        country = "BY" if action == "scan_by" else "RU"
        country_name = COUNTRY_NAMES[country]

        if MANUAL_SCAN_LOCK.locked():
            await callback.message.answer(
                "⏳ Сканирование уже выполняется. "
                "Дождитесь его завершения."
            )
            return

        await MANUAL_SCAN_LOCK.acquire()

        try:
            await callback.message.edit_text(
                "🔍 РУЧНОЙ ПОИСК ТЕНДЕРОВ\n\n"
                f"Выбрана страна: {country_name}\n\n"
                "Поиск запущен.\n"
                "Проверяются активные поисковые направления.\n\n"
                "Пожалуйста, дождитесь завершения..."
            )

            result = await run_manual_tender_scan(country)

            statistics = result.get("statistics", {})
            errors = result.get("errors", [])

            report = (
                "✅ СКАНИРОВАНИЕ ЗАВЕРШЕНО\n\n"
                f"Страна поиска: {country_name}\n\n"
                f"Поисковых направлений: "
                f"{statistics.get('queries', 0)}\n"
                f"Проверено ключевых слов: "
                f"{statistics.get('keywords', 0)}\n\n"
                f"🔎 Найдено уникальных закупок: "
                f"{statistics.get('found', 0)}\n"
                f"🆕 Создано новых: "
                f"{statistics.get('created', 0)}\n"
                f"🔄 Обновлено: "
                f"{statistics.get('updated', 0)}\n"
                f"⏭ Пропущено: "
                f"{statistics.get('skipped', 0)}\n"
            )

            if errors:
                report += f"\n⚠️ Ошибок: {len(errors)}\n"

                for error in errors[:5]:
                    report += f"\n• {str(error)[:400]}"

                if len(errors) > 5:
                    report += (
                        f"\n\nИ ещё ошибок: {len(errors) - 5}"
                    )

            report += (
                "\n\n📨 Уведомления о закупках "
                "не отправлялись."
            )

            await callback.message.edit_text(
                report,
                reply_markup=main_tenders_keyboard(),
            )

        except Exception as exc:
            await callback.message.answer(
                "❌ Ошибка ручного сканирования:\n\n"
                f"{str(exc)[:1500]}",
                reply_markup=main_tenders_keyboard(),
            )

        finally:
            MANUAL_SCAN_LOCK.release()

    elif action == "found":
        await state.clear()

        await show_tenders_list(
            callback.message,
            country="all",
            status="all",
            page=0,
            edit=True,
        )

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

        status = "🟢 Активно" if query["is_active"] else "🔴 Отключено"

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
        status = "включено 🟢" if result else "отключено 🔴"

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
        await state.update_data(edit_query_id=query_id)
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
            reply_markup=delete_confirmation_keyboard(query_id),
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
        await state.update_data(region_add_country=country)
        await state.set_state(TenderStates.region_add_name)

        await callback.message.answer(
            "➕ ДОБАВЛЕНИЕ РЕГИОНА\n\n"
            f"Страна: {COUNTRY_NAMES[country]}\n\n"
            "Введите название региона:",
            reply_markup=region_add_cancel_keyboard(country),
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
            await callback.message.edit_text("Регион не найден.")
            return

        await show_region_details(callback, region)

    elif action == "toggle":
        region_id = int(parts[2])
        result = await toggle_region(region_id)

        if result is None:
            await callback.message.edit_text("Регион не найден.")
            return

        region = await get_region(region_id)
        await show_region_details(callback, region)

    elif action == "delete":
        region_id = int(parts[2])
        region = await get_region(region_id)

        if not region:
            await callback.message.edit_text("Регион не найден.")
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

    await state.update_data(new_query_title=title)
    await state.set_state(TenderStates.add_broad_keywords)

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

    await state.update_data(new_query_broad_keywords=keywords)
    await state.set_state(TenderStates.add_keywords)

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

    await state.update_data(new_query_keywords=keywords)
    await state.set_state(TenderStates.add_exact_keywords)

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

    if not has_any_keywords(broad_keywords, keywords, exact_keywords):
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

    await state.update_data(edit_query_title=title)
    await state.set_state(TenderStates.edit_broad_keywords)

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

    await state.update_data(edit_broad_keywords=keywords)
    await state.set_state(TenderStates.edit_keywords)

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

    await state.update_data(edit_keywords=keywords)
    await state.set_state(TenderStates.edit_exact_keywords)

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

    if not has_any_keywords(broad_keywords, keywords, exact_keywords):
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
        region_id, created = await create_region(country, name)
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
# КОМАНДЫ УПРАВЛЕНИЯ АВТОМАТИЧЕСКИМ ПОИСКОМ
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


# ============================================================
# ФИЛЬТРЫ И НАВИГАЦИЯ СПИСКА ЗАКУПОК
# ============================================================

@router.callback_query(F.data.startswith("found:"))
async def found_tenders_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Доступ запрещён.",
            show_alert=True,
        )
        return

    parts = callback.data.split(":")

    if len(parts) != 5:
        await callback.answer(
            "Некорректный запрос.",
            show_alert=True,
        )
        return

    _, action, country, status, page_raw = parts

    if country not in COUNTRY_FILTERS:
        await callback.answer(
            "Неизвестная страна.",
            show_alert=True,
        )
        return

    if status not in TENDER_STATUS_FILTERS:
        await callback.answer(
            "Неизвестный статус.",
            show_alert=True,
        )
        return

    try:
        page = int(page_raw)
    except ValueError:
        await callback.answer(
            "Некорректная страница.",
            show_alert=True,
        )
        return

    if page < 0:
        await callback.answer(
            "Некорректная страница.",
            show_alert=True,
        )
        return

    if action not in ("country", "status", "page"):
        await callback.answer(
            "Неизвестное действие.",
            show_alert=True,
        )
        return

    await callback.answer()

    await show_tenders_list(
        callback.message,
        country=country,
        status=status,
        page=page,
        edit=True,
    )


# ============================================================
# КАРТОЧКА ЗАКУПКИ И УПРАВЛЕНИЕ СТАТУСОМ
# ============================================================

@sync_to_async(thread_sensitive=True)
def update_tender_status(tender_id, status):
    if status not in ("new", "viewed", "archived"):
        return False

    updated = Tender.objects.filter(pk=tender_id).update(
        status=status
    )

    return updated > 0


def tender_details_keyboard(tender, country, status, page):
    keyboard = []

    status_buttons = [
        InlineKeyboardButton(
            text="🆕 Новая",
            callback_data=(
                f"tender:status:{tender.pk}:new:{country}:{status}:{page}"
            ),
        ),
        InlineKeyboardButton(
            text="👁 Просмотрена",
            callback_data=(
                f"tender:status:{tender.pk}:viewed:{country}:{status}:{page}"
            ),
        ),
        InlineKeyboardButton(
            text="📦 В архив",
            callback_data=(
                f"tender:status:{tender.pk}:archived:{country}:{status}:{page}"
            ),
        ),
    ]

    keyboard.append(status_buttons)

    if tender.url:
        keyboard.append([
            InlineKeyboardButton(
                text="🔗 Открыть закупку",
                url=tender.url,
            )
        ])

    if tender.aggregator_url and tender.aggregator_url != tender.url:
        keyboard.append([
            InlineKeyboardButton(
                text="🌐 Открыть карточку агрегатора",
                url=tender.aggregator_url,
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            text="⬅️ К списку закупок",
            callback_data=f"tender:back:{country}:{status}:{page}",
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def format_tender_details(tender):
    status_name = TENDER_STATUS_NAMES.get(
        tender.status,
        tender.status,
    )

    country_name = "Не указана"

    if tender.region:
        country_name = dict(
            TenderRegion.COUNTRY_CHOICES
        ).get(tender.region.country, tender.region.country)

    lines = [
        f"📑 ЗАКУПКА №{tender.pk}",
        "",
        tender.title or "Без названия",
        "",
        f"Статус: {status_name}",
        f"Источник: {tender.source.name if tender.source else 'Не указан'}",
        f"Страна: {country_name}",
    ]

    if tender.region:
        lines.append(f"Регион: {tender.region.name}")

    if tender.buyer:
        lines.append(f"Заказчик: {tender.buyer}")

    if tender.customer_unp:
        customer_id_label = (
            "ИНН заказчика"
            if tender.region
            and tender.region.country == TenderRegion.COUNTRY_RUSSIA
            else "УНП заказчика"
        )
        lines.append(f"{customer_id_label}: {tender.customer_unp}")

    if tender.customer_address:
        lines.append(f"Адрес заказчика: {tender.customer_address}")

    if tender.delivery_place:
        lines.append(f"Место поставки: {tender.delivery_place}")

    if tender.procedure_type:
        lines.append(f"Тип процедуры: {tender.procedure_type}")

    if tender.procedure_number:
        lines.append(f"Номер процедуры: {tender.procedure_number}")

    if tender.okrb:
        lines.append(f"ОКРБ: {tender.okrb}")

    if tender.price is not None:
        price = f"{tender.price} {tender.currency or ''}".strip()
        lines.append(f"Цена: {price}")

    if tender.published_at:
        lines.append(f"Опубликовано: {tender.published_at}")

    if tender.deadline:
        lines.append(f"Срок подачи: {tender.deadline}")

    if tender.description:
        description = str(tender.description).strip()

        if len(description) > 1800:
            description = description[:1800].rstrip() + "…"

        lines.extend([
            "",
            "Описание:",
            description,
        ])

    result = "\n".join(lines)

    if len(result) > 3900:
        result = result[:3897] + "..."

    return result


@router.callback_query(F.data.startswith("tender:"))
async def tender_details_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Доступ запрещён.",
            show_alert=True,
        )
        return

    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "view":
        if len(parts) != 6:
            await callback.answer(
                "Некорректный запрос.",
                show_alert=True,
            )
            return

        _, _, tender_id, country, status, page_raw = parts

    elif action == "status":
        if len(parts) != 7:
            await callback.answer(
                "Некорректный запрос.",
                show_alert=True,
            )
            return

        _, _, tender_id, new_status, country, status, page_raw = parts

        if new_status not in ("new", "viewed", "archived"):
            await callback.answer(
                "Неизвестный статус.",
                show_alert=True,
            )
            return

    elif action == "back":
        if len(parts) != 5:
            await callback.answer(
                "Некорректный запрос.",
                show_alert=True,
            )
            return

        _, _, country, status, page_raw = parts

        if (
            country not in COUNTRY_FILTERS
            or status not in TENDER_STATUS_FILTERS
        ):
            await callback.answer(
                "Некорректный фильтр.",
                show_alert=True,
            )
            return

        try:
            page = int(page_raw)
        except ValueError:
            await callback.answer(
                "Некорректная страница.",
                show_alert=True,
            )
            return

        await callback.answer()

        await show_tenders_list(
            callback.message,
            country=country,
            status=status,
            page=page,
            edit=True,
        )
        return

    else:
        await callback.answer(
            "Неизвестное действие.",
            show_alert=True,
        )
        return

    if (
        country not in COUNTRY_FILTERS
        or status not in TENDER_STATUS_FILTERS
    ):
        await callback.answer(
            "Некорректный фильтр.",
            show_alert=True,
        )
        return

    try:
        tender_id = int(tender_id)
        page = int(page_raw)
    except ValueError:
        await callback.answer(
            "Некорректный идентификатор.",
            show_alert=True,
        )
        return

    if page < 0:
        await callback.answer(
            "Некорректная страница.",
            show_alert=True,
        )
        return

    if action == "status":
        updated = await update_tender_status(
            tender_id,
            new_status,
        )

        if not updated:
            await callback.answer(
                "Закупка не найдена.",
                show_alert=True,
            )
            return

    tender = await get_tender_details(tender_id)

    if not tender:
        await callback.answer(
            "Закупка не найдена.",
            show_alert=True,
        )
        return

    await callback.answer(
        "Статус обновлён." if action == "status" else ""
    )

    await callback.message.edit_text(
        format_tender_details(tender),
        reply_markup=tender_details_keyboard(
            tender,
            country,
            status,
            page,
        ),
    )
