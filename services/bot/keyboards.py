from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def main_menu(connected: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    # Без подключённого счёта — только кнопка подключения, остальное недоступно.
    if not connected:
        kb.button(text="🔗 Подключить Альфа-Инвестиции", callback_data="connect:start")
        kb.adjust(1)
        return kb.as_markup()
    # Счёт подключён — полное меню.
    kb.button(text="📈 Мои акции", callback_data="menu:portfolio")
    kb.button(text="🔥 Топы", callback_data="menu:tops")
    kb.button(text="💡 Советы", callback_data="menu:advice")
    kb.button(text="📊 Графики", callback_data="menu:charts")
    kb.button(text="📜 История", callback_data="menu:history")
    kb.button(text="👤 Профиль", callback_data="menu:settings")
    kb.button(text="🔔 Уведомления", callback_data="menu:alerts")
    kb.button(text="🚪 Выйти", callback_data="connect:disconnect")
    kb.adjust(2, 2, 2, 2)
    return kb.as_markup()


def connect_button() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔗 Подключить Альфа-Инвестиции", callback_data="connect:start")
    return kb.as_markup()


def portfolio_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Обновить", callback_data="menu:portfolio:refresh")
    kb.button(text="🔥 Топы", callback_data="menu:tops")
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.button(text="🚪 Выйти", callback_data="connect:disconnect")
    kb.adjust(2, 2)
    return kb.as_markup()


def back_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🏠 Меню", callback_data="menu:home")
    return kb.as_markup()


def alerts_menu(moves: bool, threshold: float) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=f"{'✅ Вкл' if moves else '❌ Выкл'} · Рост/падение акций",
              callback_data="notif:moves")
    for t in (3, 5, 10):
        mark = "🔘" if abs(threshold - t) < 0.01 else "▫️"
        kb.button(text=f"{mark} {t}%", callback_data=f"notif:thr:{t}")
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.adjust(1, 3, 1)
    return kb.as_markup()
