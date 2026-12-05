from aiogram.types import ReplyKeyboardMarkup, KeyboardButton


def get_main_keyboard(is_admin=False):
    keyboard = [
        [KeyboardButton(text="📝 Отправить заявку")],
        [KeyboardButton(text="🛠 Посмотреть изделия")],
        [KeyboardButton(text="📞 Контакты")],
    ]

    if is_admin:
        keyboard.append([
            KeyboardButton(text="📊 Тендеры"),
        ])

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        input_field_placeholder="Выберите действие",
    )
