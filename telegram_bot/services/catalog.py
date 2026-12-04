
import re
from pathlib import Path
from html import unescape

from asgiref.sync import sync_to_async
from django.db.models import Q
from django.utils.html import strip_tags

from webapp.models import ItemObject, OurService


def clean_html_text(value):
    """Преобразует HTML-описание в обычный читаемый текст."""
    if not value:
        return ""

    value = str(value)

    # Убираем служебные HTML-комментарии.
    value = re.sub(
        r"<!--.*?-->",
        "",
        value,
        flags=re.DOTALL,
    )

    # Сохраняем переносы строк.
    value = re.sub(
        r"<\s*br\s*/?\s*>",
        "\n",
        value,
        flags=re.IGNORECASE,
    )

    # Закрывающие блочные теги заменяем переносами.
    value = re.sub(
        r"<\s*/\s*(p|div|ul|ol|h[1-6]|blockquote|table|tr)\s*>",
        "\n",
        value,
        flags=re.IGNORECASE,
    )

    # Открывающие блочные теги.
    value = re.sub(
        r"<\s*(p|div|ul|ol|h[1-6]|blockquote|table|tr)[^>]*>",
        "\n",
        value,
        flags=re.IGNORECASE,
    )

    # Элементы списков.
    value = re.sub(
        r"<\s*li[^>]*>",
        "• ",
        value,
        flags=re.IGNORECASE,
    )

    value = re.sub(
        r"<\s*/\s*li\s*>",
        "\n",
        value,
        flags=re.IGNORECASE,
    )

    # Удаляем остальные HTML-теги.
    value = strip_tags(value)

    # Преобразуем HTML-сущности.
    value = unescape(value)

    # Удаляем неразрывные пробелы и лишние пробелы.
    value = value.replace("\xa0", " ")

    lines = []

    for line in value.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()

        if line:
            lines.append(line)

    # Не допускаем чрезмерного количества пустых строк.
    return "\n".join(lines).strip()


def _read_image(image):
    """Читает изображение из Django Storage."""
    if not image:
        return None

    try:
        image.open("rb")
        data = image.read()
        filename = Path(image.name).name

        return data, filename

    except Exception:
        return None

    finally:
        try:
            image.close()
        except Exception:
            pass


def _get_products_page(page=0, page_size=4):
    queryset = (
        ItemObject.objects
        .prefetch_related("photos")
        .order_by("name")
    )

    total = queryset.count()
    pages = max(1, (total + page_size - 1) // page_size)

    page = max(0, min(page, pages - 1))

    products = queryset[
        page * page_size:(page + 1) * page_size
    ]

    result = []

    for product in products:
        photo = product.photos.first()
        image = _read_image(photo.photo) if photo else None

        result.append({
            "id": product.id,
            "name": product.name,
            "description": clean_html_text(product.description),
            "mission": clean_html_text(product.mission),
            "image": image,
        })

    return {
        "items": result,
        "page": page,
        "pages": pages,
        "total": total,
    }


async def get_products_page(page=0, page_size=4):
    return await sync_to_async(
        _get_products_page,
        thread_sensitive=True,
    )(page, page_size)


def _get_product(product_id):
    try:
        product = (
            ItemObject.objects
            .prefetch_related("photos")
            .get(pk=product_id)
        )

    except ItemObject.DoesNotExist:
        return None

    photos = []

    for photo in product.photos.all():
        image = _read_image(photo.photo)

        if image:
            photos.append(image)

    return {
        "id": product.id,
        "name": product.name,
        "description": clean_html_text(product.description),
        "description_more": clean_html_text(product.description_more),
        "mission": clean_html_text(product.mission),
        "photos": photos,
    }


async def get_product(product_id):
    return await sync_to_async(
        _get_product,
        thread_sensitive=True,
    )(product_id)


def _get_services():
    services = (
        OurService.objects
        .prefetch_related("photos")
        .order_by("name")
    )

    result = []

    for service in services:
        photos = []

        for photo in service.photos.all():
            image = _read_image(photo.image)

            if image:
                photos.append(image)

        if not photos:
            main_image = _read_image(service.photo)

            if main_image:
                photos.append(main_image)

        result.append({
            "id": service.id,
            "name": service.name,
            "description": clean_html_text(service.description),
            "technology": clean_html_text(service.technology),
            "photos": photos,
        })

    return result


async def get_services():
    return await sync_to_async(
        _get_services,
        thread_sensitive=True,
    )()


def _search_catalog(query):
    query = query.strip()

    products = (
        ItemObject.objects
        .filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(description_more__icontains=query)
            | Q(mission__icontains=query)
        )
        .prefetch_related("photos")
        .order_by("name")[:10]
    )

    services = (
        OurService.objects
        .filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(technology__icontains=query)
        )
        .order_by("name")[:10]
    )

    result_products = []

    for product in products:
        photo = product.photos.first()
        image = _read_image(photo.photo) if photo else None

        result_products.append({
            "id": product.id,
            "name": product.name,
            "description": clean_html_text(product.description),
            "mission": clean_html_text(product.mission),
            "image": image,
        })

    result_services = [
        {
            "id": service.id,
            "name": service.name,
            "description": clean_html_text(service.description),
            "technology": clean_html_text(service.technology),
        }
        for service in services
    ]

    return {
        "products": result_products,
        "services": result_services,
    }


async def search_catalog(query):
    return await sync_to_async(
        _search_catalog,
        thread_sensitive=True,
    )(query)
