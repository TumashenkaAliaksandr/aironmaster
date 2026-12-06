from django.db import models
from django.db.models import Q


class TenderSearchQuery(models.Model):
    """
    Поисковое направление.

    Поддерживает три типа поисковых ключей:
    - широкие ключи;
    - узкие ключи;
    - точные фразы.

    Каждый ключ указывается с новой строки.
    """

    title = models.CharField(
        "Название направления",
        max_length=200,
    )

    broad_keywords = models.TextField(
        "Широкие ключи",
        blank=True,
        default="",
        help_text=(
            "Общие слова для широкого поиска. "
            "Указывайте каждый ключ с новой строки."
        ),
    )

    keywords = models.TextField(
        "Узкие ключи",
        blank=True,
        default="",
        help_text=(
            "Конкретные направления, виды работ и изделий. "
            "Указывайте каждый ключ с новой строки."
        ),
    )

    exact_keywords = models.TextField(
        "Точные фразы",
        blank=True,
        default="",
        help_text=(
            "Полные фразы для дополнительной точной проверки. "
            "Указывайте каждую фразу с новой строки."
        ),
    )

    is_active = models.BooleanField(
        "Активно",
        default=True,
    )

    created_at = models.DateTimeField(
        "Создано",
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        "Обновлено",
        auto_now=True,
    )

    class Meta:
        verbose_name = "Поисковое направление"
        verbose_name_plural = "Поисковые направления"
        ordering = ["title"]

    def __str__(self):
        return self.title

    @staticmethod
    def _parse_keywords(value):
        """
        Разбирает многострочный список ключей.
        Удаляет пустые строки и дубликаты,
        сохраняя исходный порядок.
        """
        return list(dict.fromkeys(
            line.strip()
            for line in (value or "").splitlines()
            if line.strip()
        ))

    def get_broad_keywords(self):
        return self._parse_keywords(self.broad_keywords)

    def get_keywords(self):
        """
        Возвращает узкие ключи.

        Метод сохранён под прежним именем,
        чтобы не ломать существующий код,
        который использует get_keywords().
        """
        return self._parse_keywords(self.keywords)

    def get_exact_keywords(self):
        return self._parse_keywords(self.exact_keywords)

    def get_all_keywords(self):
        """
        Возвращает все три группы ключей.
        """
        return {
            "broad": self.get_broad_keywords(),
            "narrow": self.get_keywords(),
            "exact": self.get_exact_keywords(),
        }


class TenderRegion(models.Model):
    COUNTRY_BELARUS = "BY"
    COUNTRY_RUSSIA = "RU"

    COUNTRY_CHOICES = [
        (COUNTRY_BELARUS, "Беларусь"),
        (COUNTRY_RUSSIA, "Россия"),
    ]

    country = models.CharField(
        "Страна",
        max_length=2,
        choices=COUNTRY_CHOICES,
    )
    name = models.CharField(
        "Регион",
        max_length=200,
    )
    is_active = models.BooleanField(
        "Использовать в поиске",
        default=True,
    )
    created_at = models.DateTimeField(
        "Создано",
        auto_now_add=True,
    )

    class Meta:
        verbose_name = "Регион поиска"
        verbose_name_plural = "Регионы поиска"
        ordering = ["country", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["country", "name"],
                name="unique_tender_region_country_name",
            ),
        ]

    def __str__(self):
        return f"{self.get_country_display()} — {self.name}"


class TenderSource(models.Model):
    """
    Источник закупок. Для каждого сайта будет свой адаптер поиска.
    """

    code = models.SlugField(
        "Код источника",
        max_length=100,
        unique=True,
    )
    name = models.CharField(
        "Название источника",
        max_length=200,
    )
    base_url = models.URLField(
        "Адрес сайта",
    )
    is_active = models.BooleanField(
        "Активен",
        default=True,
    )
    created_at = models.DateTimeField(
        "Добавлен",
        auto_now_add=True,
    )

    class Meta:
        verbose_name = "Источник тендеров"
        verbose_name_plural = "Источники тендеров"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Tender(models.Model):
    STATUS_NEW = "new"
    STATUS_VIEWED = "viewed"
    STATUS_ARCHIVED = "archived"

    STATUS_CHOICES = [
        (STATUS_NEW, "Новый"),
        (STATUS_VIEWED, "Просмотрен"),
        (STATUS_ARCHIVED, "В архиве"),
    ]

    source = models.ForeignKey(
        TenderSource,
        on_delete=models.PROTECT,
        related_name="tenders",
        verbose_name="Источник",
    )
    external_id = models.CharField(
        "ID на площадке",
        max_length=200,
        blank=True,
        null=True,
    )
    url = models.URLField(
        "Ссылка на тендер",
        unique=True,
        max_length=1000,
        null=True,
        blank=True,
    )
    title = models.CharField(
        "Название закупки",
        max_length=1000,
    )
    buyer = models.CharField(
        "Заказчик",
        max_length=500,
        blank=True,
    )

    customer_unp = models.CharField(
        "УНП заказчика",
        max_length=20,
        blank=True,
        default="",
    )
    customer_address = models.TextField(
        "Адрес заказчика",
        blank=True,
        default="",
    )
    delivery_place = models.TextField(
        "Место поставки",
        blank=True,
        default="",
    )
    okrb = models.CharField(
        "Код ОКРБ",
        max_length=50,
        blank=True,
        default="",
    )
    procedure_type = models.CharField(
        "Тип процедуры",
        max_length=200,
        blank=True,
        default="",
    )
    procedure_number = models.CharField(
        "Номер процедуры",
        max_length=100,
        blank=True,
        default="",
    )
    aggregator_url = models.URLField(
        "Ссылка на карточку AI-TENDER",
        max_length=1000,
        blank=True,
        default="",
    )

    region = models.ForeignKey(
        TenderRegion,
        on_delete=models.SET_NULL,
        related_name="tenders",
        verbose_name="Регион",
        null=True,
        blank=True,
    )
    description = models.TextField(
        "Описание",
        blank=True,
    )
    price = models.DecimalField(
        "Начальная цена",
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
    )
    currency = models.CharField(
        "Валюта",
        max_length=10,
        blank=True,
    )
    deadline = models.DateTimeField(
        "Срок подачи предложений",
        null=True,
        blank=True,
    )
    published_at = models.DateTimeField(
        "Дата публикации",
        null=True,
        blank=True,
    )
    search_queries = models.ManyToManyField(
        TenderSearchQuery,
        related_name="tenders",
        verbose_name="Совпавшие направления",
        blank=True,
    )
    status = models.CharField(
        "Статус",
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_NEW,
    )
    notification_sent_at = models.DateTimeField(
        "Уведомление отправлено",
        null=True,
        blank=True,
    )
    discovered_at = models.DateTimeField(
        "Найден",
        auto_now_add=True,
    )
    updated_at = models.DateTimeField(
        "Обновлён",
        auto_now=True,
    )

    class Meta:
        verbose_name = "Тендер"
        verbose_name_plural = "Найденные тендеры"
        ordering = ["-discovered_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"],
                condition=Q(external_id__isnull=False),
                name="unique_tender_source_external_id",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "-discovered_at"],
                name="tender_status_discovered_idx",
            ),
            models.Index(
                fields=["deadline"],
                name="tender_deadline_idx",
            ),
        ]

    def __str__(self):
        return self.title


class TenderScanControl(models.Model):
    """
    Единая настройка автоматического сканирования закупок.
    В базе хранится одна запись с фиксированным ID = 1.
    """

    enabled = models.BooleanField(
        "Автоматический поиск включён",
        default=True,
    )

    updated_at = models.DateTimeField(
        "Последнее изменение",
        auto_now=True,
    )

    class Meta:
        verbose_name = "Настройка автоматического поиска"
        verbose_name_plural = "Настройки автоматического поиска"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            "Автоматический поиск включён"
            if self.enabled
            else "Автоматический поиск выключен"
        )
