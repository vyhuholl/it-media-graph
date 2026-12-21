"""External-facing Russian copy and button labels for the bot.

Kept in one pure module so every rule of `AGENTS.md` (`### Bot texts`)
can be tested directly: informal `ты`, plain language without internal
jargon, clear next step on every limit and error, and button labels of
one to three words after a leading emoji with no trailing punctuation.

Strings that quote the trial query limit take ``limit`` from the
caller's setting (`settings.bot_search_trial_queries`) so the number
lives in one place.
"""

__all__ = [
    "ABOUT_PROFILE",
    "ACCESS_BLOCKED",
    "ACCESS_NOT_LISTED",
    "ACCESS_OPENED",
    "ACCESS_QUIET_HOURS",
    "APPLICATIONS_FULL",
    "APPLICATION_ALREADY_SENT",
    "APPLICATION_SENT",
    "BTN_ABOUT",
    "BTN_CANCEL",
    "BTN_NEW_SEARCH",
    "BTN_NEXT",
    "BTN_OPEN_ACCESS",
    "BTN_PREV",
    "BTN_PRIVACY",
    "BTN_REQUEST_ACCESS",
    "BTN_SEARCH",
    "BTN_SIMILAR",
    "BTN_TERMS",
    "DESCRIPTION_PROFILE",
    "PLAIN_TEXT_OUTSIDE_MODE",
    "PRIVACY_URL",
    "RESULTS_STALE",
    "SEARCHING",
    "SEARCH_BUSY",
    "SEARCH_CANCELLED",
    "SEARCH_EMPTY",
    "SEARCH_ERROR",
    "SEARCH_PLACEHOLDER",
    "SIMILAR_EMPTY",
    "SIMILAR_HEADING",
    "START_SUBSCRIBER",
    "STATUS_LISTED_UNSTARTED",
    "STATUS_SUBSCRIBER",
    "TERMS_URL",
    "about_text",
    "all_buttons",
    "all_prose",
    "query_too_short",
    "quota_exhausted",
    "remaining_counter",
    "search_prompt",
    "start_non_subscriber",
    "status_non_subscriber",
]

TERMS_URL = "https://vyhuholl.github.io/it-media-graph/terms.html?lang=ru"
PRIVACY_URL = "https://vyhuholl.github.io/it-media-graph/privacy.html?lang=ru"

# BotFather profile texts (set by hand; kept here for testing and review).
ABOUT_PROFILE = (
    "Радар тем для IT-блогеров: хиты YouTube, которые ещё не освещали в "
    "Telegram и поиск по постам и видео."
)
DESCRIPTION_PROFILE = (
    "ITGraph помогает IT-блогерам находить темы и собирать фактуру.\n\n"
    "• Поиск по базе каналов (RU/EN): посты IT Telegram и видео YouTube, "
    "вплоть до момента в субтитрах. 10 пробных запросов.\n"
    "• Радар: свежие хиты EN YouTube, о которых ещё молчит RU IT-Telegram.\n\n"
    f"Условия: {TERMS_URL}\n"
    f"Приватность: {PRIVACY_URL}"
)

# Reply keyboard labels.
BTN_SEARCH = "🔍 Поиск"
BTN_ABOUT = "ℹ️ О боте"
BTN_CANCEL = "↩️ Отмена"

# Inline button labels.
BTN_NEW_SEARCH = "🔍 Новый поиск"
BTN_REQUEST_ACCESS = "🙋 Хочу ранний доступ"
BTN_OPEN_ACCESS = "✉️ Доступ открыт"
BTN_SIMILAR = "🔎 Похожее"
BTN_TERMS = "📄 Условия"
BTN_PRIVACY = "🔒 Приватность"
BTN_PREV = "⬅️ Назад"
BTN_NEXT = "➡️ Дальше"

SEARCH_PLACEHOLDER = "Тема или вопрос"

START_SUBSCRIBER = (
    "Готово. Сюда будут приходить свежие горячие темы с EN YouTube, "
    "о которых ещё молчит RU IT-Telegram <i>(ночью уведомлений нет)</i>.\n\n"
    "Чтобы собрать контекст по своей теме или углубиться в алерт, нажми "
    "<code>🔍 Поиск</code> внизу — или <code>🔎 Похожее</code> прямо под "
    "алертом. Поиск для тебя без лимита: ищет по смыслу по постам и видео "
    "(RU и EN), со ссылками на нужный момент в субтитрах."
)

STATUS_SUBSCRIBER = "Статус: подписка активна · поиск без лимита"
STATUS_LISTED_UNSTARTED = (
    "Статус: поиск без лимита · радар начнётся после /start"
)

PLAIN_TEXT_OUTSIDE_MODE = (
    "Чтобы найти посты и видео, нажми <code>🔍 Поиск</code> внизу — так "
    "сообщение не потратит твой запрос случайно."
)

SEARCHING = "🔍 Ищу…"
SEARCH_CANCELLED = "Ок — поиск отменён."
SEARCH_BUSY = (
    "Поиск сейчас занят — нажми <code>🔍 Поиск</code> через полминуту. "
    "Этот запрос не списался."
)
APPLICATIONS_FULL = (
    "Заявок слишком много прямо сейчас — нажми "
    "<code>🙋 Хочу ранний доступ</code> позже."
)
SEARCH_EMPTY = (
    "За выбранный период по этому запросу ничего не нашлось. Попробуй "
    "сформулировать тему иначе, сменить период, источник или язык. "
    "Этот запрос не списался."
)
SEARCH_ERROR = (
    "Не получилось выполнить поиск. Попробуй нажать <code>🔍 Поиск</code> "
    "ещё раз чуть позже — этот запрос не списался."
)

APPLICATION_SENT = "Заявка отправлена! Когда открою доступ, напишу тебе."
APPLICATION_ALREADY_SENT = (
    "Твоя заявка уже отправлена — повторно слать не нужно."
)
ACCESS_NOT_LISTED = "Этот чат ещё не в списке — сначала добавь его ID в itgraph_bot_subscribers."
ACCESS_OPENED = "Доступ открыт: поиск уже без лимита. Отправь /start, чтобы получать и радар."
ACCESS_BLOCKED = "Не получилось отправить: пользователь заблокировал бота."
ACCESS_QUIET_HOURS = "Сейчас тихие часы — нажми после 7:00 МСК."

RESULTS_STALE = "Эти результаты устарели. Нажми <code>🔍 Поиск</code>, чтобы найти их заново."
SIMILAR_EMPTY = "Похожих постов и видео пока не нашлось."
SIMILAR_HEADING = "🔎 <b>Похожее</b>"


def start_non_subscriber(limit: int) -> str:
    return (
        "Привет! Это ITGraph — радар тем и поиск фактуры для IT-блогеров.\n\n"
        "Нажми <code>🔍 Поиск</code> внизу и опиши тему своими словами — на "
        "русском или английском. Бот поищет по смыслу среди постов IT Telegram "
        "и видео YouTube, а если совпадение внутри ролика, даст ссылку прямо "
        "на нужный момент.\n\n"
        f"Без подписки доступно <b>{limit} запросов</b> на аккаунт. Фильтры, "
        "листание страниц, пустые результаты и запросы короче двух слов их не "
        "тратят.\n\n"
        "По подписке радар отдельно присылает свежие взлетевшие видео с EN "
        "YouTube, о которых ещё молчит RU IT-Telegram, и снимает лимит на поиск."
    )


def status_non_subscriber(left: int, limit: int) -> str:
    return f"Статус: осталось {left} из {limit} запросов"


def remaining_counter(left: int, limit: int) -> str:
    return f"Осталось запросов: {left} из {limit}"


def about_text(*, status_line: str, is_subscriber: bool) -> str:
    radar_note = (
        "• Радар — свежие хиты EN YouTube, о которых ещё молчит RU IT-Telegram."
        if is_subscriber
        else "• Радар — свежие хиты EN YouTube, о которых ещё молчит "
        "RU IT-Telegram (по подписке)."
    )
    return (
        "ITGraph помогает IT-блогерам находить темы и быстро собирать "
        "фактуру.\n\n"
        "• <code>🔍 Поиск</code> — поиск по смыслу по постам IT Telegram и "
        "видео YouTube (RU и EN), вплоть до момента в субтитрах.\n"
        f"{radar_note}\n\n"
        f"{status_line}\n\n"
        f'<a href="{TERMS_URL}">Условия использования</a> · '
        f'<a href="{PRIVACY_URL}">Политика конфиденциальности</a>'
    )


def search_prompt(left: int | None, limit: int) -> str:
    body = (
        "Напиши тему или вопрос — на русском или английском. Бот ищет по "
        "смыслу, а не по точным словам: русским запросом найдутся и английские "
        "видео.\n\n"
        "Например:\n"
        "• <code>оптимизация памяти в Go</code>\n"
        "• <code>почему компании уходят из облаков</code>\n"
        "• <code>локальные LLM для кода</code>"
    )
    if left is not None:
        return f"{body}\n\n<i>{remaining_counter(left, limit)}</i>"
    return body


def query_too_short(*, is_subscriber: bool) -> str:
    base = (
        "Напиши тему подробнее — хотя бы два слова. "
        "Например: «оптимизация памяти в Go»."
    )
    if is_subscriber:
        return base
    return f"{base} Этот запрос не списался."


def quota_exhausted(limit: int) -> str:
    return (
        f"Бесплатные {limit} запросов закончились. Безлимитный поиск идёт "
        "вместе с подпиской на радар EN YouTube. Если хочешь попробовать "
        "дальше, нажми <code>🙋 Хочу ранний доступ</code> — передам твой "
        "@username, чтобы открыть доступ вручную."
    )


def all_buttons() -> tuple[str, ...]:
    """Every static button label, for style checks."""
    return (
        BTN_SEARCH,
        BTN_ABOUT,
        BTN_CANCEL,
        BTN_NEW_SEARCH,
        BTN_REQUEST_ACCESS,
        BTN_OPEN_ACCESS,
        BTN_SIMILAR,
        BTN_TERMS,
        BTN_PRIVACY,
        BTN_PREV,
        BTN_NEXT,
    )


def all_prose(limit: int = 10) -> tuple[str, ...]:
    """Every external-facing prose string, for style checks."""
    return (
        ABOUT_PROFILE,
        DESCRIPTION_PROFILE,
        start_non_subscriber(limit),
        START_SUBSCRIBER,
        about_text(
            status_line=status_non_subscriber(6, limit), is_subscriber=False
        ),
        about_text(status_line=STATUS_SUBSCRIBER, is_subscriber=True),
        about_text(status_line=STATUS_LISTED_UNSTARTED, is_subscriber=True),
        search_prompt(6, limit),
        search_prompt(None, limit),
        PLAIN_TEXT_OUTSIDE_MODE,
        query_too_short(is_subscriber=False),
        query_too_short(is_subscriber=True),
        SEARCHING,
        SEARCH_CANCELLED,
        SEARCH_BUSY,
        APPLICATIONS_FULL,
        SEARCH_EMPTY,
        SEARCH_ERROR,
        quota_exhausted(limit),
        APPLICATION_SENT,
        APPLICATION_ALREADY_SENT,
        ACCESS_OPENED,
        RESULTS_STALE,
        SIMILAR_EMPTY,
        SIMILAR_HEADING,
        remaining_counter(9, limit),
    )
