from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from itgraph.config import ProxyType, Settings

# Deliberately not shaped like a real api_hash (32 lowercase hex): a secret
# scanner cannot tell a fake one from the real thing, so the fake has to be
# obviously fake — to gitleaks and to a reviewer alike.
API_HASH = "test-api-hash"

VALID_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@localhost:5432/db",
    "TELEGRAM_API_ID": "12345",
    "TELEGRAM_API_HASH": API_HASH,
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Exactly ``VALID_ENV``, and provably nothing else.

    Every other setting is cleared rather than left standing. ``build()``
    passes ``_env_file=None`` so the file cannot leak in, but that says
    nothing about the *environment*, and pydantic-settings reads it
    either way — so a `TELEGRAM_BOT_TOKEN` exported in a shell, or loaded
    from `.env` by `conftest`, used to reach the tests that assert an
    optional setting is unset and fail them. Derived from the model's own
    fields, so a setting added later is cleared without anyone
    remembering to add it here.
    """
    for name in Settings.model_fields:
        if name.upper() not in VALID_ENV:
            monkeypatch.delenv(name.upper(), raising=False)
    for key, value in VALID_ENV.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


def build() -> Settings:
    # _env_file=None so a developer's real .env never leaks into a test.
    return Settings(_env_file=None)


def test_reads_environment(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.telegram_api_id == 12345
    assert settings.telegram_session == Path("itgraph.session")
    assert settings.device_model


def test_api_hash_is_not_printed(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert API_HASH not in repr(settings)
    assert settings.telegram_api_hash.get_secret_value() == API_HASH


def test_database_url_must_be_postgres(env: pytest.MonkeyPatch) -> None:
    env.setenv("DATABASE_URL", "mysql://u:p@localhost/db")
    with pytest.raises(ValidationError):
        build()


def test_half_a_pair_of_credentials_fails_loudly(
    env: pytest.MonkeyPatch,
) -> None:
    env.delenv("TELEGRAM_API_HASH")
    with pytest.raises(ValidationError, match="needed together"):
        build()


def test_a_workload_without_telegram_credentials_loads(
    env: pytest.MonkeyPatch,
) -> None:
    """The bot, the exporter and the analysis passes never connect."""
    env.delenv("TELEGRAM_API_ID")
    env.delenv("TELEGRAM_API_HASH")

    settings = build()

    assert settings.telegram_api_id is None
    assert settings.telegram_api_hash is None


def test_blank_credentials_are_no_credentials(
    env: pytest.MonkeyPatch,
) -> None:
    """`.env.example` writes both lines with nothing after them."""
    env.setenv("TELEGRAM_API_ID", "")
    env.setenv("TELEGRAM_API_HASH", "")

    settings = build()

    assert settings.telegram_api_id is None
    assert settings.telegram_api_hash is None


def test_new_seeds_are_walked_to_the_inventory_s_depth(
    env: pytest.MonkeyPatch,
) -> None:
    settings = build()

    assert settings.history_walk_since == datetime(2025, 7, 24, tzinfo=UTC)


def test_a_walk_depth_without_a_zone_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """Read in whose zone? The walk compares it with Telegram's UTC dates."""
    env.setenv("HISTORY_WALK_SINCE", "2025-07-24T00:00:00")
    with pytest.raises(ValidationError, match="timezone"):
        build()


def test_a_walk_depth_in_the_future_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """It would end every walk at once and record it complete."""
    env.setenv("HISTORY_WALK_SINCE", "2999-01-01T00:00:00Z")
    with pytest.raises(ValidationError, match="in the future"):
        build()


def test_a_sample_outside_the_horizon_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """A sample past the horizon could never be taken.

    A post old enough to be due for it is already too old to be read, so
    the entry would sit in the configuration doing nothing. Refused at
    import rather than discovered as a gap in the data weeks later.
    """
    env.setenv("WATCH_HORIZON_HOURS", "48")
    env.setenv("WATCH_SAMPLE_OFFSETS", "[15,2880]")
    with pytest.raises(ValidationError, match="past the horizon"):
        build()


def test_unsorted_sample_offsets_are_refused(env: pytest.MonkeyPatch) -> None:
    """The schedule takes the first offset past a post's age.

    Out of order, that silently skips every entry after a larger one.
    """
    env.setenv("WATCH_SAMPLE_OFFSETS", "[60,15,120]")
    with pytest.raises(ValidationError, match="ascending"):
        build()


def test_an_empty_sample_schedule_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("WATCH_SAMPLE_OFFSETS", "[]")
    with pytest.raises(ValidationError, match="empty"):
        build()


def test_an_inverted_idle_clamp_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("WATCH_IDLE_MIN_MINUTES", "600")
    env.setenv("WATCH_IDLE_MAX_MINUTES", "30")
    with pytest.raises(ValidationError, match="watch_idle_min_minutes"):
        build()


# Not a plausible password: `tests/` is deliberately not excluded from
# the gitleaks hook, so a realistic-looking fake would trip it — and the
# fix is an obviously fake value, not an exclude.
PROXY_PASSWORD = "test-proxy-password"

PROXY_ENV = {
    "PROXY_TYPE": "socks5",
    "PROXY_HOST": "proxy.invalid",
    "PROXY_PORT": "1080",
}


def test_no_proxy_is_the_default(env: pytest.MonkeyPatch) -> None:
    """Unset means a direct connection: what a laptop wants."""
    settings = build()
    assert settings.proxy_host is None
    assert settings.proxy_type is None


def test_a_complete_proxy_is_accepted(env: pytest.MonkeyPatch) -> None:
    for key, value in PROXY_ENV.items():
        env.setenv(key, value)
    settings = build()

    assert settings.proxy_type is ProxyType.SOCKS5
    assert settings.proxy_host == "proxy.invalid"
    assert settings.proxy_port == 1080
    # Credentials are optional: plenty of proxies take none.
    assert settings.proxy_username is None
    assert settings.proxy_password is None


def test_proxy_credentials_are_accepted(env: pytest.MonkeyPatch) -> None:
    for key, value in PROXY_ENV.items():
        env.setenv(key, value)
    env.setenv("PROXY_USERNAME", "collector")
    env.setenv("PROXY_PASSWORD", PROXY_PASSWORD)
    settings = build()

    assert settings.proxy_username == "collector"
    assert settings.proxy_password is not None
    assert settings.proxy_password.get_secret_value() == PROXY_PASSWORD


def test_the_proxy_password_is_not_printed(env: pytest.MonkeyPatch) -> None:
    """On the same footing as the api hash."""
    for key, value in PROXY_ENV.items():
        env.setenv(key, value)
    env.setenv("PROXY_PASSWORD", PROXY_PASSWORD)

    assert PROXY_PASSWORD not in repr(build())


def test_an_unsupported_proxy_type_is_refused(env: pytest.MonkeyPatch) -> None:
    """Refused here rather than by Telethon at the first connection."""
    for key, value in PROXY_ENV.items():
        env.setenv(key, value)
    env.setenv("PROXY_TYPE", "mtproxy")

    with pytest.raises(ValidationError, match="proxy_type"):
        build()


def test_a_host_without_a_port_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("PROXY_TYPE", "socks5")
    env.setenv("PROXY_HOST", "proxy.invalid")

    with pytest.raises(ValidationError, match="proxy_port"):
        build()


def test_a_host_without_a_type_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("PROXY_HOST", "proxy.invalid")
    env.setenv("PROXY_PORT", "1080")

    with pytest.raises(ValidationError, match="proxy_type"):
        build()


def test_a_port_without_a_host_is_refused(env: pytest.MonkeyPatch) -> None:
    """The dangerous half of a partial configuration.

    A host without a port fails loudly at the connection; a port without
    a host would connect directly while every setting around it says the
    connection is proxied.
    """
    env.setenv("PROXY_TYPE", "socks5")
    env.setenv("PROXY_PORT", "1080")

    with pytest.raises(ValidationError, match="without proxy_host"):
        build()


def test_credentials_without_a_host_are_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("PROXY_USERNAME", "collector")
    env.setenv("PROXY_PASSWORD", PROXY_PASSWORD)

    with pytest.raises(ValidationError, match="without proxy_host") as caught:
        build()

    # The message names what is set, so the operator can see which of
    # the values needs removing — and never the password itself.
    assert "proxy_username" in str(caught.value)
    assert PROXY_PASSWORD not in str(caught.value)


def test_a_deadline_under_the_flood_sleep_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """The two settings are in different sections and must agree.

    Telethon sleeps a wait shorter than `flood_sleep_threshold` inside
    the request, so a deadline below it would abandon a rate-limit wait
    the project has decided to take — turning "we always wait" into "we
    wait unless the waiting works".
    """
    env.setenv("REQUEST_TIMEOUT_SECONDS", "30")
    env.setenv("FLOOD_SLEEP_THRESHOLD", "60")
    with pytest.raises(ValidationError, match="flood_sleep_threshold"):
        build()


def test_a_deadline_above_the_flood_sleep_is_accepted(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("REQUEST_TIMEOUT_SECONDS", "90")
    env.setenv("FLOOD_SLEEP_THRESHOLD", "60")
    assert build().request_timeout_seconds == 90


# Spelled out in words for the same reason as the api hash: a real key
# starts `AIza`, and a fake that looked like one would cost gitleaks and a
# reviewer the ability to tell them apart.
YOUTUBE_KEY = "test-youtube-api-key"


def test_youtube_key_is_optional(env: pytest.MonkeyPatch) -> None:
    """A machine without the key still runs Telegram and the bot."""
    assert build().youtube_api_key is None


def test_an_empty_youtube_key_is_no_key(env: pytest.MonkeyPatch) -> None:
    """The line `.env.example` and the deploy template leave blank."""
    env.setenv("YOUTUBE_API_KEY", "")
    assert build().youtube_api_key is None


def test_youtube_key_is_not_printed(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_API_KEY", YOUTUBE_KEY)
    settings = build()
    assert YOUTUBE_KEY not in repr(settings)
    assert settings.youtube_api_key is not None
    assert settings.youtube_api_key.get_secret_value() == YOUTUBE_KEY


def test_any_refresh_age_is_accepted(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_REFRESH_AFTER_DAYS", "60")
    assert build().youtube_refresh_after_days == 60


def test_caps_leaving_the_general_pool_nothing_are_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_API_KEY", YOUTUBE_KEY)
    env.setenv("YOUTUBE_QUOTA_MARGIN", "0.5")
    env.setenv("YOUTUBE_WATCH_RESERVE", "5000")

    with pytest.raises(
        ValidationError, match="youtube_watch_reserve"
    ) as caught:
        build()

    assert "youtube_quota_margin" in str(caught.value)
    assert YOUTUBE_KEY not in str(caught.value)


def test_the_late_ages_default_load(env: pytest.MonkeyPatch) -> None:
    """Eight ages from 3 to 30 days, inside a late horizon of 35."""
    settings = build()
    assert settings.watch_late_offsets_days == (3, 4, 5, 7, 10, 14, 21, 30)
    assert settings.watch_late_horizon_days == 35


def test_unsorted_late_ages_are_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("WATCH_LATE_OFFSETS_DAYS", "[4,3]")
    with pytest.raises(ValidationError, match="ascending"):
        build()


def test_a_late_age_inside_the_tracking_horizon_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """Two days is 48 hours, inside the 49 the schedule still reads."""
    env.setenv("WATCH_LATE_OFFSETS_DAYS", "[2,3]")
    with pytest.raises(ValidationError) as caught:
        build()
    assert "watch_late_offsets_days" in str(caught.value)
    assert "watch_horizon_hours" in str(caught.value)


def test_a_late_horizon_at_the_last_late_age_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("WATCH_LATE_HORIZON_DAYS", "30")
    with pytest.raises(ValidationError) as caught:
        build()
    assert "watch_late_offsets_days" in str(caught.value)
    assert "watch_late_horizon_days" in str(caught.value)


def test_no_late_ages_turn_late_readings_off(env: pytest.MonkeyPatch) -> None:
    env.setenv("WATCH_LATE_OFFSETS_DAYS", "[]")
    assert build().watch_late_offsets_days == ()


def test_the_late_reading_tiers_default_load(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.youtube_late_daily_until_days == 120
    assert settings.youtube_late_weekly_interval_days == 7


def test_a_daily_tier_inside_the_loop_s_horizon_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_LATE_DAILY_UNTIL_DAYS", "29")
    with pytest.raises(ValidationError) as caught:
        build()
    assert "youtube_late_daily_until_days" in str(caught.value)
    assert "youtube_watch_horizon_days" in str(caught.value)


def test_a_weekly_interval_under_a_day_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_LATE_WEEKLY_INTERVAL_DAYS", "0")
    with pytest.raises(ValidationError, match="youtube_late_weekly_interval"):
        build()


def test_the_comment_settings_default_load(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.comments_first_age_hours == 48
    assert settings.comments_second_age_days == 7
    assert settings.youtube_comments_first_age_days == 7
    assert settings.youtube_comments_second_age_days == 28
    assert settings.comments_backfill_enabled is False
    assert settings.comments_backfill_daily_reads == 2_000
    assert settings.youtube_comments_daily_units == 3_000
    assert settings.comments_share == 0.25
    assert settings.comments_floor == 10
    assert settings.comments_cap == 50


def test_a_telegram_second_reading_before_the_first_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """One day is 24 hours, not past the 48 the first reading waits for."""
    env.setenv("COMMENTS_SECOND_AGE_DAYS", "1")
    with pytest.raises(ValidationError, match="comments_first_age_hours"):
        build()


def test_a_youtube_second_reading_at_the_first_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_COMMENTS_SECOND_AGE_DAYS", "7")
    with pytest.raises(
        ValidationError, match="youtube_comments_first_age_days"
    ):
        build()


def test_a_floor_above_the_cap_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("COMMENTS_FLOOR", "60")
    with pytest.raises(ValidationError, match="comments_cap"):
        build()


def test_a_share_above_one_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("COMMENTS_SHARE", "1.5")
    with pytest.raises(ValidationError, match="comments_share"):
        build()


def test_a_cap_past_the_api_page_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("COMMENTS_CAP", "120")
    with pytest.raises(ValidationError, match="comments_cap"):
        build()


def test_the_youtube_schedule_defaults_load(env: pytest.MonkeyPatch) -> None:
    """Seventeen readings from an hour to four weeks, inside 29 days."""
    settings = build()
    offsets = settings.youtube_watch_sample_offsets
    assert (offsets[0], offsets[-1], len(offsets)) == (60, 28 * 24 * 60, 17)
    assert settings.youtube_watch_horizon_days == 29


def test_a_youtube_horizon_at_the_last_reading_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """The same unreachable reading Telegram's validator refuses."""
    env.setenv("YOUTUBE_WATCH_HORIZON_DAYS", "28")

    with pytest.raises(ValidationError) as caught:
        build()

    assert "youtube_watch_sample_offsets" in str(caught.value)
    assert "youtube_watch_horizon_days" in str(caught.value)


def test_unsorted_youtube_offsets_are_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_WATCH_SAMPLE_OFFSETS", "[120,60]")
    with pytest.raises(ValidationError, match="ascending"):
        build()


def test_an_empty_youtube_schedule_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_WATCH_SAMPLE_OFFSETS", "[]")
    with pytest.raises(ValidationError, match="empty"):
        build()


def test_the_default_caps_leave_five_thousand(env: pytest.MonkeyPatch) -> None:
    """10,000 less a 10% margin less the poll loop's 4,000."""
    from itgraph.yt_quota import general_cap

    settings = build()
    assert settings.youtube_watch_reserve == 4_000
    assert (
        general_cap(
            settings.youtube_daily_quota,
            settings.youtube_quota_margin,
            settings.youtube_watch_reserve,
        )
        == 5000
    )


def test_the_default_search_cap_is_ninety(env: pytest.MonkeyPatch) -> None:
    """Google's 100 calls a day less the same 10% margin."""
    from itgraph.yt_quota import search_cap

    settings = build()
    assert settings.youtube_search_daily_quota == 100
    assert (
        search_cap(
            settings.youtube_search_daily_quota, settings.youtube_quota_margin
        )
        == 90
    )


def test_a_margin_that_leaves_search_nothing_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """A margin the general pool survives — 500 left of 10,000 — and
    the one search call does not."""
    env.setenv("YOUTUBE_SEARCH_DAILY_QUOTA", "1")
    env.setenv("YOUTUBE_QUOTA_MARGIN", "0.55")

    with pytest.raises(
        ValidationError, match="youtube_search_daily_quota"
    ) as caught:
        build()

    assert "youtube_quota_margin" in str(caught.value)


# --- the YouTube history walk ------------------------------------------


def test_the_backfill_defaults_load(env: pytest.MonkeyPatch) -> None:
    """Off, a year deep, a thousand a channel, two thousand left over."""
    settings = build()
    assert settings.youtube_backfill_enabled is False
    assert settings.youtube_backfill_days == 365
    assert settings.youtube_backfill_max_videos == 1000
    assert settings.youtube_backfill_general_floor == 2000


def test_a_backfill_depth_at_the_horizon_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """Everything inside the horizon is the poll loop's to store."""
    env.setenv("YOUTUBE_BACKFILL_DAYS", "29")

    with pytest.raises(ValidationError) as caught:
        build()

    assert "youtube_backfill_days" in str(caught.value)
    assert "youtube_watch_horizon_days" in str(caught.value)


def test_a_backfill_floor_at_the_general_cap_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """A floor of the whole pool stops every walk before its first request."""
    env.setenv("YOUTUBE_BACKFILL_GENERAL_FLOOR", "6000")

    with pytest.raises(ValidationError) as caught:
        build()

    assert "youtube_backfill_general_floor" in str(caught.value)
    assert "youtube_watch_reserve" in str(caught.value)


def test_a_negative_backfill_ceiling_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_BACKFILL_MAX_VIDEOS", "-1")
    with pytest.raises(ValidationError, match="youtube_backfill_max_videos"):
        build()


def test_a_zero_backfill_ceiling_is_accepted(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_BACKFILL_MAX_VIDEOS", "0")
    assert build().youtube_backfill_max_videos == 0


# --- where the PostgreSQL tools run ----------------------------------


def test_the_container_is_named_by_default(env: pytest.MonkeyPatch) -> None:
    """The Mac: Postgres in Compose, the tools through `docker exec`."""
    assert build().postgres_container == "itgraph-postgres"


def test_an_empty_container_is_no_container(env: pytest.MonkeyPatch) -> None:
    """The line the deploy template leaves blank on the collection host.

    There the tools run from the application image as local processes;
    an empty value read literally would be a container name on a host
    that runs no Docker.
    """
    env.setenv("POSTGRES_CONTAINER", "")
    assert build().postgres_container is None


# --- off-site copies --------------------------------------------------
#
# Spelled out in words for the same reason as the api hash: a real B2
# application key is a long opaque string, and a fake that looked like
# one would cost gitleaks and a reviewer the ability to tell them
# apart. The recipient is not a secret at all, so any obviously not-real
# value will do.
B2_ENV = {
    "B2_KEY_ID": "test-b2-key-id",
    "B2_APPLICATION_KEY": "test-b2-app-key",
    "BACKUP_AGE_RECIPIENT": "test-age-recipient",
}


def test_five_premigration_dumps_are_kept_by_default(
    env: pytest.MonkeyPatch,
) -> None:
    assert build().backup_keep_premigration == 5


def test_keeping_no_premigration_dump_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """Pruning keeps the newest `keep`: zero would delete the dump just
    taken, before the migration it was taken for has run."""
    env.setenv("BACKUP_KEEP_PREMIGRATION", "0")

    with pytest.raises(ValidationError, match="backup_keep_premigration"):
        build()


def test_no_offsite_configuration_is_the_default(
    env: pytest.MonkeyPatch,
) -> None:
    """The operator's machine: no off-site pass, none of it set."""
    settings = build()
    assert settings.b2_key_id is None
    assert settings.b2_application_key is None
    assert settings.backup_age_recipient is None


def test_a_complete_offsite_configuration_is_accepted(
    env: pytest.MonkeyPatch,
) -> None:
    """The collection host: every verified scheduled dump leaves, encrypted."""
    for key, value in B2_ENV.items():
        env.setenv(key, value)
    settings = build()

    assert settings.b2_key_id == "test-b2-key-id"
    assert settings.backup_age_recipient == "test-age-recipient"
    assert settings.b2_application_key is not None
    assert settings.b2_application_key.get_secret_value() == "test-b2-app-key"


def test_the_offsite_key_is_not_printed(env: pytest.MonkeyPatch) -> None:
    """On the same footing as the api hash."""
    for key, value in B2_ENV.items():
        env.setenv(key, value)

    assert "test-b2-app-key" not in repr(build())


@pytest.mark.parametrize("only", sorted(B2_ENV))
def test_a_partial_offsite_configuration_is_refused(
    env: pytest.MonkeyPatch, only: str
) -> None:
    """The symptom of one value left out is not an error.

    It is a backup run that skips its off-site pass and reports
    success, for as long as nobody looks at the bucket — so everything
    in between "all set" and "none set" is a typo, refused at load.
    """
    env.setenv(only, B2_ENV[only])

    with pytest.raises(ValidationError) as caught:
        build()

    # The message names what is missing — never the value that is set.
    message = str(caught.value)
    for name in B2_ENV:
        if name != only:
            assert name.lower() in message
    assert B2_ENV[only] not in message


ALERT_CHAT = {
    "ALERT_CHAT_ID": "-100000000000017",
    "TELEGRAM_ALERT_TOPIC": "10",
    "YOUTUBE_ALERT_TOPIC_EN": "11",
    "YOUTUBE_ALERT_TOPIC_RU": "12",
}


def test_alerts_are_off_by_default(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.alert_chat_id is None
    assert settings.telegram_alert_topic is None
    assert settings.youtube_alert_daily_cap == 10


def test_the_chat_with_all_its_topics_loads(env: pytest.MonkeyPatch) -> None:
    for key, value in ALERT_CHAT.items():
        env.setenv(key, value)

    settings = build()

    assert settings.alert_chat_id == -100000000000017
    assert (
        settings.telegram_alert_topic,
        settings.youtube_alert_topic_en,
        settings.youtube_alert_topic_ru,
    ) == (
        10,
        11,
        12,
    )


@pytest.mark.parametrize("left_out", sorted(ALERT_CHAT))
def test_the_chat_without_all_its_topics_is_refused(
    env: pytest.MonkeyPatch, left_out: str
) -> None:
    """Half a chat's topics would strand one audience's messages, and a
    topic without the chat names a topic of nothing."""
    for key, value in ALERT_CHAT.items():
        if key != left_out:
            env.setenv(key, value)

    with pytest.raises(ValidationError) as caught:
        build()

    assert left_out.lower() in str(caught.value)


def test_blank_alert_settings_are_unset(env: pytest.MonkeyPatch) -> None:
    for key in ALERT_CHAT:
        env.setenv(key, "")

    assert build().alert_chat_id is None


def test_youtubes_digest_inside_its_quiet_hours_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_ALERT_DIGEST_HOUR", "3")

    with pytest.raises(ValidationError, match="youtube_alert_digest_hour"):
        build()


# --- YouTube scoring -------------------------------------------------


def test_youtube_scoring_defaults_are_its_own(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.youtube_alert_spike_fold_hours == 24.0
    assert settings.youtube_scoring_short_max_seconds == 180
    assert (
        settings.youtube_baseline_mature_days,
        settings.youtube_baseline_mature_max_days,
    ) == (29, 120)


def test_an_empty_youtube_settled_window_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_BASELINE_MATURE_DAYS", "120")
    env.setenv("YOUTUBE_BASELINE_MATURE_MAX_DAYS", "120")
    with pytest.raises(ValidationError, match="settled window"):
        build()


def test_a_youtube_minimum_above_the_newest_count_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_BASELINE_RECENT_VIDEOS", "5")
    env.setenv("YOUTUBE_BASELINE_RECENT_MIN_VIDEOS", "6")
    with pytest.raises(ValidationError, match="reference of its own"):
        build()


def test_no_youtube_signal_to_alert_on_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_ALERT_SPIKE_METRICS", "[]")
    with pytest.raises(ValidationError, match="youtube_alert_spike_metrics"):
        build()


@pytest.mark.parametrize(
    "name",
    ["YOUTUBE_ALERT_SPIKE_Z", "YOUTUBE_ALERT_SPIKE_FOLD_HOURS"],
)
def test_a_youtube_threshold_or_window_must_be_positive(
    env: pytest.MonkeyPatch, name: str
) -> None:
    env.setenv(name, "0")
    with pytest.raises(ValidationError):
        build()


def test_the_weekly_list_s_defaults(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.youtube_weekly_list_z == 2.0
    assert settings.youtube_weekly_list_size == 10


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("YOUTUBE_WEEKLY_LIST_Z", "0"),
        ("YOUTUBE_WEEKLY_LIST_Z", "-1"),
        ("YOUTUBE_WEEKLY_LIST_SIZE", "0"),
    ],
)
def test_a_weekly_list_without_a_floor_or_room_is_refused(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        build()


def test_telegram_s_weekly_list_holds_ten(env: pytest.MonkeyPatch) -> None:
    assert build().weekly_list_size == 10


@pytest.mark.parametrize("value", ["0", "-1"])
def test_telegram_s_weekly_list_without_room_is_refused(
    env: pytest.MonkeyPatch, value: str
) -> None:
    env.setenv("WEEKLY_LIST_SIZE", value)
    with pytest.raises(ValidationError, match="weekly_list_size"):
        build()


def test_the_second_wind_defaults_load_in_the_shadow(
    env: pytest.MonkeyPatch,
) -> None:
    settings = build()
    for prefix in ("", "youtube_"):
        assert (
            getattr(settings, f"{prefix}weekly_second_wind_enabled") is False
        )
        assert (
            getattr(settings, f"{prefix}weekly_second_wind_acceleration") == 3
        )
        assert (
            getattr(settings, f"{prefix}weekly_second_wind_norm_share") == 0.5
        )
        assert getattr(settings, f"{prefix}weekly_second_wind_size") == 5


@pytest.mark.parametrize("prefix", ["", "YOUTUBE_"])
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WEEKLY_SECOND_WIND_ACCELERATION", "0"),
        ("WEEKLY_SECOND_WIND_NORM_SHARE", "-1"),
        ("WEEKLY_SECOND_WIND_SIZE", "0"),
    ],
)
def test_a_second_wind_threshold_out_of_range_is_refused(
    env: pytest.MonkeyPatch, prefix: str, name: str, value: str
) -> None:
    env.setenv(prefix + name, value)
    with pytest.raises(ValidationError, match=(prefix + name).lower()):
        build()


def test_the_rising_defaults(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert settings.rising_window_days == 14
    assert settings.rising_min_families == 2
    assert settings.resolution_cap == 10
    assert settings.rising_resolve_gap_minutes == 20


def test_a_cap_of_zero_loads(env: pytest.MonkeyPatch) -> None:
    """Zero is the switch that keeps the loop from resolving at all."""
    env.setenv("RESOLUTION_CAP", "0")
    assert build().resolution_cap == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("RISING_WINDOW_DAYS", "0"),
        ("RISING_MIN_FAMILIES", "0"),
        ("RESOLUTION_CAP", "-1"),
        ("RISING_RESOLVE_GAP_MINUTES", "-1"),
    ],
)
def test_a_rising_setting_out_of_range_is_refused(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        build()


def test_five_offers_a_day(env: pytest.MonkeyPatch) -> None:
    assert build().rising_offers_per_day == 5


def test_a_day_without_room_for_an_offer_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("RISING_OFFERS_PER_DAY", "0")
    with pytest.raises(ValidationError, match="rising_offers_per_day"):
        build()


def test_the_youtube_selection_sizes(env: pytest.MonkeyPatch) -> None:
    assert build().youtube_rising_link_offers_per_day == 3


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("YOUTUBE_RISING_LINK_OFFERS_PER_DAY", "0"),
    ],
)
def test_a_youtube_day_without_room_for_an_offer_is_refused(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        build()


# --- video subtitles -------------------------------------------------------


def test_the_subtitles_settings_and_their_defaults(
    env: pytest.MonkeyPatch,
) -> None:
    settings = build()

    assert settings.youtube_subtitles_first_age_hours == 48
    assert settings.youtube_subtitles_second_age_days == 28
    assert settings.youtube_subtitles_run_videos == 150
    # A fresh deployment reads nothing until the operator says how much.
    assert settings.youtube_subtitles_daily_videos == 0
    assert settings.youtube_subtitles_monthly_gigabytes == 250
    assert settings.youtube_subtitles_gap_seconds == 3.0
    assert settings.youtube_subtitles_backfill_enabled is False


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("YOUTUBE_SUBTITLES_FIRST_AGE_HOURS", "0"),
        ("YOUTUBE_SUBTITLES_SECOND_AGE_DAYS", "0"),
        ("YOUTUBE_SUBTITLES_RUN_VIDEOS", "-1"),
        ("YOUTUBE_SUBTITLES_DAILY_VIDEOS", "-1"),
        ("YOUTUBE_SUBTITLES_MONTHLY_GIGABYTES", "0"),
        ("YOUTUBE_SUBTITLES_GAP_SECONDS", "0.5"),
    ],
)
def test_a_subtitle_setting_out_of_its_bound_is_refused(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        build()


def test_a_subtitle_check_at_the_first_reading_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    """Twenty-eight days: the same request spent twice."""
    env.setenv("YOUTUBE_SUBTITLES_FIRST_AGE_HOURS", "672")
    with pytest.raises(
        ValidationError, match="youtube_subtitles_second_age_days"
    ):
        build()


def test_a_subtitle_check_an_hour_after_the_first_is_accepted(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_SUBTITLES_FIRST_AGE_HOURS", "671")
    assert build().youtube_subtitles_first_age_hours == 671


def test_the_subtitles_workload_loads_with_a_proxy_and_no_telegram(
    env: pytest.MonkeyPatch,
) -> None:
    """The job holds its exit's settings and no Telegram credential."""
    env.delenv("TELEGRAM_API_ID")
    env.delenv("TELEGRAM_API_HASH")
    for key, value in PROXY_ENV.items():
        env.setenv(key, value)
    env.setenv("PROXY_PASSWORD", PROXY_PASSWORD)

    settings = build()

    assert settings.telegram_api_id is None
    assert settings.telegram_api_hash is None
    assert settings.proxy_host == "proxy.invalid"
    assert settings.proxy_password is not None
    assert settings.youtube_subtitles_daily_videos == 0


# --- video summaries -------------------------------------------------------


def test_the_summaries_settings_and_their_defaults(
    env: pytest.MonkeyPatch,
) -> None:
    """Only the pass reads the key, so settings load without it."""
    settings = build()

    assert settings.youtube_summaries_api_key is None
    assert (
        settings.youtube_summaries_base_url == "https://api.z.ai/api/paas/v4"
    )
    assert settings.youtube_summaries_model == "glm-4.7-flash"
    assert settings.youtube_summaries_request_extra == {}
    assert settings.youtube_summaries_max_words == 120
    assert settings.youtube_summaries_max_chars == 600_000
    assert settings.youtube_summaries_run_videos == 150
    # Forty minutes, and the role's Job ends fifteen minutes later.
    assert settings.youtube_summaries_run_minutes == 40
    # Nothing is asked until the operator says how much.
    assert settings.youtube_summaries_daily_videos == 0
    assert settings.youtube_summaries_monthly_tokens == 0
    assert settings.youtube_summaries_gap_seconds == 1.0
    assert settings.youtube_summaries_retry_minutes == 30
    # An overload is asked again nine times, twenty seconds apart.
    assert settings.youtube_summaries_overload_codes == "1305"
    assert settings.summaries_overload_codes == frozenset({"1305"})
    assert settings.youtube_summaries_overload_retries == 9
    assert settings.youtube_summaries_overload_seconds == 20.0
    # An answer of 5xx is asked again twice, at the same pause.
    assert settings.youtube_summaries_failure_retries == 2
    assert settings.summaries_halting_codes == frozenset(
        {"1113", "1309", "1311", "1313", "1314", "1315"}
    )
    assert settings.youtube_summaries_backfill_enabled is False


def test_a_blank_summaries_key_is_no_key(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_SUMMARIES_API_KEY", "")

    assert build().youtube_summaries_api_key is None


def test_the_summaries_key_is_not_printed(env: pytest.MonkeyPatch) -> None:
    env.setenv("YOUTUBE_SUMMARIES_API_KEY", "fake-summaries-key")

    settings = build()

    assert settings.youtube_summaries_api_key is not None
    assert "fake-summaries-key" not in repr(settings)


def test_another_summaries_provider_is_read_from_the_environment(
    env: pytest.MonkeyPatch,
) -> None:
    """The provider is three inputs: another one is a change of inputs."""
    env.setenv("YOUTUBE_SUMMARIES_API_KEY", "fake-summaries-key")
    env.setenv("YOUTUBE_SUMMARIES_BASE_URL", "https://provider.invalid/v1/")
    env.setenv("YOUTUBE_SUMMARIES_MODEL", "fake-model")

    settings = build()

    assert settings.youtube_summaries_base_url == "https://provider.invalid/v1"
    assert settings.youtube_summaries_model == "fake-model"


def test_the_summaries_request_extra_is_a_json_object(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv(
        "YOUTUBE_SUMMARIES_REQUEST_EXTRA",
        '{"thinking": {"type": "disabled"}}',
    )

    settings = build()

    assert settings.youtube_summaries_request_extra == {
        "thinking": {"type": "disabled"}
    }


@pytest.mark.parametrize("value", ["[1]", '"text"', "42"])
def test_a_summaries_request_extra_that_is_no_object_is_refused(
    env: pytest.MonkeyPatch, value: str
) -> None:
    env.setenv("YOUTUBE_SUMMARIES_REQUEST_EXTRA", value)
    with pytest.raises(
        ValidationError, match="youtube_summaries_request_extra"
    ):
        build()


def test_the_summaries_halting_codes_are_read_from_a_list(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_SUMMARIES_HALTING_CODES", " 1113, 1313 ,,")

    assert build().summaries_halting_codes == frozenset({"1113", "1313"})


def test_the_summaries_overload_codes_are_read_from_a_list(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_SUMMARIES_OVERLOAD_CODES", " 1305, 1306 ,,")

    assert build().summaries_overload_codes == frozenset({"1305", "1306"})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("YOUTUBE_SUMMARIES_BASE_URL", ""),
        ("YOUTUBE_SUMMARIES_BASE_URL", "http://provider.invalid/v1"),
        ("YOUTUBE_SUMMARIES_MODEL", ""),
        ("YOUTUBE_SUMMARIES_MAX_WORDS", "0"),
        ("YOUTUBE_SUMMARIES_MAX_CHARS", "0"),
        ("YOUTUBE_SUMMARIES_RUN_VIDEOS", "-1"),
        ("YOUTUBE_SUMMARIES_DAILY_VIDEOS", "-1"),
        ("YOUTUBE_SUMMARIES_MONTHLY_TOKENS", "-1"),
        ("YOUTUBE_SUMMARIES_GAP_SECONDS", "0.5"),
        ("YOUTUBE_SUMMARIES_RETRY_MINUTES", "0"),
        ("YOUTUBE_SUMMARIES_OVERLOAD_RETRIES", "-1"),
        ("YOUTUBE_SUMMARIES_OVERLOAD_SECONDS", "0.5"),
        ("YOUTUBE_SUMMARIES_FAILURE_RETRIES", "-1"),
    ],
)
def test_a_summaries_setting_out_of_its_bound_is_refused(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        build()


@pytest.mark.parametrize("name", ["model", "messages"])
def test_a_summaries_extra_body_that_names_the_request_is_refused(
    env: pytest.MonkeyPatch, name: str
) -> None:
    """The model is what a summary is recorded under: the pass sets it."""
    env.setenv("YOUTUBE_SUMMARIES_REQUEST_EXTRA", f'{{"{name}": "fake"}}')
    with pytest.raises(
        ValidationError, match="youtube_summaries_request_extra"
    ):
        build()


# Spelled out, as the api hash above is: not shaped like a token anyone
# generated.
WEBHOOK_SECRET = "test-webhook-token-for-the-suite"


def test_a_webhook_secret_is_optional(env: pytest.MonkeyPatch) -> None:
    """Unset, the bot polls: what a machine with no public address does."""
    assert build().telegram_webhook_secret is None


def test_an_empty_webhook_secret_is_no_secret(env: pytest.MonkeyPatch) -> None:
    """The line `.env.example` and the deploy template leave blank."""
    env.setenv("TELEGRAM_WEBHOOK_SECRET", "")
    assert build().telegram_webhook_secret is None


def test_a_webhook_secret_is_read_and_not_printed(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("TELEGRAM_WEBHOOK_SECRET", WEBHOOK_SECRET)
    settings = build()
    assert WEBHOOK_SECRET not in repr(settings)
    assert settings.telegram_webhook_secret is not None
    assert (
        settings.telegram_webhook_secret.get_secret_value() == WEBHOOK_SECRET
    )


@pytest.mark.parametrize("token", ["_", "z" * 256])
def test_the_shortest_and_the_longest_token_are_taken(
    env: pytest.MonkeyPatch, token: str
) -> None:
    """Both ends of Telegram's own bound for a webhook's token."""
    env.setenv("TELEGRAM_WEBHOOK_SECRET", token)
    assert build().telegram_webhook_secret is not None


@pytest.mark.parametrize(
    "token",
    [
        ("a token with a blank in it"),
        ("tokén"),
        # A `$` on its own would let a trailing newline through.
        ("token\n"),
        ("z" * 257),
    ],
)
def test_a_token_telegram_would_refuse_is_refused(
    env: pytest.MonkeyPatch, token: str
) -> None:
    """At load, by the setting's name — and never by the token itself."""
    env.setenv("TELEGRAM_WEBHOOK_SECRET", token)

    with pytest.raises(ValidationError) as caught:
        build()

    said = str(caught.value)
    assert "telegram_webhook_secret" in said
    assert token not in said


# Spelled out in words, as every fake secret in the suite is: twenty
# letters — the shortest the form takes — and sixty-four letters and
# digits, the longest.
SEARCH_KEY = "testsearchkeynotreal"
SEARCH_KEY_LONG = SEARCH_KEY * 3 + "fake"


def test_the_search_key_is_optional_for_a_workload_without_the_bot(
    env: pytest.MonkeyPatch,
) -> None:
    """The collector and the jobs never count a search: unset, it loads."""
    assert build().bot_search_hash_key is None


def test_an_empty_search_key_is_no_key(env: pytest.MonkeyPatch) -> None:
    """The line `.env.example` leaves blank."""
    env.setenv("BOT_SEARCH_HASH_KEY", "")
    assert build().bot_search_hash_key is None


def test_a_search_key_is_read_and_not_printed(env: pytest.MonkeyPatch) -> None:
    env.setenv("BOT_SEARCH_HASH_KEY", SEARCH_KEY)
    settings = build()
    assert SEARCH_KEY not in repr(settings)
    assert settings.bot_search_hash_key is not None
    assert settings.bot_search_hash_key.get_secret_value() == SEARCH_KEY


@pytest.mark.parametrize("key", [SEARCH_KEY, SEARCH_KEY_LONG])
def test_the_shortest_and_the_longest_key_are_taken(
    env: pytest.MonkeyPatch, key: str
) -> None:
    """Both ends of blake2b's bound, in characters."""
    assert len(SEARCH_KEY) == 20 and len(SEARCH_KEY_LONG) == 64
    env.setenv("BOT_SEARCH_HASH_KEY", key)
    assert build().bot_search_hash_key is not None


@pytest.mark.parametrize(
    "key",
    [
        # Nineteen letters: under the bound.
        ("testsearchkeynotrea"),
        # Sixty-five: past what blake2b takes.
        (SEARCH_KEY_LONG + "e"),
        # A character outside the key's alphabet: a hyphen, a sign, a
        # blank, and letters of another alphabet.
        ("test-search-key-not-real"),
        ("testsearchkeynotreal!"),
        ("testsearchkeynotreal "),
        ("ключпоисказаявкислшбт"),
    ],
)
def test_a_key_outside_its_form_is_refused(
    env: pytest.MonkeyPatch, key: str
) -> None:
    """At load, by the setting's name — and never by the key itself."""
    env.setenv("BOT_SEARCH_HASH_KEY", key)
    with pytest.raises(ValidationError) as caught:
        build()
    said = str(caught.value)
    assert "bot_search_hash_key" in said
    assert key not in said


# Spelled out in words, as every fake secret in the suite is.
TRANSLATION_KEY = "test-translation-key"


@pytest.mark.parametrize(
    "name",
    [
        "BOT_TRANSLATION_API_KEY",
        "BOT_TRANSLATION_BASE_URL",
        "BOT_TRANSLATION_MODEL",
    ],
)
def test_a_blank_translation_setting_is_unset(
    env: pytest.MonkeyPatch, name: str
) -> None:
    """The line `.env.example` and the role's templates leave: no key is
    no translator, and no address and no model are the summarizer's."""
    env.setenv(name, "")
    settings = build()
    assert settings.bot_translation_api_key is None
    assert settings.bot_translation_base_url is None
    assert settings.bot_translation_model is None


def test_a_translation_key_is_read_and_not_printed(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("BOT_TRANSLATION_API_KEY", TRANSLATION_KEY)
    settings = build()
    assert TRANSLATION_KEY not in repr(settings)
    assert settings.bot_translation_api_key is not None
    assert (
        settings.bot_translation_api_key.get_secret_value() == TRANSLATION_KEY
    )


def test_a_stranger_gets_ten_lifetime_queries_by_default(
    env: pytest.MonkeyPatch,
) -> None:
    assert build().bot_search_trial_queries == 10


def test_a_trial_of_no_queries_is_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("BOT_SEARCH_TRIAL_QUERIES", "0")
    with pytest.raises(ValidationError, match="bot_search_trial_queries"):
        build()


def test_the_radar_s_defaults(env: pytest.MonkeyPatch) -> None:
    settings = build()
    assert (
        settings.youtube_radar_window_days,
        settings.youtube_radar_max_families,
        settings.youtube_radar_threshold,
        settings.youtube_radar_fallback_threshold,
        settings.youtube_radar_max_age_hours,
        settings.youtube_radar_replay_days,
    ) == (14, 1, 0.87, 0.9, 48.0, 30.0)
    assert (
        settings.youtube_radar_quiet_from_hour,
        settings.youtube_radar_quiet_to_hour,
    ) == (2, 7)


def test_a_radar_fallback_threshold_below_the_threshold_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_RADAR_THRESHOLD", "0.85")
    env.setenv("YOUTUBE_RADAR_FALLBACK_THRESHOLD", "0.84")

    with pytest.raises(ValidationError) as caught:
        build()

    said = str(caught.value)
    assert "youtube_radar_fallback_threshold" in said
    assert "youtube_radar_threshold" in said


def test_a_radar_threshold_above_one_is_refused(
    env: pytest.MonkeyPatch,
) -> None:
    env.setenv("YOUTUBE_RADAR_THRESHOLD", "1.5")

    with pytest.raises(ValidationError, match="youtube_radar_threshold"):
        build()


def test_a_subscriber_list_parses(env: pytest.MonkeyPatch) -> None:
    env.setenv("BOT_SUBSCRIBER_IDS", "[1001, 1002]")

    assert build().bot_subscriber_ids == (1001, 1002)


def test_no_subscriber_is_listed_by_default(env: pytest.MonkeyPatch) -> None:
    assert build().bot_subscriber_ids == ()


def test_bot_admin_id_parses_positive_and_refuses_non_positive(
    env: pytest.MonkeyPatch,
) -> None:
    assert build().bot_admin_id is None
    env.setenv("BOT_ADMIN_ID", "700001")
    assert build().bot_admin_id == 700001
    for bad in ("0", "-100123"):
        env.setenv("BOT_ADMIN_ID", bad)
        with pytest.raises(ValidationError, match="bot_admin_id"):
            build()
