
import mimetypes
from io import BytesIO

from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.mail import EmailMessage


router = Router()


class RequestStates(StatesGroup):
    product = State()
    description = State()
    phone = State()
    attachment = State()
    confirmation = State()


def cancel_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="❌ Отменить заявку")],
        ],
        resize_keyboard=True,
    )


def phone_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(
                text="📱 Отправить мой номер",
                request_contact=True,
            )],
            [KeyboardButton(text="❌ Отменить заявку")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def attachment_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="⏭ Пропустить")],
            [KeyboardButton(text="❌ Отменить заявку")],
        ],
        resize_keyboard=True,
    )


def confirmation_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Отправить заявку",
                    callback_data="request:confirm",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отменить",
                    callback_data="request:cancel",
                ),
            ],
        ]
    )


def format_request(data, user):
    username = (
        f"@{user.username}"
        if user.username
        else "не указан"
    )

    return (
        "📝 НОВАЯ ЗАЯВКА AIRONMASTER\n\n"
        f"👤 Имя: {user.full_name}\n"
        f"🔹 Username: {username}\n"
        f"🆔 Telegram ID: {user.id}\n\n"
        f"🛠 Изделие или услуга:\n{data.get('product', '')}\n\n"
        f"📋 Описание задачи:\n{data.get('description', '')}\n\n"
        f"☎️ Телефон: {data.get('phone', '')}\n\n"
        f"📎 Вложение: "
        f"{data.get('attachment_name') or 'не приложено'}"
    )


@sync_to_async(thread_sensitive=True)
def send_request_email(subject, body, attachment=None):
    email = EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.EMAIL_HOST_USER,
        to=[settings.REQUEST_EMAIL],
    )

    if attachment:
        filename, content, content_type = attachment
        email.attach(filename, content, content_type)

    return email.send(fail_silently=False)


async def start_request(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(RequestStates.product)

    await message.answer(
        "📝 Давайте оформим заявку в Aironmaster!\n\n"
        "Шаг 1 из 4.\n"
        "Какое изделие или услуга вас интересует?\n\n"
        "Напишите название или кратко укажите, что вам нужно.",
        reply_markup=cancel_keyboard(),
    )


@router.message(F.text == "📝 Отправить заявку")
async def request_start_handler(
    message: Message,
    state: FSMContext,
):
    await start_request(message, state)


@router.message(F.text == "❌ Отменить заявку")
async def cancel_request_handler(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    await message.answer(
        "Заявка отменена. Если понадобится помощь, "
        "вы можете оформить новую заявку.",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(RequestStates.product)
async def request_product_handler(
    message: Message,
    state: FSMContext,
):
    if not message.text or len(message.text.strip()) < 2:
        await message.answer(
            "Пожалуйста, напишите название изделия или услуги."
        )
        return

    await state.update_data(product=message.text.strip())
    await state.set_state(RequestStates.description)

    await message.answer(
        "Шаг 2 из 4.\n"
        "Опишите вашу задачу и пожелания.\n\n"
        "Укажите размеры, материал, количество "
        "или другие важные подробности."
    )


@router.message(RequestStates.description)
async def request_description_handler(
    message: Message,
    state: FSMContext,
):
    if not message.text or len(message.text.strip()) < 5:
        await message.answer(
            "Пожалуйста, подробнее опишите задачу "
            "(не менее 5 символов)."
        )
        return

    await state.update_data(description=message.text.strip())
    await state.set_state(RequestStates.phone)

    await message.answer(
        "Шаг 3 из 4.\n"
        "Оставьте контактный номер телефона.\n\n"
        "Можно написать номер вручную или нажать "
        "кнопку отправки контакта.",
        reply_markup=phone_keyboard(),
    )


@router.message(RequestStates.phone, F.contact)
async def request_contact_handler(
    message: Message,
    state: FSMContext,
):
    contact = message.contact

    if contact.user_id and contact.user_id != message.from_user.id:
        await message.answer(
            "Пожалуйста, отправьте именно свой контакт "
            "или напишите номер телефона вручную."
        )
        return

    await state.update_data(phone=contact.phone_number)
    await ask_attachment(message, state)


@router.message(RequestStates.phone, F.text)
async def request_phone_handler(
    message: Message,
    state: FSMContext,
):
    phone = message.text.strip()

    if len(phone) < 5:
        await message.answer(
            "Проверьте номер телефона и попробуйте ещё раз."
        )
        return

    await state.update_data(phone=phone)
    await ask_attachment(message, state)


async def ask_attachment(message: Message, state: FSMContext):
    await state.set_state(RequestStates.attachment)

    await message.answer(
        "Шаг 4 из 4.\n"
        "Прикрепите фотографию изделия, чертёж или документ.\n\n"
        "Если вложение не требуется, нажмите «Пропустить».",
        reply_markup=attachment_keyboard(),
    )


@router.message(RequestStates.attachment, F.text == "⏭ Пропустить")
async def request_skip_attachment_handler(
    message: Message,
    state: FSMContext,
):
    await state.update_data(
        attachment_file_id=None,
        attachment_name=None,
        attachment_message_id=None,
    )
    await show_confirmation(message, state)


@router.message(RequestStates.attachment, F.photo)
async def request_photo_handler(
    message: Message,
    state: FSMContext,
):
    photo = message.photo[-1]

    await state.update_data(
        attachment_file_id=photo.file_id,
        attachment_name="photo.jpg",
        attachment_message_id=message.message_id,
    )

    await show_confirmation(message, state)


@router.message(RequestStates.attachment, F.document)
async def request_document_handler(
    message: Message,
    state: FSMContext,
):
    document = message.document

    await state.update_data(
        attachment_file_id=document.file_id,
        attachment_name=document.file_name or "document",
        attachment_message_id=message.message_id,
    )

    await show_confirmation(message, state)


async def show_confirmation(
    message: Message,
    state: FSMContext,
):
    data = await state.get_data()

    await state.set_state(RequestStates.confirmation)

    text = (
        "📋 Проверьте вашу заявку:\n\n"
        f"🛠 Изделие или услуга:\n{data.get('product')}\n\n"
        f"Описание:\n{data.get('description')}\n\n"
        f"☎️ Телефон: {data.get('phone')}\n\n"
        f"📎 Вложение: "
        f"{data.get('attachment_name') or 'нет'}\n\n"
        "Всё верно? Нажмите «Отправить заявку»."
    )

    await message.answer(
        text,
        reply_markup=ReplyKeyboardRemove(),
    )

    await message.answer(
        "Подтвердите отправку:",
        reply_markup=confirmation_keyboard(),
    )


@router.callback_query(
    RequestStates.confirmation,
    F.data == "request:cancel",
)
async def request_confirmation_cancel(
    callback: CallbackQuery,
    state: FSMContext,
):
    await state.clear()
    await callback.answer("Заявка отменена.")

    await callback.message.edit_text(
        "Заявка отменена."
    )


@router.callback_query(
    RequestStates.confirmation,
    F.data == "request:confirm",
)
async def request_confirmation_handler(
    callback: CallbackQuery,
    state: FSMContext,
    bot: Bot,
):
    await callback.answer()

    data = await state.get_data()
    user = callback.from_user

    request_text = format_request(data, user)

    telegram_sent = False
    email_sent = False

    # Отправляем заявку администратору Telegram.
    try:
        admin_id = settings.TELEGRAM_ADMIN_ID

        if admin_id:
            await bot.send_message(
                chat_id=admin_id,
                text=request_text,
            )

            attachment_message_id = data.get(
                "attachment_message_id"
            )

            if attachment_message_id:
                await bot.copy_message(
                    chat_id=admin_id,
                    from_chat_id=callback.message.chat.id,
                    message_id=attachment_message_id,
                )

            telegram_sent = True

    except Exception as error:
        print(f"Ошибка отправки заявки в Telegram: {error}")

    # Подготавливаем вложение для email.
    attachment = None

    try:
        file_id = data.get("attachment_file_id")

        if file_id:
            telegram_file = await bot.get_file(file_id)
            file_buffer = await bot.download_file(
                telegram_file.file_path
            )

            if isinstance(file_buffer, BytesIO):
                content = file_buffer.getvalue()
            else:
                content = file_buffer.read()

            filename = data.get("attachment_name") or "attachment"
            content_type = (
                mimetypes.guess_type(filename)[0]
                or "application/octet-stream"
            )

            attachment = (
                filename,
                content,
                content_type,
            )

    except Exception as error:
        print(f"Ошибка загрузки вложения: {error}")

    # Отправляем заявку на email.
    try:
        email_sent = bool(
            await send_request_email(
                subject="Новая заявка с Telegram — Aironmaster",
                body=request_text,
                attachment=attachment,
            )
        )

    except Exception as error:
        print(f"Ошибка отправки email-заявки: {error}")

    await state.clear()

    if telegram_sent or email_sent:
        result = "✅ Ваша заявка принята!\n\n"

        if telegram_sent:
            result += "✅ Заявка отправлена администратору.\n"

        if email_sent:
            result += (
                f"✅ Копия отправлена на "
                f"{settings.REQUEST_EMAIL}.\n"
            )

        result += (
            "\nСпасибо за обращение в Aironmaster! "
            "Мы свяжемся с вами."
        )

    else:
        result = (
            "❌ Не удалось отправить заявку.\n\n"
            "Пожалуйста, попробуйте позже или свяжитесь "
            "с нами по телефону."
        )

    await callback.message.edit_text(result)
