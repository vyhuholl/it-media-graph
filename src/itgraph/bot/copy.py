"""Russian copy and button labels for the bot.

Kept in one pure module so every rule of `AGENTS.md` (`### Bot texts`)
can be tested directly: informal `ты` for external users, formal `вы`
for admin messages, plain language without internal jargon, clear next
step on every limit and error, and button labels of one to three words
after a leading emoji with no trailing punctuation.

Strings that quote the trial query limit take ``limit`` from the
caller's setting (`settings.bot_search_trial_queries`) so the number
lives in one place.
"""

import html

__all__ = [
    "ABOUT_PROFILE",
    "ACCESS_ALREADY_ACTIVE",
    "ACCESS_BLOCKED",
    "ACCESS_GRANTED_QUIET_HOURS",
    "ACCESS_OPENED",
    "ADMIN_MENU",
    "APPLICATIONS_FULL",
    "APPLICATION_ALREADY_SENT",
    "APPLICATION_SENT",
    "BTN_ABOUT",
    "BTN_ADD_7D",
    "BTN_ADD_30D",
    "BTN_ADD_SUB",
    "BTN_ADMIN",
    "BTN_BACK",
    "BTN_CANCEL",
    "BTN_DELETE",
    "BTN_GRANT_ACCESS",
    "BTN_MANAGE_SUBS",
    "BTN_MCP",
    "BTN_MCP_ISSUE",
    "BTN_MCP_ROTATE",
    "BTN_NEW_SEARCH",
    "BTN_NEXT",
    "BTN_NO",
    "BTN_PREV",
    "BTN_PRIVACY",
    "BTN_REQUEST_ACCESS",
    "BTN_RESET_QUERIES",
    "BTN_SEARCH",
    "BTN_SIMILAR",
    "BTN_TERM",
    "BTN_TERMS",
    "BTN_UNLIMITED",
    "BTN_YES",
    "DESCRIPTION_PROFILE",
    "PLAIN_TEXT_OUTSIDE_MODE",
    "PRIVACY_URL",
    "RESET_CANCELLED",
    "RESET_MISMATCH",
    "RESET_PHRASE",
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
    "SUBSCRIBER_ADD_INVALID",
    "SUBSCRIBER_ADD_PROMPT",
    "SUBSCRIBER_LIST_EMPTY",
    "SUBSCRIPTION_EXPIRED",
    "SUBSCRIPTION_LAST_DAY",
    "SUBSCRIPTION_REVOKED",
    "TERMS_URL",
    "about_text",
    "all_admin_prose",
    "all_buttons",
    "all_prose",
    "query_too_short",
    "quota_exhausted",
    "remaining_counter",
    "reset_confirm_prompt",
    "reset_done",
    "search_prompt",
    "start_non_subscriber",
    "status_non_subscriber",
    "subscriber_added",
    "subscriber_delete_confirm",
    "subscriber_deleted",
    "subscriber_duration_prompt",
    "subscriber_duration_updated",
    "subscriber_username_ambiguous",
    "subscriber_username_not_found",
]

TERMS_URL = "https://vyhuholl.github.io/it-media-graph/terms.html?lang=ru"
PRIVACY_URL = "https://vyhuholl.github.io/it-media-graph/privacy.html?lang=ru"

# BotFather profile texts (set by hand; kept here for testing and review).
ABOUT_PROFILE = (
    "Радар тем для IT-блогеров: хиты YouTube, которые ещё не освещали в "
    "Telegram и поиск по постам и видео."
)
DESCRIPTION_PROFILE = (
    "Темы и фактура из Telegram и YouTube (RU и EN) для IT-блогеров.\n\n"
    "• Ищет по постам и видео (со ссылкой на нужный момент в субтитрах) "
    "большой базы IT-каналов.\n"
    "• Присылает свежие хиты YouTube, о которых ещё молчит русский "
    "IT-Telegram.\n"
    "• Отдаёт ту же информацию по MCP в Cursor, Claude Code или другой "
    "агент.\n\n"
    "10 пробных запросов. MCP и свежие хиты — по подписке.\n\n"
    f"Условия: {TERMS_URL}\n"
    f"Приватность: {PRIVACY_URL}"
)

# Reply keyboard labels.
BTN_SEARCH = "🔍 Поиск"
BTN_MCP = "🤖 MCP"
BTN_ABOUT = "ℹ️ О боте"
BTN_CANCEL = "↩️ Отмена"
BTN_ADMIN = "🛠️ Админка"
BTN_MANAGE_SUBS = "📋 Управление подписками"
BTN_RESET_QUERIES = "🔄 Сбросить поисковые запросы"
BTN_BACK = "↩️ Назад"

# Inline button labels.
BTN_NEW_SEARCH = "🔍 Новый поиск"
BTN_MCP_ISSUE = "🔑 Выдать токен"
BTN_MCP_ROTATE = "🔄 Сменить токен"
BTN_REQUEST_ACCESS = "🙋 Хочу ранний доступ"
BTN_GRANT_ACCESS = "✅ Выдать доступ"
BTN_SIMILAR = "🔎 Похожее"
BTN_TERMS = "📄 Условия"
BTN_PRIVACY = "🔒 Приватность"
BTN_PREV = "⬅️ Назад"
BTN_NEXT = "➡️ Дальше"
BTN_ADD_SUB = "➕ Добавить"
BTN_TERM = "⏳ Срок"
BTN_DELETE = "🗑 Удалить"
BTN_ADD_7D = "➕ 7 дней"
BTN_ADD_30D = "➕ 30 дней"
BTN_UNLIMITED = "♾ Бессрочно"
BTN_YES = "✅ Да"
BTN_NO = "❌ Нет"

SEARCH_PLACEHOLDER = "Тема или вопрос"
RESET_PHRASE = "Сбросить поисковые запросы"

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
ACCESS_OPENED = "Доступ открыт: поиск уже без лимита. Отправь /start, чтобы получать и радар."

# External-user subscription lifecycle notices (informal `ты`, gender-neutral).
SUBSCRIPTION_LAST_DAY = (
    "❗️ Сегодня последний день твоей подписки на ITGraph. "
    "С завтрашнего дня радар остановится, а поиск вернётся к бесплатному "
    "остатку запросов."
)
SUBSCRIPTION_EXPIRED = (
    "Подписка закончилась. 🙁 Спасибо, что с ITGraph! "
    "Радар остановился, а поиск вернулся к остатку пробных запросов — "
    "проверить его можно в <code>ℹ️ О боте</code>."
)
SUBSCRIPTION_REVOKED = (
    "Твоя подписка на ITGraph отключена. 🙁 "
    "Радар остановился, а поиск вернулся к остатку пробных запросов — "
    "проверить его можно в <code>ℹ️ О боте</code>."
)

RESULTS_STALE = "Эти результаты устарели. Нажми <code>🔍 Поиск</code>, чтобы найти их заново."
SIMILAR_EMPTY = "Похожих постов и видео пока не нашлось."
SIMILAR_HEADING = "🔎 <b>Похожее</b>"

# Admin messages (formal `вы`).
ADMIN_MENU = "Админка ITGraph. Выберите раздел."
RESET_MISMATCH = (
    "Фраза не совпала, сброс отменён. "
    "Нажмите <code>🔄 Сбросить поисковые запросы</code>, если хотите попробовать снова."
)
RESET_CANCELLED = "Сброс отменён."
SUBSCRIBER_LIST_EMPTY = "Подписчиков пока нет. Нажмите <code>➕ Добавить</code>, чтобы выдать доступ."
SUBSCRIBER_ADD_PROMPT = (
    "Отправьте <code>@username</code> (для тех, кто уже писал боту) или "
    "числовой ID пользователя.\n"
    "При необходимости укажите срок в днях через пробел — например: "
    "<code>@alice 30</code> или <code>123456789 7</code>. "
    "Без числа подписка будет бессрочной."
)
SUBSCRIBER_ADD_INVALID = (
    "Не удалось распознать ввод. Отправьте <code>@username</code> или "
    "положительный числовой ID (и при желании число дней, например "
    "<code>@alice 30</code>)."
)
ACCESS_ALREADY_ACTIVE = "У этого пользователя уже активна подписка."
ACCESS_GRANTED_QUIET_HOURS = (
    "Подписка выдана (бессрочно). Сейчас тихие часы — приветственное "
    "сообщение не отправлялось; пользователь может сразу пользоваться "
    "поиском и /start."
)
ACCESS_BLOCKED = (
    "Подписка выдана, но отправить сообщение не получилось: "
    "пользователь заблокировал бота."
)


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
    mcp_note = (
        "• <code>🤖 MCP</code> — та же база прямо в редакторе кода или агенте "
        "(Cursor, Claude Code, Kilo Code): нажми кнопку внизу, бот выдаст "
        "личный токен и инструкцию."
        if is_subscriber
        else "• <code>🤖 MCP</code> — та же база прямо в редакторе кода или "
        "агенте (Cursor, Claude Code, Kilo Code), по личному токену "
        "(по подписке)."
    )
    return (
        "ITGraph помогает IT-блогерам находить темы и быстро собирать "
        "фактуру.\n\n"
        "• <code>🔍 Поиск</code> — поиск по смыслу по постам IT Telegram и "
        "видео YouTube (RU и EN), вплоть до момента в субтитрах.\n"
        f"{radar_note}\n"
        f"{mcp_note}\n\n"
        f"{status_line}\n\n"
        "Сам токен в базе не хранится — только его хэш; о запросах остаются "
        "только счётчики за день, без текстов запросов.\n\n"
        f'<a href="{TERMS_URL}">Условия использования</a> · '
        f'<a href="{PRIVACY_URL}">Политика конфиденциальности</a>'
    )


def search_prompt(left: int | None, limit: int) -> str:
    body = (
        "Напиши тему или вопрос — на русском или английском. Бот ищет по "
        "смыслу: русским запросом найдутся и английские видео.\n\n"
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


def reset_confirm_prompt(limit: int) -> str:
    return (
        f"Вы уверены? Это сбросит счётчик пробных запросов всем не-подписчикам "
        f"снова до <b>{limit}</b> (отметки о заявках на ранний доступ и "
        "подписки не затронутся).\n\n"
        f"Чтобы подтвердить, введите точно: <code>{RESET_PHRASE}</code>"
    )


def reset_done(count: int, limit: int) -> str:
    return (
        f"Готово: счётчик сброшен у <b>{count}</b> не-подписчиков "
        f"(теперь снова доступно {limit} запросов)."
    )


def subscriber_username_not_found(username: str) -> str:
    return (
        f"Пользователь <code>{username}</code> ещё не писал боту. "
        "Telegram Bot API не позволяет найти ID по юзернейму — попросите его "
        "нажать /start или добавьте по числовому ID."
    )


def subscriber_username_ambiguous(username: str, lines: str) -> str:
    return (
        f"На <code>{username}</code> найдено несколько чатов. "
        f"Укажите нужный числовой ID:\n{lines}"
    )


def subscriber_added(target: str, term: str, radar_status: str) -> str:
    return f"Подписка выдана: <code>{target}</code> · {term} · {radar_status}."


def subscriber_duration_prompt(target: str) -> str:
    return (
        f"Выберите продление для <code>{target}</code> или отправьте число "
        "дней (от 1; отсчёт от сегодня по МСК):"
    )


def subscriber_duration_updated(target: str, term: str) -> str:
    return f"Срок обновлён для <code>{target}</code>: {term}."


def subscriber_delete_confirm(target: str) -> str:
    return (
        f"Удалить подписчика <code>{target}</code> и отключить ему подписку? "
        "Он получит уведомление в личку."
    )


def subscriber_deleted(target: str) -> str:
    return f"Подписка отключена для <code>{target}</code>."


def mcp_snippets(endpoint_url: str, token_placeholder: str) -> str:
    """Short connection snippets for Cursor, Claude Code, Kilo Code, curl.

    The snippets go inside an HTML message, so a placeholder's angle
    brackets are sent as entities: as a raw tag Telegram refuses the
    whole message.
    """
    url = endpoint_url or "https://example.com/itgraph-mcp/mcp"
    placeholder = html.escape(token_placeholder, quote=False)
    return (
        "<b>Cursor</b> (<code>.cursor/mcp.json</code>):\n"
        f"<pre>{{\n"
        f'  "mcpServers": {{\n'
        f'    "itgraph": {{\n'
        f'      "url": "{url}",\n'
        f'      "headers": {{"Authorization": "Bearer {placeholder}"}}\n'
        f"    }}\n"
        f"  }}\n"
        f"}}</pre>\n\n"
        "<b>Claude Code</b>:\n"
        f"<pre>claude mcp add --transport http itgraph {url} "
        f'--header "Authorization: Bearer {placeholder}"</pre>\n\n'
        "<b>Kilo Code</b> (<code>kilo.jsonc</code>):\n"
        f"<pre>{{\n"
        f'  "mcp": {{\n'
        f'    "itgraph": {{\n'
        f'      "type": "remote",\n'
        f'      "url": "{url}",\n'
        f'      "headers": {{"Authorization": "Bearer {{env:ITGRAPH_MCP_TOKEN}}"}},\n'
        f'      "enabled": true\n'
        f"    }}\n"
        f"  }}\n"
        f"}}</pre>\n\n"
        "<b>curl</b>:\n"
        f'<pre>curl -H "Authorization: Bearer {placeholder}" '
        f'-H "Content-Type: application/json" '
        f'-d \'{{"jsonrpc":"2.0","id":1,"method":"tools/list"}}\' {url}</pre>'
    )


def mcp_menu_text(
    *,
    endpoint_url: str,
    created_label: str | None,
    last_used_label: str | None,
    meaning_used: int,
    meaning_limit: int,
    transcript_used: int,
    transcript_limit: int,
    read_used: int,
    read_limit: int,
) -> str:
    """Status and setup screen for active subscribers pressing `🤖 MCP`."""
    if created_label is None:
        status = "Токен: ещё не выдан. Нажми <code>🔑 Выдать токен</code>."
    else:
        used_part = (
            f"последний запрос {last_used_label}"
            if last_used_label is not None
            else "запросов пока не было"
        )
        status = (
            f"Токен: активен (выдан {created_label}, {used_part}).\n"
            "Сам токен повторно не показывается — если потерял его, нажми "
            "<code>🔄 Сменить токен</code>."
        )
    usage = (
        "Сегодня (по Москве):\n"
        f"• Поиск по смыслу и похожие: {meaning_used} из {meaning_limit}\n"
        f"• Фрагменты субтитров: {transcript_used} из {transcript_limit}\n"
        f"• Остальные запросы: {read_used} из {read_limit}"
    )
    return (
        "<b>🤖 MCP для редакторов и агентов</b>\n\n"
        f"{status}\n\n"
        f"{usage}\n\n"
        f"{mcp_snippets(endpoint_url, '<ТВОЙ_ТОКЕН>')}"
    )


def mcp_token_issued_text(
    *, raw_token: str, endpoint_url: str, rotated: bool
) -> str:
    """One-time display of a newly issued or rotated Bearer token."""
    intro = (
        "Готово — старый токен больше не работает, вот новый."
        if rotated
        else "Готово — вот твой личный токен."
    )
    return (
        f"<b>{intro}</b>\n\n"
        f"<code>{raw_token}</code>\n\n"
        "⚠️ Сохрани его сейчас: второй раз бот этот токен не покажет. "
        "Лучше положить его в переменную окружения "
        "<code>ITGRAPH_MCP_TOKEN</code>.\n\n"
        f"{mcp_snippets(endpoint_url, '<ITGRAPH_MCP_TOKEN>')}"
    )


MCP_ROTATE_CONFIRM = (
    "Сменить токен? Старый перестанет работать сразу, а новый бот покажет "
    "только один раз."
)
MCP_ROTATE_CANCELLED = "Ок — старый токен остаётся активным."
MCP_ALREADY_EXISTS = (
    "У тебя уже есть активный токен. Если нужно выпустить новый, нажми "
    "<code>🔄 Сменить токен</code>."
)


def all_buttons() -> tuple[str, ...]:
    """Every static button label, for style checks."""
    return (
        BTN_SEARCH,
        BTN_MCP,
        BTN_ABOUT,
        BTN_CANCEL,
        BTN_ADMIN,
        BTN_MANAGE_SUBS,
        BTN_RESET_QUERIES,
        BTN_BACK,
        BTN_NEW_SEARCH,
        BTN_MCP_ISSUE,
        BTN_MCP_ROTATE,
        BTN_REQUEST_ACCESS,
        BTN_GRANT_ACCESS,
        BTN_SIMILAR,
        BTN_TERMS,
        BTN_PRIVACY,
        BTN_PREV,
        BTN_NEXT,
        BTN_ADD_SUB,
        BTN_TERM,
        BTN_DELETE,
        BTN_ADD_7D,
        BTN_ADD_30D,
        BTN_UNLIMITED,
        BTN_YES,
        BTN_NO,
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
        SUBSCRIPTION_LAST_DAY,
        SUBSCRIPTION_EXPIRED,
        SUBSCRIPTION_REVOKED,
        RESULTS_STALE,
        SIMILAR_EMPTY,
        SIMILAR_HEADING,
        remaining_counter(9, limit),
        mcp_menu_text(
            endpoint_url="https://example.com/itgraph-mcp/mcp",
            created_label=None,
            last_used_label=None,
            meaning_used=1,
            meaning_limit=50,
            transcript_used=2,
            transcript_limit=60,
            read_used=3,
            read_limit=300,
        ),
        mcp_menu_text(
            endpoint_url="https://example.com/itgraph-mcp/mcp",
            created_label="22 дек, 12:00",
            last_used_label="22 дек, 12:30",
            meaning_used=1,
            meaning_limit=50,
            transcript_used=2,
            transcript_limit=60,
            read_used=3,
            read_limit=300,
        ),
        mcp_token_issued_text(
            raw_token="itg_fake-test-token",
            endpoint_url="https://example.com/itgraph-mcp/mcp",
            rotated=False,
        ),
        mcp_token_issued_text(
            raw_token="itg_fake-test-token",
            endpoint_url="https://example.com/itgraph-mcp/mcp",
            rotated=True,
        ),
        MCP_ROTATE_CONFIRM,
        MCP_ROTATE_CANCELLED,
        MCP_ALREADY_EXISTS,
    )


def all_admin_prose(limit: int = 10) -> tuple[str, ...]:
    """Every admin-facing prose string, for style checks (`вы`)."""
    return (
        ADMIN_MENU,
        reset_confirm_prompt(limit),
        RESET_MISMATCH,
        reset_done(3, limit),
        RESET_CANCELLED,
        SUBSCRIBER_LIST_EMPTY,
        SUBSCRIBER_ADD_PROMPT,
        SUBSCRIBER_ADD_INVALID,
        subscriber_username_not_found("@alice"),
        subscriber_username_ambiguous("@alice", "• ID 1 · 21 дек"),
        subscriber_added("@alice", "бессрочно", "ждёт /start"),
        subscriber_duration_prompt("@alice"),
        subscriber_duration_updated("@alice", "до 28 дек"),
        subscriber_delete_confirm("@alice"),
        subscriber_deleted("@alice"),
        ACCESS_ALREADY_ACTIVE,
        ACCESS_GRANTED_QUIET_HOURS,
        ACCESS_BLOCKED,
    )
