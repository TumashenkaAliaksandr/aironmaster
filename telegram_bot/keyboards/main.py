from aiogram.types import ReplyKeyboardMarkup, KeyboardButton


def get_main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📝 Отправить заявку"),
            ],
            [
                KeyboardButton(text="🛠 Посмотреть изделия"),
            ],
            [
                KeyboardButton(text="📞 Контакты"),
            ],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие",
    )
