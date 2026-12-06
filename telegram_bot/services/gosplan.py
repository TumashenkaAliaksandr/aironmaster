
import json
import logging
import time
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
    "GOSPLAN_API_BASE",
    default="https://v2test.gosplan.info",
).rstrip("/")

API_KEY = config("GOSPLAN_API_KEY", default="")

# Имя параметра поиска можно изменить в .env, если схема API
# конкретного сервера использует другое название.
SEARCH_PARAM = config("GOSPLAN_SEARCH_PARAM", default="object_info")

REQUEST_INTERVAL = 6.2
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
PAGE_LIMIT = 100

_last_request_at = 0.0


# ---------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------

def api_get(endpoint, params=None):
    """GET-запрос к GosPlan с ограничением частоты и повторами."""
    global _last_request_at

    params = dict(params or {})

    if API_KEY:
        params["api_key"] = API_KEY

    query_string = urlencode(params, doseq=True)
    url = f"{API_BASE}/{endpoint.lstrip('/')}"

    if query_string:
        url = f"{url}?{query_string}"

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
                return {}

            try:
                return json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RuntimeError(
                    "GosPlan вернул некорректный JSON."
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
                retry_after = exc.headers.get("Retry-After", "60")

                try:
                    wait_seconds = min(
                        max(int(retry_after), 1),
                        120,
                    )
                except (TypeError, ValueError):
                    wait_seconds = 60

                logger.warning(
                    "GosPlan: превышен лимит запросов. "
                    "Повтор через %s сек.",
                    wait_seconds,
                )
                time.sleep(wait_seconds)
                continue

            raise RuntimeError(
                f"GosPlan HTTP {exc.code}: {exc.reason}. "
                f"Ответ API: {error_body[:2000]}"
            ) from exc

        except URLError as exc:
            _last_request_at = time.monotonic()

            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)
                continue

            raise RuntimeError(
                f"GosPlan: ошибка соединения: {exc.reason}"
            ) from exc

        except TimeoutError as exc:
            _last_request_at = time.monotonic()

            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)
                continue

            raise RuntimeError(
                "GosPlan: превышено время ожидания ответа."
            ) from exc

    raise RuntimeError("GosPlan: исчерпаны попытки запроса.")


# ---------------------------------------------------------------------
# Общие вспомогательные функции
# ---------------------------------------------------------------------

def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _as_list(value):
    if isinstance(value, list):
        return value

    if isinstance(value, dict):
        return [value]

    return []


def _first_value(*values):
    for value in values:
        if value is None:
            continue

        if isinstance(value, str) and not value.strip():
            continue

        return value

    return None


def _nested(data, *keys):
    current = data

    for key in keys:
        if not isinstance(current, dict):
            return {}

        current = current.get(key)

    return _as_dict(current)


def _merge_dicts(original, additional):
    """Объединяет данные, не затирая заполненные значения пустыми."""
    result = dict(original or {})

    for key, value in (additional or {}).items():
        if isinstance(value, dict):
            previous = result.get(key)

            if isinstance(previous, dict):
                result[key] = _merge_dicts(previous, value)
            elif value:
                result[key] = value

        elif value is not None and value != "":
            result[key] = value

    return result


def _extract_items(response):
    """Извлекает список закупок из ответа API."""
    if isinstance(response, list):
        return [
            item for item in response
            if isinstance(item, dict)
        ]

    if not isinstance(response, dict):
        return []

    for key in (
        "data",
        "items",
        "purchases",
        "results",
        "content",
    ):
        value = response.get(key)

        if isinstance(value, list):
            return [
                item for item in value
                if isinstance(item, dict)
            ]

        if isinstance(value, dict):
            nested = _extract_items(value)

            if nested:
                return nested

    return []


def _get_purchase_number(item):
    return _first_value(
        item.get("purchase_number"),
        item.get("purchaseNumber"),
        item.get("regNumber"),
        item.get("noticeInfoId"),
        item.get("number"),
        item.get("id"),
    )


def _get_title(item):
    return _first_value(
        item.get("title"),
        item.get("purchase_name"),
        item.get("objectInfo"),
        item.get("object_info"),
        item.get("subject"),
        item.get("name"),
    )


# ---------------------------------------------------------------------
# Заказчик 44-ФЗ
# ---------------------------------------------------------------------

def _extract_44_customer(data):
    responsible = _nested(
        data,
        "purchaseResponsibleInfo",
        "responsibleOrgInfo",
    )

    return {
        "buyer": _first_value(
            responsible.get("fullName"),
            responsible.get("shortName"),
            responsible.get("name"),
        ),
        "inn": _first_value(
            responsible.get("INN"),
            responsible.get("inn"),
        ),
        "address": _first_value(
            responsible.get("postAddress"),
            responsible.get("factAddress"),
        ),
    }


# ---------------------------------------------------------------------
# Заказчик 223-ФЗ
# ---------------------------------------------------------------------

def _extract_223_customer(data):
    documents = _as_list(data.get("docs"))
    source = {}

    if documents:
        source = _nested(documents[0], "source")

    customer = _nested(source, "customer", "mainInfo")
    placer = _nested(source, "placer", "mainInfo")

    return {
        "buyer": _first_value(
            customer.get("fullName"),
            customer.get("shortName"),
            placer.get("fullName"),
            placer.get("shortName"),
        ),
        "inn": _first_value(
            customer.get("inn"),
            placer.get("inn"),
        ),
        "address": _first_value(
            customer.get("legalAddress"),
            customer.get("postalAddress"),
            placer.get("legalAddress"),
            placer.get("postalAddress"),
        ),
        "region": _first_value(
            customer.get("region"),
            placer.get("region"),
        ),
    }


# ---------------------------------------------------------------------
# Регион и место поставки
# ---------------------------------------------------------------------

def _extract_44_region(data):
    candidates = []

    for key in (
        "regionName",
        "region_name",
        "regionFullName",
    ):
        value = data.get(key)

        if isinstance(value, str):
            candidates.append(value)

    responsible = _nested(
        data,
        "purchaseResponsibleInfo",
        "responsibleOrgInfo",
    )

    for key in ("region", "regionName", "region_name"):
        value = responsible.get(key)

        if isinstance(value, str):
            candidates.append(value)

    delivery = _nested(data, "deliveryPlacesInfo")

    for place in _as_list(delivery.get("deliveryPlace")):
        place = _as_dict(place)
        gar = _nested(place, "GARAddress")

        for key in (
            "region",
            "regionName",
            "region_name",
            "regionFullName",
        ):
            value = gar.get(key)

            if isinstance(value, str):
                candidates.append(value)

    for candidate in candidates:
        if normalize_text(candidate):
            return candidate

    return None


def _extract_delivery_place(data):
    delivery = _nested(data, "deliveryPlacesInfo")
    places = []

    for place in _as_list(delivery.get("deliveryPlace")):
        place = _as_dict(place)
        gar = _nested(place, "GARAddress")

        value = _first_value(
            gar.get("fullAddress"),
            gar.get("address"),
            gar.get("addressString"),
            place.get("address"),
            place.get("name"),
        )

        if value:
            places.append(str(value).strip())

    return "; ".join(dict.fromkeys(places))


def _extract_223_delivery(data):
    lots = _nested(data, "lots")
    places = []

    for lot in _as_list(lots.get("lot")):
        lot_data = _nested(lot, "lotData")
        value = lot_data.get("deliveryPlace")

        if value:
            places.append(str(value).strip())

    return "; ".join(dict.fromkeys(places))


# ---------------------------------------------------------------------
# Цена
# ---------------------------------------------------------------------

def _extract_44_price(data):
    objects = _nested(data, "purchaseObjectsInfo")
    candidates = []

    for item in _as_list(objects.get("purchaseObject")):
        item = _as_dict(item)

        candidates.extend([
            item.get("price"),
            item.get("sum"),
            item.get("maxPrice"),
        ])

    return _first_value(
        data.get("max_price"),
        data.get("maxPrice"),
        data.get("initialPrice"),
        data.get("initialSum"),
        *candidates,
    )


def _extract_223_price(data):
    candidates = [
        data.get("max_price"),
        data.get("maxPrice"),
        data.get("initialSum"),
    ]

    lots = _nested(data, "lots")

    for lot in _as_list(lots.get("lot")):
        lot_data = _nested(lot, "lotData")

        candidates.extend([
            lot_data.get("initialSum"),
            lot_data.get("maxPrice"),
            lot_data.get("price"),
        ])

    return _first_value(*candidates)


# ---------------------------------------------------------------------
# Даты
# ---------------------------------------------------------------------

def _extract_44_dates(data):
    notification = _nested(data, "notificationInfo")
    procedure = _nested(notification, "procedureInfo")
    collecting = _nested(procedure, "collectingInfo")

    return {
        "published_at": _first_value(
            data.get("published_at"),
            data.get("publishDate"),
            data.get("publishedDate"),
        ),
        "deadline": _first_value(
            collecting.get("endDT"),
            collecting.get("endDate"),
            data.get("deadline"),
        ),
    }


def _extract_223_dates(data):
    notification = _nested(data, "notificationInfo")
    procedure = _nested(notification, "procedureInfo")
    delivery = _nested(procedure, "documentationDelivery")

    return {
        "published_at": _first_value(
            data.get("published_at"),
            data.get("publishDate"),
            data.get("publishedDate"),
        ),
        "deadline": _first_value(
            delivery.get("endDate"),
            delivery.get("endDT"),
            data.get("deadline"),
        ),
    }


# ---------------------------------------------------------------------
# Ссылки на закупки
# ---------------------------------------------------------------------

def _extract_44_url(data):
    for document in _as_list(data.get("docs")):
        source = _nested(document, "source")

        value = _first_value(
            _nested(source, "commonInfo").get("href"),
            source.get("url"),
            source.get("href"),
        )

        if value:
            return value

    return _first_value(
        data.get("url"),
        data.get("href"),
    )


def _extract_223_url(data):
    for document in _as_list(data.get("docs")):
        source = _nested(document, "source")

        value = _first_value(
            source.get("urlEIS"),
            source.get("url"),
            source.get("href"),
        )

        if value:
            return value

    return _first_value(
        data.get("url"),
        data.get("href"),
    )


# ---------------------------------------------------------------------
# Описание закупок
# ---------------------------------------------------------------------

def _extract_44_description(data):
    values = []

    for key in (
        "purchaseObjectInfo",
        "objectInfo",
        "purchaseObject",
        "description",
        "name",
    ):
        value = data.get(key)

        if isinstance(value, str) and value.strip():
            values.append(value.strip())

    objects = _nested(data, "purchaseObjectsInfo")

    for item in _as_list(objects.get("purchaseObject")):
        item = _as_dict(item)

        value = _first_value(
            item.get("name"),
            item.get("objectName"),
            item.get("additionalInfo"),
        )

        if value:
            values.append(str(value).strip())

    return "\n".join(dict.fromkeys(values))


def _extract_223_description(data):
    values = []
    lots = _nested(data, "lots")

    for lot in _as_list(lots.get("lot")):
        lot_data = _nested(lot, "lotData")

        value = _first_value(
            lot_data.get("subject"),
            lot_data.get("name"),
            lot_data.get("additionalInfo"),
        )

        if value:
            values.append(str(value).strip())

    return "\n".join(dict.fromkeys(values))


# ---------------------------------------------------------------------
# Нормализация 44-ФЗ
# ---------------------------------------------------------------------

def normalize_44_purchase(item, details=None):
    """Приводит закупку 44-ФЗ к общей структуре."""
    data = _merge_dicts(item or {}, details or {})

    customer = _extract_44_customer(data)
    dates = _extract_44_dates(data)

    number = _first_value(
        data.get("purchase_number"),
        data.get("purchaseNumber"),
        data.get("regNumber"),
        data.get("number"),
    )

    return {
        "external_id": str(number or ""),
        "title": _get_title(data),
        "url": _extract_44_url(data),
        "aggregator_url": "",
        "buyer": customer.get("buyer"),
        "inn": customer.get("inn"),
        "address": customer.get("address"),
        "region": _extract_44_region(data),
        "description": _extract_44_description(data),
        "price": _extract_44_price(data),
        "currency": "RUB",
        "deadline": dates["deadline"],
        "published_at": dates["published_at"],
        "delivery_place": _extract_delivery_place(data),
        "okrb": "",
        "procedure_type": _first_value(
            data.get("procedureType"),
            data.get("procedure_type"),
            data.get("stageName"),
        ),
        "procedure_number": str(number or ""),
    }


# ---------------------------------------------------------------------
# Нормализация 223-ФЗ
# ---------------------------------------------------------------------

def normalize_223_purchase(item, details=None):
    """Приводит закупку 223-ФЗ к общей структуре."""
    data = _merge_dicts(item or {}, details or {})

    customer = _extract_223_customer(data)
    dates = _extract_223_dates(data)

    number = _first_value(
        data.get("purchase_number"),
        data.get("purchaseNumber"),
        data.get("noticeInfoId"),
        data.get("id"),
    )

    region = _first_value(
        customer.get("region"),
        data.get("regionName"),
        data.get("region_name"),
    )

    return {
        "external_id": str(number or ""),
        "title": _get_title(data),
        "url": _extract_223_url(data),
        "aggregator_url": "",
        "buyer": customer.get("buyer"),
        "inn": customer.get("inn"),
        "address": customer.get("address"),
        "region": region,
        "description": _extract_223_description(data),
        "price": _extract_223_price(data),
        "currency": _first_value(
            data.get("currency_code"),
            data.get("currency"),
            "RUB",
        ),
        "deadline": dates["deadline"],
        "published_at": dates["published_at"],
        "delivery_place": _extract_223_delivery(data),
        "okrb": "",
        "procedure_type": _first_value(
            data.get("procedureType"),
            data.get("procedure_type"),
            data.get("procedureName"),
        ),
        "procedure_number": str(number or ""),
    }


# ---------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------

def _search_endpoint(law):
    if law == "44":
        return "fz44/purchases"

    if law == "223":
        return "fz223/purchases"

    raise ValueError(f"Неизвестный закон: {law}")


def _detail_endpoint(law, number):
    if law == "44":
        return f"fz44/purchases/{number}"

    if law == "223":
        return f"fz223/purchases/{number}"

    raise ValueError(f"Неизвестный закон: {law}")


def _search_law(keyword, law):
    """
    Получает страницу закупок.

    limit и skip — документированные параметры API.
    Поисковый параметр задаётся через GOSPLAN_SEARCH_PARAM.
    """
    endpoint = _search_endpoint(law)

    params = {
        SEARCH_PARAM: keyword,
        "limit": PAGE_LIMIT,
        "skip": 0,
    }

    response = api_get(endpoint, params)

    return _extract_items(response)


def _get_details(law, number):
    endpoint = _detail_endpoint(law, number)
    response = api_get(endpoint)

    if not isinstance(response, dict):
        return {}

    for key in ("data", "purchase", "result"):
        nested = response.get(key)

        if isinstance(nested, dict):
            return nested

    return response


# ---------------------------------------------------------------------
# Сканирование российских закупок
# ---------------------------------------------------------------------

def scan_russian_tenders():
    """Сканирует российские закупки по активным направлениям."""
    statistics = {
        "queries": 0,
        "keywords": 0,
        "found": 0,
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "44_fz": 0,
        "223_fz": 0,
    }

    errors = []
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
                    items = _search_law(keyword, law)

                except Exception as exc:
                    errors.append(
                        f"{law}-ФЗ, «{keyword}»: поиск: {exc}"
                    )
                    logger.exception(
                        "Ошибка поиска GosPlan: %s-ФЗ, %s",
                        law,
                        keyword,
                    )
                    continue

                for item in items:
                    if not isinstance(item, dict):
                        continue

                    number = _get_purchase_number(item)

                    if not number:
                        statistics["skipped"] += 1
                        continue

                    identity = f"{law}:{number}"

                    if identity in seen:
                        continue

                    seen.add(identity)
                    statistics["found"] += 1

                    try:
                        # Если детали недоступны, используем данные
                        # из поисковой выдачи, не теряя закупку.
                        details = {}

                        try:
                            details = _get_details(law, number)
                        except Exception as detail_exc:
                            errors.append(
                                f"{law}-ФЗ, закупка {number}: "
                                f"детали не получены: {detail_exc}"
                            )
                            logger.warning(
                                "GosPlan: не удалось получить детали "
                                "%s-ФЗ, %s: %s",
                                law,
                                number,
                                detail_exc,
                            )

                        if law == "44":
                            normalized = normalize_44_purchase(
                                item,
                                details,
                            )

                            source_code = "gosplan_44"
                            source_name = "GosPlan 44-ФЗ"
                            statistics["44_fz"] += 1

                        else:
                            normalized = normalize_223_purchase(
                                item,
                                details,
                            )

                            source_code = "gosplan_223"
                            source_name = "GosPlan 223-ФЗ"
                            statistics["223_fz"] += 1

                        if not normalized.get("title"):
                            statistics["skipped"] += 1
                            continue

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
                        errors.append(
                            f"{law}-ФЗ, закупка {number}: {exc}"
                        )
                        logger.exception(
                            "Ошибка сохранения закупки GosPlan: %s",
                            number,
                        )

    return {
        **statistics,
        "errors": errors,
    }
