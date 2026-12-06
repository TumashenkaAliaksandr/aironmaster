
from django.db import transaction

from telegram_bot.models import Tender
from telegram_bot.services.ai_tender import (
    get_tender_details,
    save_tender,
)


def main():
    tender = Tender.objects.get(pk=31)

    protected_fields = [
        "customer_unp",
        "customer_address",
        "delivery_place",
        "okrb",
        "procedure_number",
        "aggregator_url",
    ]

    original = {
        field: getattr(tender, field)
        for field in protected_fields
    }

    item = get_tender_details({"id": tender.external_id})

    item["customer"] = {
        "name": tender.buyer,
        "unp": "",
    }

    item["delivery_place"] = ""
    item["okrb"] = ""
    item["url"] = ""

    item["procedure"] = {
        "type": "",
        "number": "",
    }

    print("Проверяем сохранение полей:")

    try:
        with transaction.atomic():
            save_tender(item, None)

            updated = Tender.objects.get(pk=31)

            for field in protected_fields:
                actual = getattr(updated, field)
                expected = original[field]

                print(
                    f"{field}: "
                    f"{'OK' if actual == expected else 'ОШИБКА'}"
                )

            raise RuntimeError("TEST_ROLLBACK")

    except RuntimeError as exc:
        if str(exc) != "TEST_ROLLBACK":
            raise

    print("\nТест завершён. Изменения отменены.")


if __name__ == "__main__":
    main()
