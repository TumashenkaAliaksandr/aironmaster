
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from django.utils import timezone

from telegram_bot.models import Tender, TenderRegion, TenderSource


# Единый часовой пояс проекта — Минск.
PROJECT_TZ = timezone.get_default_timezone()


def normalize_text(value):
    """Нормализует текст для сравнения."""
    return " ".join(
        str(value or "")
        .casefold()
        .replace("ё", "е")
        .split()
    )


def parse_price(value):
    """Преобразует цену в Decimal."""
    if value in (None, ""):
        return None

    try:
        normalized = (
            str(value)
            .replace("\u00a0", "")
            .replace(" ", "")
            .replace(",", ".")
        )

        return Decimal(normalized).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )

    except (InvalidOperation, ValueError, TypeError):
        return None


def parse_project_datetime(value):
    """
    Преобразует дату или дату со временем
    в aware datetime единого часового пояса проекта.
    """
    if not value:
        return None

    if isinstance(value, datetime):
        result = value
    else:
        raw = str(value).strip()

        if not raw:
            return None

        try:
            result = datetime.fromisoformat(
                raw.replace("Z", "+00:00")
            )
        except ValueError:
            try:
                result = datetime.strptime(
                    raw[:10],
                    "%Y-%m-%d",
                )
            except ValueError:
                return None

    if timezone.is_naive(result):
        return timezone.make_aware(result, PROJECT_TZ)

    return result.astimezone(PROJECT_TZ)


def get_russian_region(region_name):
    """
    Определяет российский регион по названию.

    Числовые коды внешних API здесь не используются.
    Внутренние ID регионов Django также не используются.
    """
    normalized = normalize_text(region_name)

    if not normalized:
        return None

    regions = list(
        TenderRegion.objects.filter(
            country=TenderRegion.COUNTRY_RUSSIA,
        )
    )

    normalized_regions = {
        normalize_text(region.name): region
        for region in regions
    }

    # Совместимость с названиями регионов TenderGuru.
    aliases = {
        "крым": "республика крым",
        "читинская область": "забайкальский край",
    }

    normalized = aliases.get(normalized, normalized)

    if normalized in normalized_regions:
        return normalized_regions[normalized]

    matches = [
        region
        for region in regions
        if (
            normalize_text(region.name) in normalized
            or normalized in normalize_text(region.name)
        )
    ]

    if len(matches) == 1:
        return matches[0]

    return None


def get_russian_source(code, name, base_url):
    """Создаёт или получает источник закупки."""
    source, _ = TenderSource.objects.get_or_create(
        code=code,
        defaults={
            "name": name,
            "base_url": base_url,
            "is_active": True,
        },
    )

    return source


def save_russian_tender(
    item,
    search_query=None,
    source_code="gosplan",
    source_name="GosPlan",
    source_base_url="https://gosplan.info",
):
    """
    Сохраняет российскую закупку в существующую модель Tender.

    Ожидает нормализованный словарь:
    external_id, title, url, aggregator_url, buyer, inn,
    address, region, description, price, currency,
    deadline, published_at, delivery_place, okrb,
    procedure_type, procedure_number.
    """
    if not isinstance(item, dict):
        return "skipped"

    title = str(item.get("title") or "").strip()[:1000]

    if not title:
        return "skipped"

    external_id = str(
        item.get("external_id") or ""
    ).strip() or None

    if external_id:
        external_id = external_id[:200]

    tender_url = str(item.get("url") or "").strip()
    aggregator_url = str(
        item.get("aggregator_url") or ""
    ).strip()

    if len(tender_url) > 1000:
        tender_url = ""

    if len(aggregator_url) > 1000:
        aggregator_url = ""

    if not tender_url and aggregator_url:
        tender_url = aggregator_url

    if not external_id and not tender_url:
        return "skipped"

    buyer = str(item.get("buyer") or "").strip()[:500]
    inn = str(item.get("inn") or "").strip()[:20]

    customer_address = str(
        item.get("address") or ""
    ).strip()

    region = get_russian_region(item.get("region"))

    price = parse_price(item.get("price"))

    deadline = parse_project_datetime(
        item.get("deadline")
    )

    published_at = parse_project_datetime(
        item.get("published_at")
    )

    currency = str(
        item.get("currency") or "RUB"
    ).strip()[:10]

    delivery_place = str(
        item.get("delivery_place") or ""
    ).strip()

    okrb = str(item.get("okrb") or "").strip()[:50]

    procedure_type = str(
        item.get("procedure_type") or ""
    ).strip()[:200]

    procedure_number = str(
        item.get("procedure_number") or ""
    ).strip()[:100]

    description = str(
        item.get("description") or ""
    ).strip()

    source = get_russian_source(
        code=source_code,
        name=source_name,
        base_url=source_base_url,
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
        "customer_unp": inn,
        "customer_address": customer_address,
        "delivery_place": delivery_place,
        "okrb": okrb,
        "procedure_type": procedure_type,
        "procedure_number": procedure_number,
        "aggregator_url": aggregator_url,
    }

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

    with transaction.atomic():
        tender = None

        # Сначала ищем только внутри текущего источника.
        if external_id:
            tender = (
                Tender.objects.select_for_update()
                .filter(
                    source=source,
                    external_id=external_id,
                )
                .first()
            )

        # URL можно использовать для поиска только тогда,
        # когда запись принадлежит этому же источнику.
        if tender is None and tender_url:
            tender = (
                Tender.objects.select_for_update()
                .filter(
                    source=source,
                    url=tender_url,
                )
                .first()
            )

        created = tender is None

        if created:
            # Глобально уникальный URL может уже принадлежать
            # другой закупке или другому источнику.
            if tender_url and Tender.objects.filter(
                url=tender_url
            ).exists():
                tender_url = ""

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

                if tender is None:
                    return "skipped"

                created = False

        if not created:
            fields_to_update = []

            for field, value in tender_fields.items():
                current_value = getattr(tender, field)

                if (
                    field in preserve_if_empty
                    and value in (None, "")
                    and current_value
                ):
                    continue

                if field == "region" and value is None and current_value:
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
