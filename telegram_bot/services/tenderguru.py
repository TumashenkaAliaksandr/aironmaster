
import json
import logging
import re
import time
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from decouple import config

from telegram_bot.models import TenderSearchQuery
from telegram_bot.services.ai_tender import iter_query_keywords
from telegram_bot.services.russian_tenders import (
    normalize_text,
    save_russian_tender,
)


logger = logging.getLogger(__name__)


API_BASE = config(
    "TENDERGURU_API_BASE",
    default="https://www.tenderguru.ru/api2.3/export",
).rstrip("/")

API_KEY = config("TENDERGURU_API_KEY", default="")

REQUEST_INTERVAL = 1
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3

_last_request_at = 0.0


# ---------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------

def api_get(params=None):
    """Запрос к TenderGuru с ограничением частоты и повторами."""
    global _last_request_at

    if not API_KEY:
        raise RuntimeError(
            "Не задан TENDERGURU_API_KEY в файле .env."
        )

    params = dict(params or {})
    params["dtype"] = "json"
    params["api_code"] = API_KEY

    query_string = urlencode(params, doseq=True)
    url = f"{API_BASE}?{query_string}"

    for attempt in range(1, MAX_RETRIES + 1):
        elapsed = time.monotonic() - _last_request_at

        if elapsed < REQUEST_INTERVAL:
            time.sleep(REQUEST_INTERVAL - elapsed)

        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "Aironmaster/1.0",
            },
        )

        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                raw = response.read()

            _last_request_at = time.monotonic()

            if not raw:
                return []

            try:
                return json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RuntimeError(
                    "TenderGuru вернул некорректный JSON."
                ) from exc

        except HTTPError as exc:
            _last_request_at = time.monotonic()

            try:
                error_body = exc.read().decode(
                    "utf-8",
                    errors="replace",
                )
            except Exception:
                error_body = ""

            if exc.code == 429 and attempt < MAX_RETRIES:
                retry_after = exc.headers.get("Retry-After", "5")

                try:
                    wait_seconds = min(
                        max(int(retry_after), 1),
                        120,
                    )
                except (TypeError, ValueError):
                    wait_seconds = 5

                logger.warning(
                    "TenderGuru: превышен лимит запросов. "
                    "Повтор через %s сек.",
                    wait_seconds,
                )
                time.sleep(wait_seconds)
                continue

            if exc.code in (401, 403):
                raise RuntimeError(
                    "TenderGuru отклонил запрос. "
                    "Проверь API Code и ограничения тарифа."
                ) from exc

            raise RuntimeError(
                f"TenderGuru HTTP {exc.code}: {exc.reason}. "
                f"Ответ API: {error_body[:1500]}"
            ) from exc

        except URLError as exc:
            _last_request_at = time.monotonic()

            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)
                continue

            raise RuntimeError(
                f"TenderGuru: ошибка соединения: {exc.reason}"
            ) from exc

        except TimeoutError as exc:
            _last_request_at = time.monotonic()

            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)
                continue

            raise RuntimeError(
                "TenderGuru: превышено время ожидания ответа."
            ) from exc

    raise RuntimeError(
        "TenderGuru: исчерпаны попытки запроса."
    )


# ---------------------------------------------------------------------
# Общие функции
# ---------------------------------------------------------------------

def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _first_value(*values):
    for value in values:
        if value is None:
            continue

        if isinstance(value, str) and not value.strip():
            continue

        return value

    return None


def _clean_text(value):
    """Очищает строку и отбрасывает сообщения об ограничении тарифа."""
    if value is None:
        return None

    value = str(value).strip()

    if not value:
        return None

    normalized = normalize_text(value)

    restricted_markers = (
        "только для подписчиков",
        "информация доступна только клиентам",
        "доступно только клиентам",
        "только клиентам сайта",
    )

    if any(marker in normalized for marker in restricted_markers):
        return None

    return value


def _valid_url(value):
    """Возвращает только настоящую HTTP(S)-ссылку."""
    value = _clean_text(value)

    if not value:
        return None

    if not re.match(r"^https?://", value, flags=re.IGNORECASE):
        return None

    return value


# ---------------------------------------------------------------------
# Даты
# ---------------------------------------------------------------------

def _parse_tenderguru_date(value):
    """Преобразует дату TenderGuru в ISO-формат."""
    if not value:
        return None

    raw = str(value).strip()

    if not raw:
        return None

    formats = (
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%Y-%m-%d",
    )

    for date_format in formats:
        try:
            return datetime.strptime(
                raw,
                date_format,
            ).isoformat()
        except ValueError:
            continue

    return raw


# ---------------------------------------------------------------------
# Извлечение полей TenderGuru
# ---------------------------------------------------------------------

def _extract_law(item):
    value = _first_value(
        item.get("Fz"),
        item.get("fz"),
        item.get("Law"),
        item.get("law"),
    )

    if value:
        match = re.search(r"(223|44)", str(value))

        if match:
            return match.group(1)

    return None


def _extract_number(item):
    return _first_value(
        item.get("ID"),
        item.get("Id"),
        item.get("id"),
        item.get("PurchaseNumber"),
        item.get("purchaseNumber"),
        item.get("RegNumber"),
        item.get("regNumber"),
        item.get("TenderNumber"),
        item.get("TenderNumOuter"),
    )


def _extract_title(item):
    return _clean_text(_first_value(
        item.get("TenderName"),
        item.get("tenderName"),
        item.get("PurchaseName"),
        item.get("purchaseName"),
        item.get("ObjectInfo"),
        item.get("objectInfo"),
        item.get("Title"),
        item.get("title"),
        item.get("Name"),
        item.get("name"),
    ))


def _extract_region(item):
    return _clean_text(_first_value(
        item.get("Region"),
        item.get("region"),
        item.get("RegionName"),
        item.get("regionName"),
        item.get("RegionText"),
        item.get("regionText"),
    ))


def _extract_price(item):
    return _first_value(
        item.get("Price"),
        item.get("price"),
        item.get("MaxPrice"),
        item.get("maxPrice"),
        item.get("InitialPrice"),
        item.get("initialPrice"),
        item.get("Sum"),
        item.get("sum"),
    )


def _extract_buyer(item):
    return _clean_text(_first_value(
        item.get("Customer"),
        item.get("customer"),
        item.get("CustomerName"),
        item.get("customerName"),
        item.get("Buyer"),
        item.get("buyer"),
    ))


def _extract_inn(item):
    return _clean_text(_first_value(
        item.get("INN"),
        item.get("Inn"),
        item.get("inn"),
        item.get("CustomerINN"),
        item.get("customerINN"),
    ))


def _extract_address(item):
    return _clean_text(_first_value(
        item.get("CustomerAddress"),
        item.get("customerAddress"),
        item.get("Address"),
        item.get("address"),
    ))


def _extract_published_at(item):
    return _parse_tenderguru_date(_first_value(
        item.get("Date"),
        item.get("date"),
        item.get("Published"),
        item.get("published"),
        item.get("PublishDate"),
        item.get("publishDate"),
        item.get("DatePublished"),
    ))


def _extract_deadline(item):
    return _parse_tenderguru_date(_first_value(
        item.get("EndTime"),
        item.get("endTime"),
        item.get("EndDate"),
        item.get("endDate"),
        item.get("Deadline"),
        item.get("deadline"),
        item.get("DateEnd"),
    ))


def _extract_delivery_place(item):
    return _clean_text(_first_value(
        item.get("DeliveryPlace"),
        item.get("deliveryPlace"),
        item.get("Place"),
        item.get("place"),
    ))



def _extract_description(item):
    value = _first_value(
        item.get("Description"),
        item.get("description"),
        item.get("ObjectInfo"),
        item.get("objectInfo"),
    )

    value = _clean_text(value)

    if value:
        return re.sub(
            r"\[/?B\]",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()

    fragments = item.get("searchFragmentXML")

    if isinstance(fragments, dict):
        fragments = fragments.get("fragment")

    if isinstance(fragments, list):
        values = []

        for fragment in fragments:
            fragment = _clean_text(fragment)

            if fragment:
                fragment = re.sub(
                    r"\[/?B\]",
                    "",
                    fragment,
                    flags=re.IGNORECASE,
                )
                fragment = re.sub(
                    r"</?B>",
                    "",
                    fragment,
                    flags=re.IGNORECASE,
                )
                values.append(fragment.strip())

        if values:
            return "\n".join(dict.fromkeys(values))

    return None


# ---------------------------------------------------------------------
# Нормализация закупки
# ---------------------------------------------------------------------

def _normalize_purchase(item, law):
    """Приводит запись TenderGuru к общей структуре."""
    item = _as_dict(item)

    number = _extract_number(item)
    title = _extract_title(item)

    # TenderLink на бесплатном тарифе может содержать
    # сообщение об ограничении доступа, а не ссылку.
    official_url = _valid_url(_first_value(
        item.get("TenderLink"),
        item.get("tenderLink"),
        item.get("PurchaseLink"),
        item.get("purchaseLink"),
    ))

    # Реальная ссылка на карточку TenderGuru.
    aggregator_url = _valid_url(_first_value(
        item.get("TenderLinkInner"),
        item.get("tenderLinkInner"),
        item.get("Link"),
        item.get("link"),
    ))

    return {
        "external_id": str(number or ""),
        "title": title,
        "url": official_url or "",
        "aggregator_url": aggregator_url or "",
        "buyer": _extract_buyer(item),
        "inn": _extract_inn(item),
        "address": _extract_address(item),
        "region": _extract_region(item),
        "description": _extract_description(item),
        "price": _extract_price(item),
        "currency": "RUB",
        "deadline": _extract_deadline(item),
        "published_at": _extract_published_at(item),
        "delivery_place": _extract_delivery_place(item),
        "okrb": "",
        "procedure_type": f"{law}-ФЗ",
        "procedure_number": str(number or ""),
    }


# ---------------------------------------------------------------------
# Разбор ответа API
# ---------------------------------------------------------------------

def _extract_items(response):
    """
    Извлекает закупки из ответа TenderGuru.

    Фактический ответ API:
    [
        {"Total": "360"},
        {"ID": "...", "TenderName": "..."},
        ...
    ]

    Первый элемент содержит общее количество,
    а не закупку.
    """
    if isinstance(response, list):
        return [
            item
            for item in response
            if isinstance(item, dict)
            and not (
                "Total" in item
                and len(item) == 1
            )
        ]

    if not isinstance(response, dict):
        return []

    for key in (
        "data",
        "items",
        "purchases",
        "results",
        "tenders",
    ):
        value = response.get(key)

        if isinstance(value, list):
            return _extract_items(value)

        if isinstance(value, dict):
            nested = _extract_items(value)

            if nested:
                return nested

    return []


def _extract_total(response):
    """Получает общее число найденных закупок."""
    if isinstance(response, list):
        for item in response:
            if isinstance(item, dict) and "Total" in item:
                try:
                    return int(item["Total"])
                except (TypeError, ValueError):
                    return 0

    if isinstance(response, dict):
        value = response.get("Total", response.get("total"))

        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    return 0


# ---------------------------------------------------------------------
# Поиск
# ---------------------------------------------------------------------

def search_purchases(keyword, law):
    """Ищет закупки по ключевому слову и закону."""
    if law not in ("44", "223"):
        raise ValueError(
            f"Неподдерживаемый закон: {law}"
        )

    response = api_get({
        "kwords": keyword,
        "f": law,
    })

    if isinstance(response, dict):
        access = normalize_text(response.get("access"))

        if access in (
            "denied",
            "forbidden",
            "access denied",
        ):
            return []

        error = response.get("error")

        if error:
            raise RuntimeError(str(error))

    return _extract_items(response)


# ---------------------------------------------------------------------
# Сканирование российских закупок
# ---------------------------------------------------------------------

def scan_russian_tenders():
    """Сканирует TenderGuru по активным направлениям."""
    statistics = {
        "queries": 0,
        "keywords": 0,
        "found": 0,
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "44_fz": 0,
        "223_fz": 0,
        "errors": 0,
        "error_details": [],
    }

    seen = set()

    search_queries = TenderSearchQuery.objects.filter(
        is_active=True,
    )

    for search_query in search_queries:
        for group_name, keyword in iter_query_keywords(search_query):
            statistics["queries"] += 1
            statistics["keywords"] += 1

            for law in ("44", "223"):
                try:
                    items = search_purchases(keyword, law)

                except Exception as exc:
                    statistics["errors"] += 1
                    statistics["error_details"].append(
                        f"{law}-ФЗ, «{keyword}»: {exc}"
                    )
                    logger.exception(
                        "TenderGuru: ошибка поиска %s-ФЗ, %s",
                        law,
                        keyword,
                    )
                    continue

                for item in items:
                    if not isinstance(item, dict):
                        continue

                    item_law = _extract_law(item)

                    if item_law and item_law != law:
                        continue

                    normalized = _normalize_purchase(item, law)
                    number = normalized["external_id"]

                    if not number or not normalized["title"]:
                        statistics["skipped"] += 1
                        continue

                    identity = f"{law}:{number}"

                    if identity in seen:
                        continue

                    seen.add(identity)
                    statistics["found"] += 1

                    if law == "44":
                        source_code = "tenderguru_44"
                        source_name = "TenderGuru 44-ФЗ"
                        statistics["44_fz"] += 1
                    else:
                        source_code = "tenderguru_223"
                        source_name = "TenderGuru 223-ФЗ"
                        statistics["223_fz"] += 1

                    try:
                        result = save_russian_tender(
                            normalized,
                            search_query=search_query,
                            source_code=source_code,
                            source_name=source_name,
                            source_base_url=API_BASE,
                        )

                        if result in ("created", "updated"):
                            statistics[result] += 1
                        else:
                            statistics["skipped"] += 1

                    except Exception as exc:
                        statistics["errors"] += 1
                        statistics["error_details"].append(
                            f"{law}-ФЗ, закупка {number}: {exc}"
                        )
                        logger.exception(
                            "TenderGuru: ошибка сохранения закупки %s",
                            number,
                        )

    return statistics
