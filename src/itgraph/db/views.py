"""Views: schema objects that hold no data of their own.

Three views, and one subject: which channels share an author, as the
connected components of the confirmed affiliation pairs — of both
platforms' tables and of the pairs across them. They live here rather
than in ``models.py`` because a view is not a model — nothing maps to
it, and it is read by explicit select. So does one function,
``track_text``, which an index over a track's words is built on.

Attached to ``Base.metadata`` through a DDL event so that
``create_all`` builds them, which is what the test fixture uses. The
Alembic revisions that introduced each carry their own copies of the same
SQL, deliberately: a revision is a historical snapshot and must keep
working whatever this file becomes later. Changing a view means editing
both, exactly as changing a column means editing a model and writing a
revision.
"""

from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Connection

from itgraph.db.models import Base

# Which channels share an author over both platforms, keyed `tg:<id>` and
# `yt:<id>`: the transitive closure of the confirmed pairs of all three
# tables, every pair an edge each way.
#
# `UNION`, never `UNION ALL`. The pairs among one author's channels
# contain cycles by construction — A-B, B-C and A-C together are the
# shape that made the previous "canonical channel" model unworkable — and
# `UNION ALL` would recurse forever on one.
#
# `family_key` is the smallest key in the set under `"C"`: a
# deterministic *label* for the component and nothing else, which since
# `tg` sorts before `yt` is a Telegram channel's wherever the family has
# one. No code reads it as a channel and it is never displayed; what each
# platform's readers see is its own projection below.
CHANNEL_FAMILIES_VIEW = """
CREATE VIEW channel_families AS
WITH RECURSIVE edges(channel_id, reached) AS (
    SELECT 'tg:' || tg_channel_id::text, 'yt:' || yt_channel_id
      FROM affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || yt_channel_id, 'tg:' || tg_channel_id::text
      FROM affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'tg:' || channel_a::text, 'tg:' || channel_b::text
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'tg:' || channel_b::text, 'tg:' || channel_a::text
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || channel_a, 'yt:' || channel_b
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || channel_b, 'yt:' || channel_a
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
),
reach AS (
    SELECT channel_id, reached FROM edges
    UNION
    SELECT r.channel_id, e.reached
      FROM reach r JOIN edges e ON e.channel_id = r.reached
)
SELECT split_part(channel_id, ':', 1) AS platform,
       substr(channel_id, 4) AS channel_id,
       LEAST(MIN(reached COLLATE "C"), channel_id COLLATE "C") AS family_key
  FROM reach
 GROUP BY channel_id
"""

# Each platform's members of a family, keyed by the smallest id among
# them on that platform — the columns the view has always had, so every
# reader of it sees a family across the platforms and none changes. A
# family that stays on one platform keeps the key it had: its smallest id
# there is the same channel's.
#
# The key is a window over `family_key`, taken over this platform's rows
# alone: `channel_families`'s is the family's least key over both
# platforms, which for any family with a Telegram channel is that
# channel's and not a YouTube id.
#
# One row per channel that is in a family of more than one; a channel
# absent from here is its own family of one, so the family of any channel
# is
#
#     COALESCE(family_key, tg_id)
#
# and an edge sits inside a family exactly when its endpoints' keys are
# equal. That is the expression the role metrics use to subtract an
# author's reposts of themselves.
#
# `family_key` is a label for the component and nothing else. No code
# treats that channel differently and it is never displayed. It is not a
# canonical channel under a new name — that distinction was removed on
# purpose, because a family is a set and none of an author's channels is
# the main one.
TG_CHANNEL_FAMILIES_VIEW = """
CREATE OR REPLACE VIEW tg_channel_families AS
SELECT channel_id::bigint AS channel_id,
       MIN(channel_id::bigint) OVER (PARTITION BY family_key) AS family_key
  FROM channel_families WHERE platform = 'tg'
"""

# The same for YouTube, where `family_key` is the lexicographically
# smallest id in the set. "Smallest" is said out loud as `COLLATE "C"`:
# ids are text, and the smallest under the database locale's collation is
# not the smallest by code points — the order every Python reader of the
# ids sorts by. The label would still be deterministic without it, but it
# would be a different channel than the one any in-memory sort would
# name.
YT_CHANNEL_FAMILIES_VIEW = """
CREATE OR REPLACE VIEW yt_channel_families AS
SELECT channel_id,
       MIN(channel_id COLLATE "C")
           OVER (PARTITION BY family_key) AS family_key
  FROM channel_families WHERE platform = 'yt'
"""


# Token and subscriber lifecycle timestamps for the exporter's
# `itgraph_mcp_active_tokens` gauge, without granting `itgraph_metrics`
# access to `bot_subscribers` or `mcp_tokens.subscriber` / `token_hash`.
MCP_ACTIVE_TOKEN_STATES_VIEW = """
CREATE VIEW mcp_active_token_states AS
SELECT t.revoked_at AS token_revoked_at,
       s.revoked_at AS subscriber_revoked_at,
       s.expires_at AS subscriber_expires_at
  FROM mcp_tokens t
  JOIN bot_subscribers s ON s.subscriber = t.subscriber
"""


def _create_view(_target: Any, connection: Connection, **_kw: Any) -> None:
    connection.execute(text(CHANNEL_FAMILIES_VIEW))
    connection.execute(text(TG_CHANNEL_FAMILIES_VIEW))
    connection.execute(text(YT_CHANNEL_FAMILIES_VIEW))
    connection.execute(text(MCP_ACTIVE_TOKEN_STATES_VIEW))


# A track's lines as one text. An index's expression cannot hold an
# aggregate over the row, and `yt_raw_subtitles`' index over a track's
# words (`TRACK_WORDS` in `models.py`) is built on this: the one home of
# how a track's lines become a text. Immutable, as a function of an index
# expression must be — its result is the row's alone — and parallel safe.
TRACK_TEXT_FUNCTION = """
CREATE OR REPLACE FUNCTION track_text(lines jsonb) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT string_agg(line ->> 'text', ' ') FROM jsonb_array_elements(lines) AS line $$
"""


def _create_function(_target: Any, connection: Connection, **_kw: Any) -> None:
    connection.execute(text(TRACK_TEXT_FUNCTION))


# Plain functions rather than `DDL(...)`: SQLAlchemy's `DDL` is untyped,
# and silencing that would be a `# type: ignore` bought for nothing —
# these say the same thing and check.
event.listen(Base.metadata, "after_create", _create_view)
# Before the tables, whose indexes are built with them.
event.listen(Base.metadata, "before_create", _create_function)
