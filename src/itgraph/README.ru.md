# itgraph

[English](README.md) | **Русский**

CLI-утилита для сбора, разметки, мониторинга и аналитики IT-каналов в Telegram и YouTube: инвентарь, неизменяемый сырой слой, построение графа, оповещения о виральности и каскадах, топ комментариев и семантический поиск.

Все команды запускаются из корня репозитория (или на хосте сбора через `scripts/on-host.sh`, см. [`deploy/runbook.md`](../../deploy/runbook.md#manual-commands)). Обзор проекта — в [корневом README](../../README.md). Точные контракты и крайние случаи описаны в [`openspec/specs/`](../../openspec/specs/), история решений и замеров — в [`docs/PLAN.md`](../../docs/PLAN.md).

- [Требования и установка](#требования-и-установка) — `uv`, Postgres, `backup`, `tg login`, [Прокси](#прокси)
- [Telegram](#telegram) — `tg dump-dialogs`, `add`, `mark`, `backfill`, `metadata`, `watch`, `derive`, `resolve`
- [YouTube](#youtube) — `yt quota`, `add`, `refresh`, `review-export`/`review-apply`, `watch`, `backfill`, `subtitles`, `channel-links`, `summarize`, `mentions`, `tg-candidates`
- [Оповещения и бот](#оповещения-и-бот) — `tg alerts`/`score`, `yt score`, `bot`, роли
- [Списки недели](#списки-недели) — `tg weekly`, `yt weekly`, [Второе дыхание](#второе-дыхание)
- [Растущие каналы](#растущие-каналы) — `tg rising`/`offer`, `yt rising`/`offer`, `apply-reviews`
- [Аффилированные каналы](#аффилированные-каналы) — `affiliates`, `family`, `offer-families`
- [Топ комментариев](#топ-комментариев-comments) — `comments`
- [Эмбеддинги текста и поиск](#эмбеддинги-текста-embed-и-search) — `embed`, `search`

## Требования и установка

- **[uv](https://docs.astral.sh/uv/)** — управляет Python-окружением; никогда не запускайте `python` или `pip` напрямую.
- **Python 3.14.3** — закреплён точной версией в `.python-version` (более широкий `3.14` может подтянуть бету, на которой `pydantic` падает при импорте).
- **Docker** (для локального Postgres), а также `api_id` и `api_hash` с [my.telegram.org](https://my.telegram.org).

```bash
uv sync
cp .env.example .env          # заполнить TELEGRAM_API_ID и TELEGRAM_API_HASH
docker compose up -d          # Postgres на порту 5433
uv run alembic upgrade head   # накатить схему
```

`DATABASE_URL` нужен каждой команде. `TELEGRAM_API_ID` и `TELEGRAM_API_HASH` задаются только парой и требуются лишь командам, выходящим в Telegram (`login`, `dump-dialogs`, `add`, `backfill`, `resolve`, `metadata`, `watch`). На хосте сбора каждый процесс получает только свои учётные данные и свою роль в БД.

### База данных

`alembic downgrade` удаляет таблицы вместе с ручной разметкой, поэтому откат заблокирован везде, кроме баз с суффиксом `_test`:

```bash
uv run alembic downgrade --sql head:base   # посмотреть SQL без применения
DATABASE_URL=postgresql+asyncpg://itgraph:itgraph@localhost:5433/itgraph_scratch_test \
  uv run alembic downgrade base
```

Чтобы осознанно откатить рабочую базу, сначала снимите полный дамп (`uv run itgraph backup --full`), затем разово выставьте `ITGRAPH_ALLOW_DESTRUCTIVE=1`.

### Резервные копии

Ручную разметку (`tg_channels`, `yt_channels`, `*_affiliation_candidates`, `yt_search_queries`) и временные ряды снимков (`yt_raw_video_stats`) невозможно пересчитать из сырых сообщений. Каждый дамп проверяется через `pg_restore --list`, прежде чем пойти в зачёт или ротацию, и обновляет относительный симлинк `*-LATEST.dump` в своём каталоге:

| уровень | содержимое | частота | хранение |
|---|---|---|---|
| `daily/` | таблицы разметки + `tg_backfill_state` + `yt_search_queries` | каждые 20ч | 30 копий |
| `weekly/` | вся база целиком | раз в неделю | все за 28 дней, минимум 4 |
| `premigration/` | вся база целиком | перед `alembic upgrade` (непустая БД) | 5 последних по счёту |

```bash
uv run itgraph backup             # снять всё, что пора по возрасту
uv run itgraph backup --full      # полный дамп прямо сейчас
uv run itgraph backup --inventory # только таблицы разметки
```

Копии хранятся вне репозитория (`~/itgraph-backups` локально, том `itgraph-backups` на хосте; `BACKUP_DIR`). Имена файлов пишутся в UTC (`Z`). Утилиты PostgreSQL работают через `docker exec` в контейнере Compose локально или из образа приложения на хосте. При сбое предмиграционного дампа `alembic upgrade` прерывается (разово отключается через `ITGRAPH_SKIP_BACKUP=1`).

#### Восстановление

Проверяйте резервные копии локально в одноразовой базе с именем на `_test`:

```bash
docker compose exec -T postgres psql -U itgraph -d postgres -c 'CREATE DATABASE itgraph_restore_test'
docker compose exec -T postgres bash -c \
  'cat > /tmp/r.dump && pg_restore -U itgraph -d itgraph_restore_test --no-owner /tmp/r.dump' \
  < ~/itgraph-backups/weekly/full-LATEST.dump
docker compose exec -T postgres psql -U itgraph -d itgraph_restore_test \
  -c 'SELECT status, count(*) FROM tg_channels GROUP BY status'
```

Восстановление на хосте сбора и автоматические репетиции в тестовой среде описаны в [`deploy/runbook.md`](../../deploy/runbook.md#restore).

#### Копии вне хоста

На хосте каждая проверенная копия `daily/` и `weekly/` моложе 7 дней (`premigration/` остаётся локально) шифруется через `age` (`itgraph_backup_age_recipient`) и загружается в приватный бакет Backblaze B2 (`inventory/...`, `full/...`, `.age`) под ключом только на запись (`listFiles`, `writeFiles`, лимит биллинга \$0). Временные ошибки B2 повторяются до 5 раз; неудачная загрузка не трогает локальные дампы и ротацию.

Восстановление из B2 на машине оператора (приватный ключ `age` хранится в менеджере паролей):

```bash
b2 download-file-by-name <bucket> full/full-YYYYMMDDTHHMMSSZ.dump.age /tmp/full.dump.age
age -d -i <identity-file> -o /tmp/full.dump /tmp/full.dump.age
pg_restore --list /tmp/full.dump | head
# далее развернуть в itgraph_restore_test, сверить число сидов и удалить /tmp/full.dump*
```

### Авторизация в Telegram

Разовая операция (`itgraph.session` по умолчанию через `TELEGRAM_SESSION`). Сбор работает по MTProto от имени пользовательского аккаунта, так как Bot API не умеет читать историю каналов.

```bash
uv run itgraph tg login        # телефон + код из сервисного чата + 2FA при наличии
uv run itgraph tg login --qr   # обходит неприходящие коды (Настройки -> Устройства -> Подключить устройство)
```

Не запускайте `login` подряд, если код не приходит — неудачные попытки копят многочасовой `FloodWaitError`. Никогда не коммитьте и не бэкапьте `*.session` (полный доступ к аккаунту).

## Прокси

Обязателен на любом хосте сбора, чтобы трафик MTProto шёл через выход, разделяемый с обычными пользователями (`itgraph-proxy`), а не с выделенного IP сервера. Отдельный изолированный прокси (`itgraph-proxy-youtube`) используется только для запросов к сайту YouTube (`yt subtitles`), так как IP хоста получают бот-проверки.

```bash
PROXY_TYPE=socks5   # socks5 или http
PROXY_HOST=proxy.example.com
PROXY_PORT=1080
PROXY_USERNAME=     # опционально
PROXY_PASSWORD=     # опционально; никогда не коммитить
```

Настройки прокси валидируются целиком при загрузке конфигурации: неполный набор сразу завершает запуск ошибкой. **Отката на прямое соединение нет**: недоступный прокси валит команду с ненулевым кодом вместо утечки IP хоста. Выбранный маршрут (`proxy` или `direct`) печатается в первой строке лога (`itgraph.tg.client`).

| группа команд | маршрут |
|---|---|
| `tg` (`login`, `dump-dialogs`, `add`, `backfill`, `resolve`, `metadata`, `watch`) | `itgraph-proxy` (или напрямую, если не задан) |
| `yt subtitles`, `yt channel-links` | `itgraph-proxy-youtube` |
| `bot`, остальные `yt`-команды (Data API), `yt summarize` | напрямую |
| `derive`, `alerts`, `score`, `baselines`, `affiliates`, `comments`, `embed`, `search` | офлайн (только БД) |

### Переезд на другую машину

Переносите `itgraph.session` вместо повторного `tg login`, не меняя `DEVICE_MODEL`, `SYSTEM_VERSION` и `APP_VERSION`. В сессии лежит кэш пиров `access_hash`; свежая сессия заставит `backfill` и `metadata` пропускать каналы (`skipped`), пока `resolve` не восстановит кэш со скоростью ~200 имён в сутки. Перенос на хост описан в [`deploy/runbook.md`](../../deploy/runbook.md#telegram-session).

## Telegram

Порядок работы: `dump-dialogs` / `add` → `mark` → `backfill` → `metadata` → `derive` ↔ `resolve` (либо постоянный `watch`).

### Инвентарь каналов

```bash
uv run itgraph tg dump-dialogs   # идемпотентный импорт публичных каналов/супергрупп с username
uv run itgraph tg channels       # сводка + список (--status, --backfill, --family)
uv run itgraph tg mark <tg_id|@username> --seed --kind personal
uv run itgraph tg mark <tg_id|@username> --reject --reason crypto --note "торговые сигналы"
uv run itgraph tg mark <tg_id|@username> --maybe
uv run itgraph tg add @example_channel
uv run itgraph tg add --from-file channels.txt --limit 25 --failures-out failed.txt
```

- **Только публичные каналы:** личные чаты, обычные группы (`Chat`) и каналы без username пропускаются (печатается только число). Отклонённые каналы остаются в Postgres как негативные примеры.
- **Без вступлений:** `add` резолвит каналы через `contacts.resolveUsername` без подписки (`channels.joinChannel` — главный сигнал для бана). Форматы в файле: `name`, `@name`, `t.me/name`, `t.me/s/name`, `t.me/name/123` (инвайты `+` / `joinchat` отвергаются сразу с номерами строк до первого сетевого запроса).
- **Дневной лимит:** `contacts.resolveUsername` (~200/сутки, без батчинга) делится между `add`, `resolve` и `watch` и пишется в `tg_resolutions` без сохранения имён. Каналы уже в базе бесплатны (`--limit` считает запросы). `--seed`/`--kind` запрещены вместе с `--from-file`.
- **`--kind`:** `personal`, `aggregator`, `company`, `vacancies`, `media`, `community`, `event`.
- **`--reason`:** `not_it`, `adjacent`, `crypto`, `infobiz`, `ads`, `content_farm`, `other_scene`.

### Сбор истории и метаданные

```bash
uv run itgraph tg backfill --since 2026-01-01   # --limit, --delay (4.0с), --batch-size (100), --max-messages (2000; 0=без лимита)
uv run itgraph tg metadata --limit 50           # --delay (4.0с), --refresh
uv run itgraph tg channels --backfill           # посмотреть состояние курсоров
```

- **Неизменяемый сырой слой и приватность:** `tg_raw_messages` хранит ответы целиком как пришли, за исключением функции `without_people` в `tg/payload.py`, которая до записи вычищает аккаунты пользователей, упоминания по user ID и подписи авторов. Медиафайлы не скачиваются. Каждое JSON-значение, здесь и во всех остальных таблицах, записывается через `dump` в `db/payload.py`: эта функция удаляет символ NUL, который PostgreSQL не может хранить.
- **`--max-messages`:** постоянный потолок на канал (считая уже сохранённые посты), чтобы шумные агрегаторы не перекосили базу (дальнейший сбор в `watch` не ограничивается).
- **`metadata` отдельно:** `channels.getFullChannel` (описание и чат комментариев) тратит дневную квоту, тогда как `messages.getHistory` ограничен только частотой. Метаданные считаются свежими `channel_metadata_max_age_days` (30) дней.
- **Кэш сессии и флуд-лимиты:** `backfill` и `metadata` берут `access_hash` только из `itgraph.session` (`skipped` при отсутствии, без резолва по имени). Короткие `FloodWaitError` выжидаются; ожидания дольше `flood_abort_threshold` (1800с) сохраняют прогресс, печатают время возобновления и выходят с кодом 1. Все паузы ≥ `flood_sleep_threshold` (60с) пишутся в `tg_flood_events` с именем команды для контроля квот.
- **Настройки пауз (`.env`):** `pacing_jitter` (0.5), `pacing_long_pause_chance` (0.02), `pacing_long_pause_min`/`_max` (20/60с), `backfill_channel_pause_min`/`_max` (10/40с), `request_timeout_seconds` (180с, обязан превышать `flood_sleep_threshold`).
- **Статусы сбора:** `-`, `running`, `complete to YYYY-MM-DD`, `skipped` (нет username или кэша пира), `failed/permanent`, `failed/transient`.

### Слежение в реальном времени

```bash
uv run itgraph tg watch          # бесконечный цикл опроса
uv run itgraph tg watch-status   # отставание очереди и счётчики снимков (без блокировки сессии)
```

- **Эксклюзивный захват сессии:** каждая сетевая `tg`-команда берёт advisory lock в Postgres; перед `backfill`, `metadata`, `resolve` или `add` нужно остановить `watch`.
- **Опрос и снимки:** `messages.getHistory` одним запросом приносит и новые посты, и текущие счётчики по затухающему расписанию (15м, 30м, 1ч, 2ч, 4ч, 8ч, 24ч, 48ч). Пропущенные ранние снимки не догоняются — возраст всегда считается как `observed_at - published_at`. Более старые посты, ещё попадающие в окно, получают бесплатные поздние чтения по `watch_late_offsets_days` (`[3,4,5,7,10,14,21,30]`) до `watch_late_horizon_days` (35) для секции [Второе дыхание](#второе-дыхание).
- **Тихие часы:** опрос замирает ночью (`watch_quiet_from_hour`–`watch_quiet_to_hour`, 02:00–07:00 в `watch_timezone`; равные значения отключают).
- **Устойчивость:** длинный `FloodWait` сдвигает расписание, не роняя процесс. Отдельный сторож (`watch_stall_minutes`, 30) завершает процесс с ошибкой при зависании; зависшие запросы закрывают сокет по таймауту (`watch_reconnect_delay_seconds`, 30).
- **Фоновая работа (когда нет просроченных опросов):**
  1. *Новые сиды:* догружаются до `history_walk_since` (2025-07-24) по одной странице за тик в пределах `backfill_max_messages`.
  2. *Резолв растущих:* сперва каналы пар без имени для карточек семей, затем голова рейтинга [Растущих каналов](#растущие-каналы) с соблюдением `rising_resolve_gap_minutes` (20) и `resolution_cap` (10 суммарно по всем командам за 24ч); лимит тормозит только резолв, а ожидающие username никогда не логируются.
  3. *Комментарии:* выкачивает ветки из чатов обсуждений на 48ч и 7д (`COMMENTS_FIRST_AGE_HOURS`, `COMMENTS_SECOND_AGE_DAYS`) без авторов; недоступные чаты фиксируются в `tg_unreadable_chats`. При `COMMENTS_BACKFILL_ENABLED` добирает старые посты в пределах `COMMENTS_BACKFILL_DAILY_READS` (2 000/сутки).
- `watch` пишет только сырые сообщения и снимки; рёбра, бейзлайны, скоринг и оповещения запускаются отдельно.

### Граф: репосты и упоминания

```bash
uv run itgraph tg derive     # офлайн; повторить после resolve для создания рёбер упоминаний
uv run itgraph tg resolve    # ходит в сеть для очередей по ID и по username
```

`forward`-рёбра уже несут ID источника и создаются за один проход `derive` (`ON CONFLICT DO NOTHING`); `@username` и ссылки `t.me/...` знают только имя, поэтому сначала попадают в `tg_pending_mentions`, резолвятся через `resolve` и превращаются в рёбра на следующем `derive`.

В той же очереди ждёт и второй вид имён, который `derive` ставит туда после сообщений: каждая ссылка `t.me`, оставленная YouTube-каналом из инвентаря в статусе `seed` или `candidate` — среди ссылок на его странице или в его сохранённом описании, см. [Ссылки каналов](#ссылки-каналов), — которая называет по username канал, отсутствующий в инвентаре. Кто оставил ссылку, хранится в `tg_pending_link_sources`. Такое имя берётся раньше любого, которое было только упомянуто: в `tg resolve` — начиная с добавленного раньше остальных, а на такте цикла опроса — по одному за такт с соблюдением паузы и лимита резолва. Резолв тратит один публичный запрос, не читает сообщений и никуда не вступает, создавая запись `candidate` с источником обнаружения `youtube_link`; пользователь или бот за этим именем отмечается как `not a channel`, как и при упоминании, и из ответа ничего не сохраняется. Ссылка на канал, который уже есть в инвентаре, в очередь ничего не добавляет. Итоговая строка `derive` считает имена, вновь поставленные в очередь по таким ссылкам.

- **Параметры `tg derive`:** `--rebuild` (очищает `tg_edges`, `tg_pending_mentions`, источники упоминаний и источники ссылок, оставляя `tg_channels` и сырой слой — нужен, чтобы отклонённые каналы перестали давать рёбра), `--batch-size` (1000). Источники — каналы (не `is_chat`) в статусе `candidate`, `seed` или `maybe`; сервисные ссылки (`addlist`, `addstickers`, `joinchat`, `+...` и т.п.) и саморепосты отбрасываются; в альбомах ребро пишется на каждое сообщение (`grouped_id`).
- **Параметры `tg resolve`:** необязательный `TG_ID` (резолвит один ожидающий ID без префикса `-100`, не трогая очередь упоминаний), `--limit`, `--delay`, `--retry-failed`, `--min-sources`.
- **Очередь упоминаний:** `derive` хранит пары `(channel -> username)` с `first_referenced_at` / `last_referenced_at`, поэтому `resolve` сперва разбирает имена, упомянутые множеством каналов, а не висячие листья степени 1, и пропускает имена, уже существующие в `tg_channels`. Пользователи и боты отмечаются как `not a channel` без создания строк в инвентаре.

## YouTube

Все команды собраны в группе `itgraph yt` (`uv run itgraph yt --help`). Команды Data API работают через `YOUTUBE_API_KEY` (передаётся в заголовке, не в URL) напрямую без Telegram-сессии и прокси. Исключение — [Субтитры](#субтитры) и [Ссылки каналов](#ссылки-каналов), они идут через `itgraph-proxy-youtube`. Офлайн-команды (`quota`, `channels`, `mark`, разбор TSV) ключа не требуют.

### Ключ и квота

Дневной лимит проекта — 10 000 единиц (`channels.list`, `playlistItems.list`, `videos.list`, `channelSections.list`, `commentThreads.list` стоят по 1 единице за вызов, ошибки тоже списываются), сброс в полночь по тихоокеанскому времени. Каждый запрос сначала бронирует единицы в Postgres и повторяется до 2 раз (2с, 4с) при серверной ошибке/таймауте; ответ `quotaExceeded` закрывает весь соответствующий бакет до сброса.

| пул | дневной лимит | кто тратит |
|---|---|---|
| защитный буфер | 10% (1 000) | не тратится: запас на расхождение со счётчиком Google Console |
| резерв слежения | 4 000 | только `yt watch` |
| общий пул | 5 000 | `yt add`, `refresh`, `backfill`, `tg-lookup`, `mention-lookup`, `rising-lookups`, `offer-families` |
| пул поиска | 90 (`YOUTUBE_SEARCH_DAILY_QUOTA`) | только `yt search` (отдельный бакет Google на 100/сутки) |

Текущий расход и время сброса показывает `uv run itgraph yt quota`.

### Инвентарь, добавление, `refresh` и разметка

```bash
uv run itgraph yt add --from-file seeds.txt --limit 50 --failures failed.txt
uv run itgraph yt refresh
```

- **`yt add`:** принимает `@handle`, `handle`, `youtube.com/@handle`, `/channel/UC...`, `UC...`, `/user/NAME`; ссылки `/c/NAME`, голые custom URL и ссылки на видео/плейлисты отклоняются сразу до первого запроса. Каналы уже в базе бесплатны; ID батчатся по 50 за 1 единицу, хэндлы стоят по 1 единице. Новые записи попадают в `candidate` без изменения текущей разметки.
- **Модель обновления (`yt_raw_*`):** `yt_channels` хранит только ID и разметку; названия, хэндлы и описания лежат только в `yt_raw_channels` (обновляются старше `YOUTUBE_REFRESH_AFTER_DAYS`, 25 дней, по 50 на единицу; пропавшие каналы отмечаются `gone`). Кроме того, `yt refresh`:
  1. дописывает `yt_raw_channel_sections` раз в `YOUTUBE_SECTIONS_AFTER_DAYS` (7 дней) для фичеред-блоков (свежесть `youtube_answers_fresh_days`, 30);
  2. при включённом `YOUTUBE_BACKFILL_ENABLED` обновляет старые загрузки (29д–1г) раз в 25 дней и снимает поздние счётчики ежедневно до `youtube_late_daily_until_days` (120), затем раз в `youtube_late_weekly_interval_days` (7);
  3. читает до `COMMENTS_CAP` (50) веток комментариев по релевантности на 7-й и 28-й день (`YOUTUBE_COMMENTS_FIRST_AGE_DAYS`, `YOUTUBE_COMMENTS_SECOND_AGE_DAYS`) в пределах `YOUTUBE_COMMENTS_DAILY_UNITS` (3 000).

#### YouTube: review

```bash
mkdir -p ~/itgraph-review
scripts/on-host.sh yt review-export > ~/itgraph-review/batch.review.tsv
# разметить локально (не заменять табуляцию пробелами); ссылки на каналы — в последней колонке
scripts/on-host.sh yt review-apply - < ~/itgraph-review/batch.review.tsv
rm ~/itgraph-review/batch.review.tsv
```

- Выгружает неразмеченные `candidate` (`--status maybe` добавляет отложенные). Никогда не коммитьте `*.review.tsv`.
- Редактируемые колонки: `decision` (`seed`, `maybe`, `reject`, пусто = пропустить), `kind` (`personal`, `company`, `media`, `event`, `education`), `lang` (`en`, `ru`, `other`), `reason` (`not_it`, `adjacent`, `crypto`, `infobiz`, `ads`, `content_farm`, `consumer_tech`), `note` (свободный текст). Информационные колонки (`handle`, `title`, `subscribers`, `declared`, `link`, `source`) при применении игнорируются.
- **Валидация и конфликты:** `review-apply` работает по принципу «всё или ничего» при ошибках (пропущен kind/lang/reason, опечатка, пробелы вместо табов, устаревшие заголовки). Строки, размеченные вручную после экспорта, пропускаются как конфликты без перезаписи.
- **Точечные правки:** `uv run itgraph yt mark <UC...|@handle> --seed|--maybe|--reject ...` (неуказанные `--kind`/`--lang`/`--note` сохраняются; новый `--reject` без `--note` очищает заметку отклонения) и `uv run itgraph yt channels [--status seed]`.
- **Граница «IT»:** девлоги/движки и научпоп по CS/математике → `seed`; общий научпоп → `reject adjacent`; обзоры гаджетов и сборки ПК → `reject consumer_tech`; игры → `reject not_it`; «заработок на ИИ» → `reject infobiz`; безликие ИИ-каналы и перезаливы докладов → `reject content_farm`. IT-каналы на третьих языках берутся как `seed` с `lang other` (без оповещений).

### Опрос и история загрузок

```bash
uv run itgraph yt watch          # проход раз в 15 минут: поиск новых видео + снимки
uv run itgraph yt watch-status   # отслеживаемые видео, темп пула, источники находок за 7 дней
uv run itgraph yt backfill       # --whole, --limit; обход загрузок за год (yt backfill-status)
```

- **`yt watch`:** опрашивает все сиды (50/ед.), читает плейлист загрузок (`playlistItems.list`, 1/канал) только при изменении числа видео или раз в 24ч, и снимает видео (50/ед.) по расписанию (при обнаружении, 1ч, 2ч, 4ч, 8ч, 12ч, 18ч, 24ч, 36ч, 2д–5д, 7д, 10д, 14д, 21д, 28д; стримы считаются от фактического старта; тихих часов нет). При опережении темпа откладывает суточные проверки и чтения >7д; завершается с кодом **0**, если кончился пул/квота или блокировку держит другой проход.
- **`yt backfill`:** обходит 1 год (`YOUTUBE_BACKFILL_DAYS`, максимум `YOUTUBE_BACKFILL_MAX_VIDEOS` 1 000) до первого видео старше отсечки (считая аномалии `out_of_order`, `undated`, `not_returned` в `yt_backfill_walks`). Управляется `YOUTUBE_BACKFILL_ENABLED` и не трогает остаток `YOUTUBE_BACKFILL_GENERAL_FLOOR` (2 000) в общем пуле.

### Субтитры

`yt subtitles` скачивает дорожки с сайта YouTube через `yt-dlp` (без JS-рантайма и аккаунта) строго через `itgraph-proxy-youtube` — **не** через Data API.

```bash
uv run itgraph yt subtitles                 # плановый проход (останавливается по лимитам)
uv run itgraph yt subtitles --limit 3       # ручной проход (всё равно идёт в зачёт лимитов)
uv run itgraph yt subtitles --resume        # возобновить после остановки
uv run itgraph yt subtitles --skip VIDEO_ID # навсегда пропустить видео, падающее на маршруте
uv run itgraph yt subtitles <url_or_id>     # вывести сохранённые дорожки из БД
```

- **Какие дорожки сохраняются:** английская (`manual` > оригинальная `asr` > титры английского `dub`, либо fallback по языку канала при `en`/`ru`), а для русскоязычных видео также русский оригинал (`manual` > `asr`); автоперевод и чат стримов не берутся. Хранятся в `yt_raw_subtitles` с таймкодами.
- **Частота и темп:** на 48ч и 28д (`YOUTUBE_SUBTITLES_FIRST_AGE_HOURS`, `YOUTUBE_SUBTITLES_SECOND_AGE_DAYS`); свежие видео из `watch` идут раньше старого запаса, без сбоев и самые длинные — вперёд. Строго по одному видео с шагом `YOUTUBE_SUBTITLES_GAP_SECONDS` (3с) и потолками `YOUTUBE_SUBTITLES_RUN_VIDEOS` (150), `YOUTUBE_SUBTITLES_DAILY_VIDEOS` (по умолчанию `0`) и `YOUTUBE_SUBTITLES_MONTHLY_GIGABYTES` (250).
- **Остановка:** бот-проверка / 429 / 403 или 3 отказа подряд с разных каналов переводят проход в `halted` и блокируют все запуски до `--resume` (без ретраев и смены прокси). Недоступные видео (`private`/`removed` и т.п.) помечаются навсегда; спорные мульти-ASR дорожки падают на первом запуске и со второго откладываются (`verdict_failures >= 2` в `yt_subtitle_reads`, повтор через 28д).

### Ссылки каналов

`yt channel-links` читает ссылки, которые канал указывает на своей странице — свой Telegram, свой чат, родственные каналы, — которых Data API не отдаёт: по одному запросу на канал, через тот же движок и тот же выход, что и проход субтитров, **никогда** через Data API. Где настроен ключ YouTube, команду запускает ночная задача, также её запускают вручную; каждый канал читается один раз.

```bash
uv run itgraph yt channel-links --limit 3     # прочитать страницы трёх каналов: сначала сиды, затем по id
uv run itgraph yt channel-links <channel_id>   # вывести сохранённое по каналу, только из БД
```

- **Расписание:** CronJob `itgraph-yt-channel-links`, по умолчанию `20 3 * * *` (`itgraph_yt_channel_links_schedule`), читающий не более `itgraph_yt_channel_links_limit` (`50`) каналов за запуск. Где ключ не настроен, там нет выхода для чтения, и такая задача не создаётся.
- **Что хранится:** `yt_raw_channel_links` — название и адрес каждой ссылки в том виде, как их отдала страница, в её порядке, либо причина от YouTube, если он не отдал страницу (пропавший канал отвечает страницей с сообщением об ошибке). Канал читается один раз; ничто его не перечитывает.
- **Отложенные:** канал, на странице которого три запуска завершились ошибкой (`failed`), откладывается — ни один запуск больше его не запрашивает, итоговая строка каждого запуска считает такие каналы, а вывод по id сообщает, после скольких неудачных запусков он отложен и с каким последним текстом ошибки. Удерживает его строка в `yt_channel_link_failures`: вернуть канал в очередь можно удалением этой строки запросом от имени владельца БД.
- **Итоговая строка:** `due N, read N, linked N, telegram N, known N, new N, unknown N, invites N, shelved N, requests N, bytes N, complete|halted|failed` — `known` указывает на Telegram-канал из инвентаря, `new` — на такой, который не упомянут в описании самого канала, `unknown` — на username, отсутствующий в инвентаре, `invites` — на пригласительную ссылку, `shelved` — на отложенный канал. Ни один канал в строке не называется.
- **Остановка:** правила те же, что у субтитров. Чтения идут в месячный бюджет этого выхода; бот-проверка, 429, 403 или три отказа подряд на страницах каналов записываются среди запусков прохода и останавливают сбор и для субтитров, и для ссылок до `itgraph yt subtitles --resume`; страница, не принадлежащая этому каналу, завершает запуск со статусом `failed`, называя канал, а сам он остаётся в очереди — и на третьем таком завершении откладывается. Отказ является ответом самого YouTube и в этот счёт не идёт.
- **Переход по ссылкам:** ссылка на Telegram-канал или чат, которого нет в инвентаре, ставит его имя в очередь на резолв — см. [Граф: репосты и упоминания](#граф-репосты-и-упоминания). Ссылка на канал, который уже есть в инвентаре, предлагает пару между площадками — см. [Аффилированные каналы](#аффилированные-каналы).

### Саммари

`yt summarize` отправляет заголовок, описание и дорожку (приоритет EN, иначе RU) в OpenAI-совместимую модель (`YOUTUBE_SUMMARIES_BASE_URL`, `YOUTUBE_SUMMARIES_API_KEY`, `YOUTUBE_SUMMARIES_MODEL`, `YOUTUBE_SUMMARIES_REQUEST_EXTRA`) напрямую по `https://` TLS (без прокси), сохраняя пересказ до 120 слов (принимается до 3×) в `yt_video_summaries` для эмбеддингов.

```bash
uv run itgraph yt summarize                 # плановый проход
uv run itgraph yt summarize --limit 3       # ручной пилот (игнорирует потолки и таймаут прохода)
uv run itgraph yt summarize --resume        # снять блокировку halted
uv run itgraph yt summarize --retry VIDEO_ID
uv run itgraph yt summarize <url_or_id>     # вывести сохранённое саммари или отказ из БД
```

- **Темп и лимиты:** по одному видео (`YOUTUBE_SUMMARIES_GAP_SECONDS`, 1с), лимит на запуск `YOUTUBE_SUMMARIES_RUN_VIDEOS` (150) и `YOUTUBE_SUMMARIES_RUN_MINUTES` (40), суточный `YOUTUBE_SUMMARIES_DAILY_VIDEOS` и месячный `YOUTUBE_SUMMARIES_MONTHLY_TOKENS` (оба по умолчанию `0`). `YOUTUBE_SUMMARIES_BACKFILL_ENABLED` включает добор старого архива.
- **Статусы в `yt_summary_runs`:** `complete`, `rate_limited` (429; ждёт `YOUTUBE_SUMMARIES_RETRY_MINUTES` 30м или `Retry-After`; коды перегрузки `YOUTUBE_SUMMARIES_OVERLOAD_CODES` `1305` повторяются до 9×20с, а 3 видео подряд с исчерпанными повторами останавливают запуск как `rate_limited`), `halted` (401/403/`YOUTUBE_SUMMARIES_HALTING_CODES` — нужен `--resume`) и `failed` (ошибка маршрута/5xx после 2 повторов или 3 отказа подряд). Дорожки длиннее `YOUTUBE_SUMMARIES_MAX_CHARS` (600 000) или 400-е ошибки фиксируют отказ по видео (`--retry` сбрасывает).

### Упоминания и очереди кандидатов

```bash
uv run itgraph yt mentions --min-seeds 2        # офлайн-граф из описаний видео и фичеред-списков
uv run itgraph yt tg-lookup [--limit 5]         # резолв YouTube-ссылок из постов Telegram-сидов
uv run itgraph yt tg-candidates [--add]         # рейтинг и импорт кандидатов из Telegram
uv run itgraph yt rising-lookups                # плановый добор обоих lookup-потоков в суточном бюджете
```

- **Правила ссылок:** парсятся URL каналов/видео, а голые `@handle` — только если канал уже есть в инвентаре (отсекает шум X/Twitter). Отчёты с хэндлами (`yt mentions`, `yt *-candidates`) запускаются только интерактивно и никогда по расписанию.
- **Четыре очереди (набор до 500):** `yt tg-candidates` (`telegram`), `yt mention-candidates` (`mention`, после `yt mention-lookup`), `yt featured-candidates` (`featured`) и `yt search-candidates` (`search`, после `yt search --from-file ... [--type video|channel]`). Ответы кэшируются в `yt_raw_lookups` на `YOUTUBE_ANSWERS_FRESH_DAYS` (30) дней.

## Оповещения и бот

```bash
uv run itgraph tg alerts       # каскады репостов в Telegram (≥2 независимых семей)
uv run itgraph tg baselines    # суточные нормы каналов (04:30 МСК)
uv run itgraph tg score        # всплески Telegram (--replay --threshold 3.7 --since 7)
uv run itgraph yt baselines    # суточные нормы YouTube (05:30 МСК)
uv run itgraph yt score        # всплески YouTube (--replay --threshold 3.0 --comments-min 10 --since 7 --list --late-settled)
uv run itgraph bot             # демон доставки (под ролью itgraph_bot)
```

### Скоринг виральности

Обе площадки считают `expected = reference × factor × curve(age)` через лог-отношения (просмотры, реакции/репосты/лайки) и отрицательное биномиальное распределение для комментариев (минимум `10`, без фолбэка на старую историю):

| параметр / правило | Telegram | YouTube |
|---|---|---|
| порог по умолчанию | `alert_spike_z` (`3.7`) | `youtube_alert_spike_z` (`3.0`) |
| форматы и исключения | сиды без чатов; серии ≤`60с` и альбомы склеиваются на первый пост | short (≤`180с`) и long отдельно; стримы и `lang other` пропускаются |
| окно скоринга | 10м – 9.5ч | 3ч – 8.5д (11 интервалов) |
| эталон канала | медиана на 8ч по 20 новым постам (≥10, ≤90д, без тихих часов); фолбэк: зрелые 28–120д | медиана на 1д по 20 новым видео формата (≥10, ≤180д); фолбэк: зрелые 29–120д |
| схлопывание серии канала | `alert_spike_fold_hours` (`6ч`) | `youtube_alert_spike_fold_hours` (`24ч`) |

Один пост/видео даёт не более одного оповещения по максимальному z. Свежесть каскадов и скоринга зависит от `tg derive` и ежедневных `baselines`.

### Бот

`itgraph bot` читает очереди из Postgres и шлёт через Bot API (без MTProto и прокси) в одну супергруппу `alert_chat_id` с тремя топиками (`telegram_alert_topic`, `youtube_alert_topic_en`, `youtube_alert_topic_ru`; задаются только все четыре вместе; каналы с `lang other` закрываются без отправки). Для работы `/status` в групповых топиках отключите privacy mode в BotFather.

- **Учёт по каждому топику отдельно:** свой дневной лимит (`alert_daily_cap` 20, `youtube_alert_daily_cap` 10), тихие часы (02:00–07:00), утренний дайджест в 09:00 частями (отложенные оповещения ждут именно дайджеста) и итоговая сводка за день при начале тихих часов (`bot_daily_summaries`).
- **Редактирование на месте (только для одиночных сообщений, не дайджестов):** добавляет кнопку **«👄 Топ комментариев»** после загрузки комментариев (нажатие отвечает топом); для YouTube один раз дописывает в текст позже сгенерированное саммари.
- **Роли в БД:** `itgraph_bot` может обновлять только статусы доставки и клики по карточкам (без прав записи в `tg_channels`, `yt_channels`, сырые слои и очереди скоринга). Миграция создаёт роль без пароля — задайте его вручную: `ALTER ROLE itgraph_bot LOGIN PASSWORD '...';`. Мониторинг (`itgraph_metrics`) и роль чтения (`itgraph_reader`) описаны в [`deploy/runbook.md`](../../deploy/runbook.md).

## Списки недели

```bash
uv run itgraph tg weekly [--preview] [--week YYYY-MM-DD]
uv run itgraph yt weekly [--preview] [--week YYYY-MM-DD]
```

Отбирает топ-`10` каналов за закрытую неделю Пн–Пн МСК (на YouTube отдельно по языкам; порог `youtube_weekly_list_z` `2.0` на YT, `alert_spike_z` на TG), оценивая каждый снимок по бейзлайну, актуальному в момент снятия. Пустая неделя всё равно отправляет уведомление; доставка бьётся на части и игнорирует лимиты и тихие часы.

#### Второе дыхание

Секция внутри списка недели для старых публикаций, скорость просмотров которых за неделю ускорилась ≥`3x` относительно предыдущей недели (или возобновила рост с нуля) и дала прирост ≥`0.5` от нормы канала (`tg_weekly_revivals` / `yt_weekly_revivals`, до `5` записей, только просмотры; длинные видео до `365д` на YT, посты до `35д` на TG). Сейчас работает в **теневом режиме** (`weekly_second_wind_enabled` / `youtube_weekly_second_wind_enabled` выключены: печатается в `--preview`, но скрыто в боте). Включение и смена порогов — только через релиз в `config.py`, не параметрами роли.

## Растущие каналы

```bash
uv run itgraph tg rising            # рейтинг candidate/maybe и ожидающих упоминаний
uv run itgraph yt rising [--top N]   # рейтинг отсутствующих в базе каналов из TG-ссылок, YT-описаний и фичеред
uv run itgraph tg offer [--preview]
uv run itgraph yt offer [--preview]
uv run itgraph apply-reviews         # переносит решения кнопок бота в инвентарь
```

Поднимаются каналы, на которые за последние `rising_window_days` (`14`) дней сослались ≥ `rising_min_families` (`2`) независимых семей сидов (исключая собственную семью; на YouTube семья, объединённая через обе площадки, считается одной); при равенстве выше более свежие. Ежедневные `offer`-задачи отбирают верхушку по разу на канал (`5` в TG, `3` в YT; `yt offer` сразу создаёт `candidate` и при наличии ключа забирает метаданные за 1 единицу) и отдают карточки боту. `itgraph-detect` каждые 15 минут прогоняет `apply-reviews` (не перезаписывая ручную разметку). `tg rising` и `yt rising` нельзя ставить в CronJob (логи хранят имена/названия).

## Аффилированные каналы

```bash
uv run itgraph affiliates [--source tg|yt|cross|all] [--any-status] [--min-token-coverage 0.6]
uv run itgraph family tg:@main tg:@podcast [--reject | --withdraw]
uv run itgraph family yt:@a yt:@b yt:@c [--reject-token TOK | --reject-all]
uv run itgraph family tg:@main yt:@main [--reject | --withdraw]
uv run itgraph offer-families [--source tg|yt|cross|all]
```

`affiliates` печатает отчёт запрошенного источника — Telegram, YouTube, пар между площадками или все три без `--source` (сначала Telegram, последними — пары между площадками). Каждый параметр сохраняет прежнее имя от команды своей площадки: общий передаётся в каждый читающий его отчёт, а читаемый одним отчётом отклоняется под источником, который его не читает (в его справке указан этот отчёт). `family` принимает каналы в виде `tg:@name`, `yt:@handle` или по id; имя без префикса (`@name`) принимается, если оно есть только в одном из инвентарей, и отклоняется, если встречается в обоих, пока площадка не указана явно. В одном вызове можно перечислить каналы обеих площадок, и записывается каждая пара между ними: два канала одной площадки — в её пары, канал Telegram с каналом YouTube — в пары между площадками. `--reject` и `--withdraw` принимают по два канала (с одной площадки или по одному с каждой). `--reject-token` относится только к YouTube, а `--reject-all` один раз спрашивает подтверждение, перечисляя, сколько пар ждёт разбора в каждом списке — Telegram, YouTube и между площадками, — и отклоняет показанные пары во всех трёх.

Находит пары каналов одного автора внутри **Telegram** (ссылка в описании, подписанный хэндл в био, общий токен, концентрация исходящих рёбер, взаимный репостинг), внутри **YouTube** (ссылка в описании, общий токен, подтверждённый токен) и **между площадками** (ссылка в описании в любую сторону — на YouTube ссылка из списка на странице канала учитывается так же, как ссылка из описания, — одинаковый хэндл, одинаковое название, общий токен, собственные посты семьи Telegram, часто ссылающиеся на один канал YouTube — не менее `--min-link-posts` (`10`) постов за `--min-link-days` (`10`) дней и от `--min-link-share` (`0.7`) среди постов, называющих какой-либо канал, — и сохранённые видео канала, ссылающиеся на один канал Telegram в `--min-videos` (`5`) и более видео, причём ссылка на чат обсуждений засчитывается за сам канал). Подтверждения через `family` записывают попарные рёбра в `tg_affiliation_candidates`, `yt_affiliation_candidates` или `affiliation_candidates` — по площадкам пары. Представление `channel_families` — это компоненты связности по всем трём таблицам с площадкой рядом с каждым каналом; `tg_channel_families` и `yt_channel_families` — его проекции на одну площадку, поэтому семья Telegram и семья YouTube становятся одной семьёй, как только их связывает подтверждённая пара (`family_key` — метка компоненты, её наименьший ID без выделения «главного» канала). В аналитике внутрисемейные репосты исключаются через `COALESCE(f.family_key, c.tg_id)`.

Общий токен читается из обоих имён канала — username и названия в Telegram, хэндла и названия на YouTube — и предлагает пару только в одном из них за раз: два username или два названия, два хэндла или два названия, а между площадками — username с хэндлом или название с названием, но никогда разные имена друг с другом. Пара предлагается, если у двух имён есть два общих токена либо если один токен составляет не менее `--min-token-coverage` (`0.6`) от каждого имени; слово внутри двух более длинных имён ничего не предлагает. Токен, встречающийся более чем у `--max-token-channels` (`3`) каналов — для пар между площадками порог проверяется на любой из них по отдельности, — считается темой и ничего не предлагает, а в Telegram собственный чат обсуждений канала токенов не несёт. В свидетельствах отчёта указывается, где нашёлся токен: `token:username:x/2`, `token:title:x/2`, `token:handle:x/2`.

Показываются и предлагаются только пары с сидом хотя бы с одной стороны — в каждом списке; `--any-status` выводит остальные, пока их предлагает какой-либо сигнал. Скрытая пара, которую больше не предлагает ни один сигнал, удаляется не включившим её запуском, а пара с принятым решением не удаляется никогда.

Пара между площадками связывает канал Telegram и канал YouTube. `affiliates --source cross` выводит её одной строкой — канал Telegram по username, канал YouTube по названию, — а строкой ниже даёт команду подтверждения `itgraph family tg:@name yt:@handle`. Свидетельства идут по одной колонке на сработавший сигнал: `description:<direction>` для ссылки в описании YouTube-канала, `links:<direction>` для ссылки из списка на его странице и `description+links:<direction>`, если она есть в обоих местах, `handle:same`, `title:same`, `token:<field>:<token>/<carriers>=<coverage>`, `links:<posts> posts/<days> days=<share>` и `videos:<n>`, с добавлением `, <m> through a chat`, если видео ссылаются на чат обсуждений. Канал YouTube, которого ещё нет в инвентаре, выводится по id, без хэндла и статуса; именно подтверждение пары создаёт его запись в статусе `candidate` с источником обнаружения `affiliation`, а отклонение пары ничего не создаёт.

Фоновая `offer-families` шлёт боту карточки **«🌳 Возможно, семья»** для пар запрошенных источников (никогда не ставится в расписание с отчётами); карточка пары между площадками уходит в топик Telegram на тех же правилах, что и карточки площадок, и показывает, что именно объединит подтверждение с каждой стороны — один канал или семью с числом каналов в ней — и почему пара предложена, перечисляя каждый сработавший сигнал с его замерами; часть про ссылку указывает, какой канал сослался на какой и, если это сделал YouTube-канал, где именно — в его описании или в списке ссылок на странице. Подтверждение пары с `candidate` сразу выдаёт карточку разметки канала, а `apply-reviews` применяет решения по семьям раньше решений по растущим каналам — так же и для пар между площадками, выводя каждый источник отдельной строкой.

## Топ комментариев: `comments`

```bash
uv run itgraph comments "https://t.me/some_channel/1234" [--limit 3]
uv run itgraph comments "https://www.youtube.com/watch?v=..."
```

Офлайн-вывод топа сохранённых комментариев: `ceil(COMMENTS_SHARE * C)` в границах `COMMENTS_FLOOR`..`COMMENTS_CAP` (10..50), сортировка по реакциям и возрасту в Telegram и по релевантности на YouTube.

## Эмбеддинги текста: `embed` и `search`

```bash
uv run itgraph embed                              # ночная достройка векторов (только БД)
uv run itgraph search "why do pods get evicted" [--source tg|yt|all] [--top 5]
```

Векторизует посты Telegram, заголовки и описания видео YouTube, их саммари и чанки английских/русских субтитров (~150с речи на чанк в `yt_subtitle_chunk_embeddings`) встроенной в образ моделью `intfloat/multilingual-e5-small`. `search` ранжирует все векторы в памяти по косинусному сходству (одноязычные совпадения чуть выше при кросс-платформенном поиске — для точной выборки используйте `--source`).
