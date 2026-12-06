import json
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
import re
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from telegram_bot.models import (
    Tender,
    TenderRegion,
    TenderSearchQuery,
    TenderSource,
)


API_BASE = "https://ai-tender.by/api/public"
MINSK_TZ = ZoneInfo("Europe/Minsk")

REQUEST_TIMEOUT = 30
PAGE_LIMIT = 100
MAX_PAGES_PER_KEYWORD = 5


# ============================================================
# API AI-TENDER
# ============================================================

def api_get(endpoint, params=None):
    """Получение JSON от публичного API AI-TENDER."""

    url = f"{API_BASE}/{endpoint}"

    if params:
        url = f"{url}?{urlencode(params)}"

    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "AironmasterTenderBot/1.0",
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            data = response.read().decode("utf-8")

        result = json.loads(data)

    except HTTPError as exc:
        raise RuntimeError(
            f"AI-TENDER вернул HTTP {exc.code}: {exc.reason}"
        ) from exc

    except URLError as exc:
        raise RuntimeError(
            f"Ошибка подключения к AI-TENDER: {exc.reason}"
        ) from exc

    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "AI-TENDER вернул некорректный JSON."
        ) from exc

    if not isinstance(result, dict):
        raise RuntimeError(
            "Неожиданный формат ответа AI-TENDER."
        )

    return result


def search_tenders(keyword):
    """Поиск закупок по одному ключевому слову или фразе."""

    cursor = None
    used_cursors = set()

    for page in range(MAX_PAGES_PER_KEYWORD):
        params = {
            "q": keyword,
            "limit": PAGE_LIMIT,
        }

        if cursor:
            if cursor in used_cursors:
                break

            used_cursors.add(cursor)
            params["cursor"] = cursor

        response = api_get("search.php", params)

        items = response.get("items", [])

        if not isinstance(items, list):
            raise RuntimeError(
                "AI-TENDER вернул некорректный список закупок."
            )

        for item in items:
            if isinstance(item, dict):
                yield item

        cursor = response.get("next")

        if not cursor:
            break


def get_tender_details(item):
    """
    Получает полную карточку закупки через API AI-TENDER.
    Объединяет подробности с результатом поиска.
    """

    tender_id = item.get("id")

    if not tender_id:
        return item

    response = api_get(
        "tender.php",
        {"id": tender_id},
    )

    details = response.get("tender")

    if not isinstance(details, dict):
        raise RuntimeError(
            f"AI-TENDER не вернул подробную карточку: {tender_id}"
        )

    merged = dict(item)

    for key, value in details.items():
        if isinstance(value, dict):
            existing = merged.get(key)

            if isinstance(existing, dict):
                merged[key] = {
                    **existing,
                    **{
                        nested_key: nested_value
                        for nested_key, nested_value in value.items()
                        if nested_value not in (None, "")
                    },
                }
            else:
                merged[key] = value

        elif value not in (None, ""):
            merged[key] = value

    return merged



# ============================================================
# НОРМАЛИЗАЦИЯ И ПРОВЕРКА КЛЮЧЕВЫХ СЛОВ
# ============================================================

def normalize_text(value):
    """
    Приводит текст к единому виду:
    - нижний регистр;
    - ё заменяется на е;
    - лишние пробелы удаляются.
    """
    return " ".join(
        str(value or "")
        .casefold()
        .replace("ё", "е")
        .split()
    )


def make_searchable_text(item):
    """
    Собирает текст закупки, по которому проверяется
    наличие поискового ключа.
    """

    customer = item.get("customer") or {}
    deadline = item.get("deadline") or {}
    price = item.get("price") or {}
    procedure = item.get("procedure") or {}

    values = [
        item.get("title"),
        item.get("description"),
        item.get("delivery_place"),
        item.get("region"),
        item.get("okrb"),
        customer.get("name"),
        procedure.get("type"),
        procedure.get("number"),
        deadline.get("text"),
        price.get("text"),
    ]

    return normalize_text(" ".join(
        str(value)
        for value in values
        if value
    ))


def keyword_matches_item(keyword, item, exact=False):
    """
    Для широких и узких ключей доверяем результату поиска AI-TENDER.
    Для точных фраз дополнительно проверяем буквальное совпадение
    в доступном тексте закупки.
    """

    normalized_keyword = normalize_text(keyword)

    if not normalized_keyword:
        return False

    # AI-TENDER уже выполнил поиск по этому ключу.
    if not exact:
        return True

    searchable_text = make_searchable_text(item)

    return normalized_keyword in searchable_text


def get_query_keyword_groups(search_query):
    """
    Возвращает три группы ключей направления.

    Старый get_keywords() продолжает работать
    как список узких ключей.
    """
    return {
        "broad": search_query.get_broad_keywords(),
        "narrow": search_query.get_keywords(),
        "exact": search_query.get_exact_keywords(),
    }


# ============================================================
# РЕГИОНЫ
# ============================================================

def normalize_region_name(value):
    return normalize_text(value)



def get_tender_region(region_name):
    """
    Определяет регион закупки по названию региона
    или адресу заказчика.

    Минск и Минская область определяются отдельно.
    """

    if not region_name:
        return None

    normalized = normalize_region_name(region_name)

    regions = {
        normalize_region_name(region.name): region
        for region in TenderRegion.objects.filter(
            country=TenderRegion.COUNTRY_BELARUS
        )
    }

    # Сначала проверяем точное совпадение.
    if normalized in regions:
        return regions[normalized]

    # Если API передало адрес целиком,
    # ищем в нём название области.
    oblast_names = (
        "Брестская область",
        "Витебская область",
        "Гомельская область",
        "Гродненская область",
        "Минская область",
        "Могилёвская область",
    )

    for name in oblast_names:
        normalized_name = normalize_region_name(name)

        if normalized_name in normalized:
            return regions.get(normalized_name)

    # Минск — отдельный регион в нашем справочнике.
    if (
        "г. минск" in normalized
        or "город минск" in normalized
        or normalized == "минск"
    ):
        return regions.get("минск")

    # Если указана область через город,
    # определяем соответствующую область.
    city_to_region = {
        "брест": "Брестская область",
        "витебск": "Витебская область",
        "гомель": "Гомельская область",
        "гродно": "Гродненская область",
        "могилев": "Могилёвская область",
    }

    for city, region_name in city_to_region.items():
        if city in normalized:
            return regions.get(normalize_region_name(region_name))

    return None


# ============================================================
# ДАТЫ И ЦЕНЫ
# ============================================================

def parse_datetime(date_value, time_value=None):
    """Преобразует дату площадки в aware datetime Минска."""

    if not date_value:
        return None

    try:
        parsed_date = datetime.strptime(
            str(date_value)[:10],
            "%Y-%m-%d",
        ).date()

        if time_value:
            parsed_time = datetime.strptime(
                str(time_value)[:5],
                "%H:%M",
            ).time()
        else:
            # Если площадка не указала время,
            # считаем срок действующим до конца дня.
            parsed_time = time(23, 59, 59)

        result = datetime.combine(
            parsed_date,
            parsed_time,
        )

        return timezone.make_aware(result, MINSK_TZ)

    except (ValueError, TypeError):
        return None


def parse_price(value):
    if value is None:
        return None

    try:
        normalized = (
            str(value)
            .replace(" ", "")
            .replace("\u00a0", "")
            .replace(",", ".")
        )

        return Decimal(normalized)

    except (InvalidOperation, ValueError):
        return None


# ============================================================
# ИСТОЧНИКИ ЗАКУПОК
# ============================================================

def get_source(item):
    """Определяет реальную площадку-первоисточник."""

    source_data = item.get("source") or {}

    code = str(
        source_data.get("code") or "ai_tender"
    ).strip().lower()

    name = str(
        source_data.get("name") or "AI-TENDER"
    ).strip()

    source_url = source_data.get("url") or ""

    if source_url:
        parsed = urlsplit(source_url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
    else:
        base_url = "https://ai-tender.by"

    source, _ = TenderSource.objects.get_or_create(
        code=code,
        defaults={
            "name": name,
            "base_url": base_url,
            "is_active": True,
        },
    )

    return source


# ============================================================
# ОПИСАНИЕ ЗАКУПКИ
# ============================================================
def parse_customer_data(customer):
    """
    Разделяет название организации, адрес и УНП.
    """

    name = str(customer.get("name") or "").strip()

    unp = str(customer.get("unp") or "").strip()

    address = str(
        customer.get("address")
        or customer.get("location")
        or ""
    ).strip()

    # Всегда проверяем окончание названия на УНП.
    unp_match = re.search(r"(?<!\d)(\d{9})\s*$", name)

    if unp_match:
        if not unp:
            unp = unp_match.group(1)

        name = name[:unp_match.start()].strip()

    # Извлекаем адрес, если он объединён с названием организации.
    if not address:
        address_match = re.search(
            r"\bРеспублика Беларусь\s*,",
            name,
            flags=re.IGNORECASE,
        )

        if address_match:
            address = name[address_match.start():].strip()
            name = name[:address_match.start()].strip()

    return name.strip(" ,;"), address, unp



def make_description(
    item,
    customer_address="",
    customer_unp="",
):
    """Возвращает только исходное описание закупки."""

    original_description = item.get("description")

    if not original_description:
        return ""

    return str(original_description).strip()

# ============================================================
# ИДЕНТИФИКАЦИЯ И ДЕДУПЛИКАЦИЯ
# ============================================================

def get_tender_identity(item):
    """
    Формирует стабильный идентификатор закупки
    для устранения повторов в рамках одного сканирования.
    """

    tender_id = item.get("id")
    source_data = item.get("source") or {}

    source_code = str(
        source_data.get("code") or "ai_tender"
    ).strip().lower()

    if tender_id:
        return f"{source_code}:{tender_id}"

    source_url = source_data.get("url") or item.get("url")

    if source_url:
        return str(source_url).strip()

    return None


# ============================================================
# СОХРАНЕНИЕ ЗАКУПКИ
# ============================================================


def save_tender(item, search_query):
    """Сохраняет закупку и связывает её с направлением поиска."""

    tender_id = item.get("id")
    title = str(item.get("title") or "").strip()

    if not title:
        return "skipped"

    if len(title) > 1000:
        title = title[:1000]

    source_data = item.get("source") or {}

    # Прямая ссылка на площадку-первоисточник.
    tender_url = source_data.get("url") or ""

    if tender_url:
        tender_url = str(tender_url).strip()

    if tender_url and len(tender_url) > 1000:
        tender_url = None

    # Ссылка на карточку AI-TENDER.
    aggregator_url = str(item.get("url") or "").strip()

    if len(aggregator_url) > 1000:
        aggregator_url = ""

    external_id = str(tender_id) if tender_id else None

    if not external_id and not tender_url:
        return "skipped"

    customer = item.get("customer") or {}

    buyer, customer_address, customer_unp = parse_customer_data(
        customer
    )

    buyer = buyer[:500]

    region = get_tender_region(
        item.get("region") or customer.get("name")
    )

    deadline_data = item.get("deadline") or {}
    price_data = item.get("price") or {}
    procedure = item.get("procedure") or {}

    deadline = parse_datetime(
        deadline_data.get("date"),
        deadline_data.get("time"),
    )

    published_at = parse_datetime(
        item.get("published"),
    )

    price = parse_price(price_data.get("amount"))
    currency = str(price_data.get("currency") or "")[:10]

    description = make_description(
        item,
        customer_address=customer_address,
        customer_unp=customer_unp,
    )

    tender_fields = {
        "title": title,
        "buyer": buyer,
        "region": region,
        "description": description,
        "price": price,
        "currency": currency,
        "deadline": deadline,
        "published_at": published_at,
        "customer_unp": customer_unp,
        "customer_address": customer_address,
        "delivery_place": str(
            item.get("delivery_place") or ""
        ).strip(),
        "okrb": str(item.get("okrb") or "").strip()[:50],
        "procedure_type": str(
            procedure.get("type") or ""
        ).strip()[:200],
        "procedure_number": str(
            procedure.get("number") or ""
        ).strip()[:100],
        "aggregator_url": aggregator_url,
    }

    source = get_source(item)

    lookup = Q()

    if external_id:
        lookup |= Q(
            source=source,
            external_id=external_id,
        )

    if tender_url:
        lookup |= Q(url=tender_url)

    with transaction.atomic():
        tender = (
            Tender.objects.select_for_update()
            .filter(lookup)
            .first()
        )

        created = tender is None

        if created:
            try:
                with transaction.atomic():
                    tender = Tender.objects.create(
                        source=source,
                        external_id=external_id,
                        url=tender_url or None,
                        **tender_fields,
                    )

            except IntegrityError:
                tender = None

                if external_id:
                    tender = Tender.objects.filter(
                        source=source,
                        external_id=external_id,
                    ).first()

                if tender is None and tender_url:
                    tender = Tender.objects.filter(
                        url=tender_url
                    ).first()

                if tender is None:
                    raise

                created = False



        else:

            # Не затираем ранее полученные данные пустыми значениями.

            fields_to_update = []

            preserve_if_empty = {

                "buyer",

                "customer_unp",

                "customer_address",

                "delivery_place",

                "okrb",

                "procedure_type",

                "procedure_number",

                "aggregator_url",

                "description",

            }

            for field, value in tender_fields.items():

                current_value = getattr(tender, field)

                if (

                        field in preserve_if_empty

                        and (

                        value is None

                        or value == ""

                        or value == {}

                )

                        and current_value

                ):
                    continue

                if current_value != value:
                    setattr(tender, field, value)

                    fields_to_update.append(field)

            if fields_to_update:
                tender.save(

                    update_fields=[

                        *fields_to_update,

                        "updated_at",

                    ]

                )

        if search_query:
            tender.search_queries.add(search_query)

    return "created" if created else "updated"


# ============================================================
# ПОДГОТОВКА КЛЮЧЕЙ ДЛЯ ПОИСКА
# ============================================================

def iter_query_keywords(search_query):
    """
    Последовательно отдаёт ключи трёх групп.

    Повторяющиеся ключи между группами одного направления
    запускаются только один раз.
    """

    groups = get_query_keyword_groups(search_query)

    seen = set()

    for group_name in ("broad", "narrow", "exact"):
        for keyword in groups[group_name]:
            normalized = normalize_text(keyword)

            if not normalized or normalized in seen:
                continue

            seen.add(normalized)

            yield group_name, keyword


# ============================================================
# ОСНОВНОЙ СКАНЕР
# ============================================================

def scan_active_tenders():
    """Запускает поиск по всем активным направлениям."""

    queries = TenderSearchQuery.objects.filter(
        is_active=True
    ).order_by("id")

    statistics = {
        "queries": 0,
        "keywords": 0,
        "broad_keywords": 0,
        "narrow_keywords": 0,
        "exact_keywords": 0,
        "found": 0,
        "created": 0,
        "updated": 0,
        "skipped": 0,
    }

    errors = []

    # Кеш подробных карточек.
    # Каждая закупка запрашивается через API только один раз за запуск.
    details_cache = {}

    # Хранит уникальные закупки, найденные за весь запуск.
    seen_tenders = set()

    # Не позволяет учитывать создание/обновление одной
    # закупки несколько раз в статистике одного запуска.
    counted_tenders = set()

    for search_query in queries:
        statistics["queries"] += 1

        # В рамках одного направления собираем закупки
        # из всех ключей, чтобы не сохранять один тендер
        # повторно при совпадении нескольких ключей.
        query_items = {}

        for group_name, keyword in iter_query_keywords(search_query):
            statistics["keywords"] += 1

            group_stat_name = {
                "broad": "broad_keywords",
                "narrow": "narrow_keywords",
                "exact": "exact_keywords",
            }[group_name]

            statistics[group_stat_name] += 1

            try:
                for item in search_tenders(keyword):
                    if not keyword_matches_item(
                            keyword,
                            item,
                            exact=(group_name == "exact"),
                    ):
                        continue

                    identity = get_tender_identity(item)

                    if not identity:
                        statistics["skipped"] += 1
                        continue

                    query_items[identity] = item

                    if identity not in seen_tenders:
                        seen_tenders.add(identity)
                        statistics["found"] += 1

            except Exception as exc:
                errors.append(
                    f"{group_name} / {keyword}: "
                    f"ошибка поиска: {exc}"
                )

        # Сохраняем каждую закупку один раз для данного
        # направления. Если она найдена другим направлением,
        # к уже существующей записи добавится новая связь.
        for identity, item in query_items.items():
            try:
                # Получаем подробную карточку только один раз
                # за весь запуск сканера.
                if identity not in details_cache:
                    try:
                        details_cache[identity] = get_tender_details(item)

                    except Exception as exc:
                        # Если подробная карточка недоступна,
                        # сохраняем закупку по данным поиска.
                        details_cache[identity] = item

                        errors.append(
                            f"Не удалось получить подробности закупки "
                            f"'{item.get('title', '')}': {exc}"
                        )

                detailed_item = details_cache[identity]

                result = save_tender(
                    detailed_item,
                    search_query,
                )

                if identity not in counted_tenders:
                    if result in ("created", "updated", "skipped"):
                        statistics[result] += 1
                        counted_tenders.add(identity)

            except Exception as exc:
                errors.append(
                    f"Ошибка сохранения закупки "
                    f"'{item.get('title', '')}': {exc}"
                )

    return {
        "statistics": statistics,
        "errors": errors,
    }
