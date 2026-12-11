"""The detection pass over the pairs across the platforms.

What a whole run reads, stores, shows and refuses to write: collected
data only and no request, a family never, each pair once and ranked by
what corroborates it; a settled pair and one already in a family not
shown; a pair with no seed stored and hidden, and shown the day a side
becomes a seed without a run. The signals' arithmetic is
`test_affiliation_signals.py`'s and each statement's own is
`test_affiliation_db.py`'s.

Every channel, post, id and handle is invented.
"""

import logging
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from tglinks import post, tg_channel, tg_posts
from xplat import (
    CANDIDATE,
    NOW,
    OUTSIDE,
    SEED,
    X1,
    X2,
    X3,
    A,
    B,
    C,
    a_lookup,
    a_payload,
    a_video,
    discussion_chat,
    linking_posts,
    telegram,
    youtube,
)

from itgraph import affiliation
from itgraph.affiliation.detect import InvalidParameterError
from itgraph.affiliation.run import DetectionSummary, run_detection
from itgraph.affiliation.signals import Thresholds
from itgraph.config import settings
from itgraph.db import tg_session_lease as session_lease_module
from itgraph.db.affiliation import (
    confirm_affiliation,
    list_candidates,
    reject_affiliation,
)
from itgraph.db.models import (
    AffiliationDecision,
    ChannelStatus,
    DescriptionDirection,
    LinkPlace,
    RawChannel,
    YtRawChannelLink,
)
from itgraph.db.session import Database
from itgraph.db.yt_channels import confirm_affiliation as confirm_youtube
from itgraph.tg import client as tg_client
from itgraph.yt import client as yt_client

# A discussion chat of channel A.
CHAT = 1005
# Three Telegram channels and three YouTube ones that share a handle each,
# and nothing else. The first and the third share a token too — two words
# of four letters and more — the second's words are too short to be ones.
NOTES = ("fake_notes", "Fake Notes")
POD = ("it_pod", "IT Pod")
QUIET = ("fake_quiet", "Quiet Notes")


async def run(database: Database, **options: Any) -> DetectionSummary:
    return await run_detection(database, **options)


async def seed_named(
    database: Database, *, second: ChannelStatus = SEED
) -> None:
    """The six named channels: A with X1, B with X2 and C with X3 by a
    handle, each YouTube channel with a stored payload. ``second`` is the
    status of both channels of the second pair."""
    await telegram(
        database, (A, *NOTES, SEED), (B, *POD, second), (C, *QUIET, SEED)
    )
    await youtube(
        database,
        (X1, SEED),
        (X2, second),
        (X3, SEED),
        payloads={
            X1: a_payload(1, handle=NOTES[0], title="Video One"),
            X2: a_payload(2, handle=POD[0], title="Video Two"),
            X3: a_payload(3, handle=QUIET[0], title="Video Three"),
        },
    )


async def raw_layer(database: Database) -> dict[str, list[Any]]:
    """Every stored payload of both platforms, to compare after a run."""
    async with database.session() as session:
        return {
            name: (
                await session.execute(text(f"SELECT * FROM {name} ORDER BY 1"))
            ).all()
            for name in (
                "tg_raw_channels",
                "tg_raw_messages",
                "yt_raw_channels",
                "yt_raw_videos",
                "yt_raw_lookups",
            )
        }


def pairs(summary: DetectionSummary) -> list[tuple[int, str]]:
    return [(row.tg_channel_id, row.yt_channel_id) for row in summary.rows]


# --- what a run reads -----------------------------------------------


async def test_no_request_is_made_and_no_lease_is_taken(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(*_: Any, **__: Any) -> Any:
        raise AssertionError("a request left the process")

    monkeypatch.setattr(tg_client, "connected", refuse)
    monkeypatch.setattr(session_lease_module, "session_lease", refuse)
    monkeypatch.setattr(yt_client, "youtube", refuse)
    monkeypatch.setattr(settings, "youtube_api_key", None)
    await seed_named(database)

    assert (await run(database)).proposed == 3


async def test_stored_data_is_untouched(database: Database) -> None:
    await seed_named(database)
    await tg_posts(database, A, *linking_posts(10, "fakepodcast"))
    async with database.session() as session:
        session.add(
            RawChannel(
                channel_id=A,
                payload={"full_chat": {"about": "Мы на YouTube"}},
                fetched_at=datetime.now(UTC),
            )
        )
        session.add_all(
            [
                a_video(
                    number, X1, title="A talk", description="t.me/fake_notes"
                )
                for number in range(1, 6)
            ]
        )
    before = await raw_layer(database)

    summary = await run(database)

    # The run read all of it: a description, posts and videos were there.
    assert summary.tg_with_description == 1
    assert (summary.posts_linking, summary.videos_read) == (10, 5)
    assert await raw_layer(database) == before


async def test_a_channel_with_no_stored_text_still_participates(
    database: Database,
) -> None:
    """No description anywhere: the pairs are proposed by their names all
    the same, and the run says what the description signal could not
    see."""
    await seed_named(database)

    summary = await run(database)

    assert pairs(summary) == [(A, X1), (C, X3), (B, X2)]
    assert summary.silent == ("description", "links", "videos")
    assert (
        "descriptions (Telegram): 0 of 3 channels have one, 3 do not"
        in summary.coverage_lines()
    )


async def test_a_run_writes_no_family(database: Database) -> None:
    await seed_named(database)

    summary = await run(database)

    assert summary.proposed == 3
    async with database.session() as session:
        decided = await session.scalar(
            text(
                "SELECT count(*) FROM affiliation_candidates"
                " WHERE decision <> 'pending'"
            )
        )
        confirmed = await session.scalar(
            text(
                "SELECT (SELECT count(*) FROM tg_affiliation_candidates"
                " WHERE decision = 'confirmed')"
                " + (SELECT count(*) FROM yt_affiliation_candidates"
                " WHERE decision = 'confirmed')"
            )
        )
        runs = await session.scalar(
            text("SELECT count(*) FROM affiliation_runs")
        )
    assert (decided, confirmed, runs) == (0, 0, 1)


async def test_logs_name_ids_only(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    """At debug level, over descriptions, usernames, titles and videos: a
    username, a handle, a title, a description or a link never reaches a
    log record."""
    await telegram(database, (A, *NOTES, SEED))
    await youtube(
        database,
        (X1, SEED),
        payloads={
            X1: a_payload(
                1,
                handle=NOTES[0],
                title="Video One",
                description="zephyr-description: t.me/fake_notes",
            )
        },
    )
    await tg_posts(database, A, *linking_posts(10, "fakepodcast"))
    async with database.session() as session:
        session.add(
            RawChannel(
                channel_id=A,
                payload={"full_chat": {"about": "zephyr-about: наш подкаст"}},
                fetched_at=datetime.now(UTC),
            )
        )
        session.add(
            a_video(1, X1, title="zephyr-video", description="t.me/fake_notes")
        )

    with caplog.at_level(logging.DEBUG):
        summary = await run(database)

    assert summary.proposed == 1
    # The run's own records: what a driver echoes of a statement is not
    # a record the detection wrote.
    messages = [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("itgraph.")
    ]
    assert any("1 pairs proposed" in message for message in messages)
    for name in (
        NOTES[0],
        NOTES[1],
        "Video One",
        "zephyr-description",
        "zephyr-about",
        "zephyr-video",
        "youtube.com/@fakepodcast",
    ):
        assert not any(name in message for message in messages), name


async def test_a_parameter_outside_its_range_fails_by_name_before_anything_is_loaded(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(*_: Any, **__: Any) -> Any:
        raise AssertionError("loaded before the parameters were checked")

    monkeypatch.setattr(affiliation.run, "load_inventory", refuse)

    with pytest.raises(InvalidParameterError, match="min_link_share"):
        await run(database, thresholds=Thresholds(min_link_share=1.5))

    async with database.session() as session:
        assert (
            await session.scalar(text("SELECT count(*) FROM affiliation_runs"))
        ) == 0


# --- what is proposed and how it is ranked ---------------------------


async def test_one_signal_is_enough_and_a_corroborated_pair_ranks_above(
    database: Database,
) -> None:
    """A with X1 is proposed by its handle and by a token the names share;
    B with X2 by its handle alone, its words too short to be tokens."""
    await seed_named(database)

    summary = await run(database)

    assert pairs(summary) == [(A, X1), (C, X3), (B, X2)]
    first, _, last = summary.rows
    # The same handle on both; a token the names share on the first alone.
    assert first.same_handle is True and first.shared_token is not None
    assert last.same_handle is True and last.shared_token is None
    assert first.score > last.score


async def test_a_settled_pair_is_not_proposed_again(
    database: Database,
) -> None:
    await seed_named(database)
    async with database.session() as session:
        await confirm_affiliation(session, (A, X1))
        await reject_affiliation(session, (B, X2))

    summary = await run(database)

    assert pairs(summary) == [(C, X3)]
    # The decisions remain inspectable, and untouched by the run. The
    # confirmed pair is one family now, so no run measures it: its score
    # stays the operator's, and it reads last.
    decided = await run(database, include_decided=True)
    assert [
        (pair, row.decision)
        for pair, row in zip(pairs(decided), decided.rows, strict=True)
    ] == [
        ((C, X3), AffiliationDecision.PENDING),
        ((B, X2), AffiliationDecision.REJECTED),
        ((A, X1), AffiliationDecision.CONFIRMED),
    ]


async def test_two_channels_already_in_one_family_are_not_shown(
    database: Database,
) -> None:
    """X1 and X2 are one family on YouTube, and A's description links X2:
    a pair of A with X2, proposed by the description, asks nothing."""
    await telegram(database, (A, "fake_host", "Fake Host", SEED))
    await youtube(
        database,
        (X1, SEED),
        (X2, SEED),
        payloads={
            X1: a_payload(1, handle="fake_host", title="Video One"),
            X2: a_payload(2, handle="fake_other", title="Video Two"),
        },
    )
    async with database.session() as session:
        await confirm_youtube(session, [X1, X2])
        session.add(
            RawChannel(
                channel_id=A,
                payload={"full_chat": {"about": f"Ещё мы здесь: {X2} и {X1}"}},
                fetched_at=datetime.now(UTC),
            )
        )

    summary = await run(database)

    assert pairs(summary) == [(A, X1)]
    async with database.session() as session:
        stored = await session.scalars(
            text("SELECT yt_channel_id FROM affiliation_candidates")
        )
    assert sorted(stored) == [X1]


async def test_a_pair_with_no_seed_is_stored_hidden_and_shown_on_request(
    database: Database,
) -> None:
    """B is a `candidate`: its pair is computed and stored all the same,
    and hidden until it is asked for."""
    await seed_named(database, second=CANDIDATE)

    summary = await run(database)

    assert pairs(summary) == [(A, X1), (C, X3)]
    # What is hidden is reported, not silently dropped.
    assert summary.line() == (
        "3 pair(s) proposed over 3 Telegram and 3 YouTube channels, "
        "2 awaiting review"
    )
    assert summary.parameter_lines() == [
        (
            "thresholds: --min-token-length=4, --max-token-channels=3, "
            "--min-token-coverage=0.6, --min-link-posts=10, --min-link-days=10, "
            "--min-link-share=0.7, --min-videos=5"
        ),
        (
            "weights: --weight-description=1.0, --weight-same-handle=1.0, "
            "--weight-title=1.0, --weight-token=0.6, --weight-links=0.8, "
            "--weight-videos=0.8"
        ),
    ]
    asked = await run(database, seeds_only=False)
    assert pairs(asked) == [(A, X1), (C, X3), (B, X2)]


async def test_a_channel_accepted_later_needs_no_recomputation(
    database: Database,
) -> None:
    await seed_named(database, second=CANDIDATE)
    assert (B, X2) not in pairs(await run(database))

    # One of the two becomes a seed; no run follows.
    await telegram(database, (B, *POD, SEED))
    async with database.session() as session:
        rows = await list_candidates(session)

    (row,) = [row for row in rows if row.yt_channel_id == X2]
    assert row.same_handle is True
    assert row.status_tg is SEED


async def test_the_list_can_be_bounded(database: Database) -> None:
    await seed_named(database)

    summary = await run(database, limit=2)

    assert pairs(summary) == [(A, X1), (C, X3)]
    # What is reviewable, rather than what the limit shows.
    assert summary.awaiting_review == 3


# --- the signals that read behaviour, through the run ----------------


async def test_a_chat_s_post_and_a_forwarded_post_are_not_read(
    database: Database,
) -> None:
    """Four of the family's own posts link the channel, its chat's 20 and
    20 forwarded ones link it too: the evidence counts four."""
    await telegram(database, (A, "fake_host", "Fake Host", SEED))
    await youtube(
        database,
        (X1, SEED),
        payloads={
            X1: a_payload(1, handle="fakepodcast", title="Podcast Video")
        },
    )
    await discussion_chat(
        database, parent=A, tg_id=CHAT, username="fake_host_chat"
    )
    await tg_posts(database, A, *linking_posts(4, "fakepodcast"))
    await tg_posts(database, CHAT, *linking_posts(20, "fakepodcast"))
    await tg_posts(
        database,
        A,
        *(
            post(
                100 + number,
                "https://www.youtube.com/@fakepodcast",
                forwarded=True,
                date=f"2026-01-{number:02d}T09:00:00+00:00",
            )
            for number in range(1, 21)
        ),
    )

    summary = await run(
        database,
        thresholds=Thresholds(
            min_link_posts=4, min_link_days=1, min_link_share=0.5
        ),
    )

    assert pairs(summary) == [(A, X1)]
    assert (summary.rows[0].link_posts, summary.rows[0].link_days) == (4, 4)


async def test_a_channel_s_videos_link_the_telegram_channel(
    database: Database,
) -> None:
    """Five link the channel and three its discussion chat, which count
    for the channel; five carry a bare name, which is not read; five link
    a channel the inventory does not hold, which names nobody."""
    await telegram(database, (A, *NOTES, SEED))
    await discussion_chat(
        database, parent=A, tg_id=CHAT, username="fake_notes_chat"
    )
    await youtube(
        database,
        (X1, SEED),
        payloads={
            X1: a_payload(1, handle="fake_video_one", title="Video One")
        },
    )
    async with database.session() as session:
        session.add_all(
            [
                *(
                    a_video(n, X1, description=f"Чат: t.me/{NOTES[0]}")
                    for n in range(1, 6)
                ),
                *(
                    a_video(n, X1, description="Пишите: t.me/fake_notes_chat")
                    for n in range(6, 9)
                ),
                *(
                    a_video(n, X1, description=f"Мы тут: @{NOTES[0]}")
                    for n in range(9, 14)
                ),
                *(
                    a_video(n, X1, description="Чужой: t.me/fake_nobody")
                    for n in range(14, 19)
                ),
            ]
        )

    summary = await run(database)

    assert pairs(summary) == [(A, X1)]
    assert (summary.rows[0].video_count, summary.rows[0].video_chat_count) == (
        8,
        3,
    )
    # Of the eighteen stored videos, the five that carry a bare name carry
    # no link and are never read; the five that link a channel nobody
    # holds are read, and name nobody.
    assert summary.videos_read == 13


async def test_a_channel_s_listed_links_name_the_telegram_channel(
    database: Database,
) -> None:
    """One channel's reading lists the Telegram seed's channel, an invite
    link and a username nobody holds: the channel is named, the username is
    counted as a lead and the invite names nobody. A channel with a reading
    of no links and one YouTube refused to serve name nobody, and the pair
    says where its link was written."""
    await telegram(database, (A, *NOTES, SEED))
    await youtube(
        database,
        (X1, SEED),
        (X2, SEED),
        (X3, SEED),
        payloads={
            X1: a_payload(1, handle="video_one", title="Video One"),
            X2: a_payload(2, handle="video_two", title="Video Two"),
            X3: a_payload(3, handle="video_three", title="Video Three"),
        },
    )
    async with database.session() as session:
        session.add_all(
            [
                YtRawChannelLink(
                    channel_id=X1,
                    links=[
                        {
                            "title": "Fake Notes (Telegram)",
                            "address": "t.me/fake_notes",
                        },
                        {
                            "title": "Fake Chat (Telegram)",
                            "address": "t.me/+fakeinvite00000000aa",
                        },
                        {
                            "title": "Fake Nobody (Telegram)",
                            "address": "t.me/fake_nobody",
                        },
                    ],
                    bytes=1,
                    fetched_at=NOW,
                ),
                YtRawChannelLink(
                    channel_id=X2, links=[], bytes=1, fetched_at=NOW
                ),
                YtRawChannelLink(
                    channel_id=X3,
                    links=None,
                    refused="gone",
                    bytes=1,
                    fetched_at=NOW,
                ),
            ]
        )

    summary = await run(database)

    assert pairs(summary) == [(A, X1)]
    assert (
        summary.rows[0].description_direction,
        summary.rows[0].youtube_link_place,
    ) == (DescriptionDirection.YT_TO_TG, LinkPlace.LISTED)
    assert summary.refs_outside_inventory == 1


async def test_known_through_a_lookup_in_date(database: Database) -> None:
    """A seed's posts link a handle no stored payload carries: a lookup in
    date names a channel the inventory does not hold, the pair is
    proposed, and no record of the channel is made."""
    await tg_channel(database, A)
    await tg_posts(database, A, *linking_posts(10, "fakepodcast"))
    await a_lookup(database, days_ago=1)

    summary = await run(database)

    assert pairs(summary) == [(A, OUTSIDE)]
    assert summary.rows[0].status_yt is None
    assert summary.posts_naming_no_channel == 0


async def test_a_lookup_gone_stale_no_longer_names_the_channel(
    database: Database,
) -> None:
    await tg_channel(database, A)
    await tg_posts(database, A, *linking_posts(10, "fakepodcast"))
    await a_lookup(database, days_ago=settings.youtube_answers_fresh_days + 1)

    summary = await run(database)

    assert summary.proposed == 0
    # The posts were read and linked YouTube: it is the answer that aged,
    # so they name no channel any more.
    assert (summary.posts_linking, summary.posts_naming_no_channel) == (10, 10)
    assert summary.silent == (
        "description",
        "same handle",
        "same title",
        "shared token",
        "videos",
    )


async def test_coverage_is_stated_and_a_signal_that_could_not_run_says_so(
    database: Database,
) -> None:
    """Nothing stored at all: every signal says it looked nowhere, and
    none is reported as having found nothing."""
    summary = await run(database)

    assert summary.line() == (
        "0 pair(s) proposed over 0 Telegram and 0 YouTube channels"
    )
    assert summary.coverage_lines() == [
        "descriptions (Telegram): 0 of 0 channels have one, 0 do not",
        "payloads (YouTube): 0 of 0 channels have one, 0 do not",
        "descriptions (YouTube): 0 of 0 channels have one",
        "posts: 0 of the seeds link YouTube, 0 of them name no channel",
        "videos: 0 stored ones carry a Telegram link",
        "  the description signal produced nothing for lack of data",
        "  the same handle signal produced nothing for lack of data",
        "  the same title signal produced nothing for lack of data",
        "  the shared token signal produced nothing for lack of data",
        "  the links signal produced nothing for lack of data",
        "  the videos signal produced nothing for lack of data",
    ]
