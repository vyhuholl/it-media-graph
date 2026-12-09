"""The detection pass over the pairs across the platforms: load, score,
store, report.

Both platforms' ``run.py``'s shape, over the two inventories at once. It
reads what is stored — the inventory, the payloads, the posts, the lookups
in date — runs the six signals over it in memory, writes the proposals
back, and takes back the hidden pairs no signal of the run proposes. It
makes no request to either platform, takes no session lease and needs no
key: every input was collected by an earlier pass, which is what makes a
threshold cheap enough to re-try on a whim.

What it may not do is decide. No path from here writes a family; the
confirmed pairs are reached only through ``db/affiliation.py``'s
``confirm_affiliation``, by a confirmation alone.

Log records name channels by id, if at all: a username, a handle, a
title, a description or a link never reaches one, at any level.
"""

import logging
from dataclasses import asdict, dataclass

from itgraph.affiliation.detect import (
    DEFAULT_THRESHOLDS,
    DEFAULT_WEIGHTS,
    InvalidParameterError,
    detect,
    validate_parameters,
)
from itgraph.affiliation.signals import Thresholds, Weights
from itgraph.db.affiliation import (
    CandidateRow,
    list_candidates,
    load_inventory,
    record_run,
    remove_unproposed,
    upsert_candidates,
)
from itgraph.db.session import Database

__all__ = [
    "DetectionSummary",
    "InvalidParameterError",
    "run_detection",
]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DetectionSummary:
    """What a detection run proposed, what it could see, and what awaits
    review.

    The coverage lines are not decoration. Most Telegram channels have no
    stored description, a channel whose YouTube payload is gone has no
    title and no handle, and the two signals that read behaviour speak
    only where a post or a video was stored — a reader shown four
    candidates without the denominators would take that for four problems
    rather than four found among what could be looked at.
    """

    proposed: int
    awaiting_review: int
    tg_channels: int
    tg_with_description: int
    yt_channels: int
    yt_with_payload: int
    yt_with_description: int
    posts_linking: int
    posts_naming_no_channel: int
    refs_outside_inventory: int
    videos_read: int
    # The signals that could not run, by name: no channel holds the data
    # one reads.
    silent: tuple[str, ...]
    thresholds: Thresholds
    weights: Weights
    rows: list[CandidateRow]

    def line(self) -> str:
        """The summary line: how many pairs were proposed, and how many of
        them await review.

        The two numbers diverge for three different reasons — pairs
        already decided, pairs whose channels are already one family, and
        pairs with no seed on either side — and a reader who sees only the
        second would think the run found less than it did.
        """
        line = (
            f"{self.proposed} pair(s) proposed over "
            f"{self.tg_channels} Telegram and {self.yt_channels} YouTube channels"
        )
        if self.awaiting_review != self.proposed:
            line += f", {self.awaiting_review} awaiting review"
        return line

    def coverage_lines(self) -> list[str]:
        """What each signal could see, and which of them could not run."""
        lines = [
            (
                f"descriptions (Telegram): {self.tg_with_description} of "
                f"{self.tg_channels} channels have one, "
                f"{self.tg_channels - self.tg_with_description} do not"
            ),
            (
                f"payloads (YouTube): {self.yt_with_payload} of "
                f"{self.yt_channels} channels have one, "
                f"{self.yt_channels - self.yt_with_payload} do not"
            ),
            (
                f"descriptions (YouTube): {self.yt_with_description} of "
                f"{self.yt_channels} channels have one"
            ),
            (
                f"posts: {self.posts_linking} of the seeds link YouTube, "
                f"{self.posts_naming_no_channel} of them name no channel"
            ),
            f"videos: {self.videos_read} stored ones carry a Telegram link",
        ]
        if self.refs_outside_inventory:
            lines.append(
                f"  {self.refs_outside_inventory} links in descriptions "
                "name channels the inventory does not hold"
            )
        for signal in self.silent:
            # Said in these words on purpose: a signal that could not run
            # anywhere has not found nothing, it has looked nowhere.
            lines.append(
                f"  the {signal} signal produced nothing for lack of data"
            )
        return lines

    def parameter_lines(self) -> list[str]:
        """The values the run used, by the options that set them."""
        return [
            "thresholds: "
            + ", ".join(
                f"--{name.replace('_', '-')}={value}"
                for name, value in asdict(self.thresholds).items()
            ),
            "weights: "
            + ", ".join(
                f"--weight-{name.replace('_', '-')}={value}"
                for name, value in asdict(self.weights).items()
            ),
        ]


async def run_detection(
    database: Database,
    *,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
    weights: Weights = DEFAULT_WEIGHTS,
    limit: int | None = None,
    include_decided: bool = False,
    seeds_only: bool = True,
) -> DetectionSummary:
    """Score every pair the signals propose, store them, read them back.

    Parameters are validated before anything is loaded, so a typo costs
    an error message rather than a run and a table full of proposals
    computed under a threshold nobody meant.

    ``seeds_only`` narrows what is *shown*, never what is computed or
    stored: a pair with no seed on either side is still worth having on
    disk for the week one of them is accepted — while a signal proposes
    it. One no signal proposes any more is removed by the run, hidden as
    it is and never to be raised.
    """
    validate_parameters(thresholds, weights)

    async with database.session() as session:
        inventory = await load_inventory(session)

    detection = detect(inventory, thresholds=thresholds, weights=weights)
    # Counts only: a username, a handle, a title, a description or a link
    # never reaches a log record.
    logger.info(
        "read %d Telegram channels, %d YouTube channels, %d posts and %d "
        "videos; %d pairs proposed",
        detection.tg_channels,
        detection.yt_channels,
        detection.posts_linking,
        detection.videos_read,
        len(detection.candidates),
    )

    async with database.session() as session:
        run_id = await record_run(
            session, detection, thresholds=thresholds, weights=weights
        )
        await upsert_candidates(session, detection.candidates, run_id=run_id)
        # After the upsert, in its transaction: what a run proposes is
        # what it leaves standing.
        await remove_unproposed(session, run_id=run_id)

    async with database.session() as session:
        # Unbounded first, so the count reported is what is reviewable
        # rather than what `--limit` happened to show.
        reviewable = await list_candidates(
            session,
            include_decided=include_decided,
            seeds_only=seeds_only,
        )
        rows = reviewable[:limit] if limit is not None else reviewable

    return DetectionSummary(
        proposed=len(detection.candidates),
        awaiting_review=len(reviewable),
        tg_channels=detection.tg_channels,
        tg_with_description=detection.tg_with_description,
        yt_channels=detection.yt_channels,
        yt_with_payload=detection.yt_with_payload,
        yt_with_description=detection.yt_with_description,
        posts_linking=detection.posts_linking,
        posts_naming_no_channel=detection.posts_naming_no_channel,
        refs_outside_inventory=detection.refs_outside_inventory,
        videos_read=detection.videos_read,
        silent=detection.silent(),
        thresholds=thresholds,
        weights=weights,
        rows=rows,
    )
