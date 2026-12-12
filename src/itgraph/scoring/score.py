"""What a post should have reached by now, and how far past it went.

Pure arithmetic over a baseline and a reading. No database, no clock, no
configuration read from anywhere — the threshold arrives as an argument,
so a replay can try a different one without touching a setting.

The estimate, and every part of it measured rather than assumed:

    expected(age) = channel's reference          ← its own newest posts at 8h
                  × factor                       ← 1 for those; mature → 8h
                                                   for the fallback
                  × curve(age, kind, metric)     ← the shape, per kind

    z = log(actual / expected) / spread          ← spread per metric and kind

**Comments are the exception**, scored as counts in ``scoring/counts.py``:
the same expectation, floored at a twentieth of a comment, as the mean of a
negative binomial with the kind's dispersion, and the z whose upper tail is
the probability of a count at least as large. A counter that is zero in
half its readings has no logarithm worth taking.

The reference is the channel's eight-hour value where it has enough
recent posts to measure one, and its mature median otherwise — which the
kind's factor turns into an eight-hour figure, and which is only as recent
as the history it came from.

**Levels are scored, never ratios**, and that is a correction to what
``docs/RESEARCH.md`` originally specified. A ratio like ``forwards / views``
looks age-free and is not: forwards front-load relative to views, so the
ratio runs about twice its settled value at fifteen minutes and scoring
it against a mature baseline over-alerts young posts. Over-alerting is
the direction that costs trust. A level against its own curve corrects
for age exactly once.

The four metrics stay apart. Views are reach, reactions approval,
forwards an endorsement strong enough to republish, comments as often an
argument as an interest; a combined score would average away the only
distinction worth having.
"""

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from itgraph.scoring.counts import MEAN_FLOOR, count_z
from itgraph.scoring.curves import Curve

__all__ = [
    "COUNTED",
    "Baseline",
    "Best",
    "Reading",
    "Score",
    "Spike",
    "best_per_post",
    "expected",
    "score_metric",
    "score_post",
]


@dataclass(frozen=True, slots=True)
class Baseline:
    """Everything needed to say what one metric should be at one age.

    ``spread`` lives here rather than in the code because it is measured
    and it differs — 0.38 for views against 1.01 for comments, and again
    by channel kind. A constant in the source would quietly outlive the
    measurement it came from and silently apply one metric's shape to
    another.

    ``band_spreads`` is the same quantity measured per age band, and it
    is what a reading is actually divided by. The pooled ``spread`` is
    the fallback for a band with too few residuals to measure its own —
    a slightly wrong ruler at one age costs far less than no scoring at
    that age. Measured, the dispersion runs 1.18 at fifteen minutes
    against 0.98 at eight hours, so one figure for all ages would make
    the threshold mean different things at different points of a post's
    life without saying so.

    ``reference`` and ``factor`` together are the channel's eight-hour
    value: its own, measured, with a factor of 1, or its mature median
    scaled by the kind's factor where it is too quiet for its own.
    """

    reference: float
    factor: float
    curve: Curve
    spread: float | None
    band_spreads: dict[str, float] = field(default_factory=dict)
    # A counted metric's dispersion, for its kind. ``None`` for the others,
    # and for a counted metric whose run measured none, which then scores
    # nothing rather than falling back to a logarithm it cannot describe.
    dispersion: float | None = None

    def spread_at(self, age: timedelta) -> float | None:
        """The dispersion to divide this reading by, or ``None``.

        ``None`` only where the age is outside every band, which is the
        same condition that leaves it without an expectation — so a
        caller that has an expectation always has a ruler for it.
        """
        band = self.curve.bands.band_of(age)
        if band is None:
            return None
        return self.band_spreads.get(band, self.spread)


@dataclass(frozen=True, slots=True)
class Score:
    """One metric of one post, measured against what was expected."""

    metric: str
    age: timedelta
    observed: float
    expected: float
    z: float

    @property
    def times_expected(self) -> float:
        """How many times the expectation, for a person to read.

        A z is comparable across metrics and means nothing to anyone; a
        multiple is the reverse. Both belong in a message.
        """
        return self.observed / self.expected if self.expected > 0 else 0.0


@dataclass(frozen=True, slots=True)
class Spike[C, P]:
    """One post that scored past the threshold, and on what.

    What a raise needs: which post, and the single score it is being
    raised under. Kept here beside ``Score`` rather than in the pass, for
    the reason ``Cascade`` lives in ``tg/alerts/cascade.py`` — the queue
    writer takes this type, and a type defined in the pass would make the
    two import each other.

    ``crossed_at`` is when the first reading past the threshold was
    taken — the moment a live pass could first have seen it. It is what
    decides which spike of a channel heads its event, so it is the
    reading's own ``observed_at``, never the moment of the pass: a replay
    has no passes, and must still pick the same head.
    """

    post_key: tuple[C, P]
    score: Score
    crossed_at: datetime
    # The moment of the reading ``score`` came from, where the queue names
    # that reading — YouTube's, whose alert points at it. ``None`` where
    # nothing reads it, which is Telegram.
    scored_at: datetime | None = None


# The metrics scored as counts: comments, by `Metric.COMMENTS`'s value. A
# string here because this module knows no enum of the database's; a test
# holds the two equal.
COUNTED = frozenset({"comments"})


def expected(baseline: Baseline, age: timedelta) -> float | None:
    """What this metric should be on this channel at this age.

    ``None`` when the age falls outside every fitted band, or the curve
    has no fit there. Not scoring a reading costs nothing — the post has
    others — while inventing a fraction between two measured bands would
    be interpolating a shape nobody measured.
    """
    fraction = baseline.curve.at(age)
    if fraction is None or fraction <= 0:
        return None
    value = baseline.reference * baseline.factor * fraction
    return value if value > 0 else None


def score_metric(
    metric: str,
    observed: float | None,
    age: timedelta,
    baseline: Baseline | None,
) -> Score | None:
    """One metric's score, or ``None`` if it cannot honestly be given.

    Every ``None`` here is a refusal rather than a zero, and the
    distinction is the same one ``derive/metrics.py`` preserves at the
    other end of the pipeline: a channel that publishes no reactions has
    not scored zero on reactions, it has not been measured.

    A reading of zero *is* scored — a post nobody reacted to on a channel
    where they usually do is a real observation, and one the log handles
    by being undefined at zero, so it is floored rather than dropped.
    """
    if observed is None or baseline is None:
        return None
    if metric in COUNTED:
        return _score_count(metric, observed, age, baseline)
    reference = expected(baseline, age)
    dispersion = baseline.spread_at(age)
    if reference is None or dispersion is None or dispersion <= 0:
        return None

    # A zero reading has no logarithm. Floored at half a unit rather than
    # discarded: "fewer than one" is a real and scoreable state, and
    # dropping it would quietly exclude the quietest posts from ever
    # being measured at all.
    value = max(observed, 0.5)
    return Score(
        metric=metric,
        age=age,
        observed=observed,
        expected=reference,
        z=math.log(value / reference) / dispersion,
    )


def _score_count(
    metric: str, observed: float, age: timedelta, baseline: Baseline
) -> Score | None:
    """A counted metric's score: how improbable the count is.

    No dispersion is no score, the refusal ``score_metric`` makes for a
    missing curve: a run measured before counts were scored as counts
    cannot score them, and pretending with a logarithm is the failure this
    exists to replace. A zero expectation is not a refusal, since a
    channel whose posts had no comments is exactly where one comment is
    surprising; it is floored instead.
    """
    if baseline.dispersion is None:
        return None
    fraction = baseline.curve.at(age)
    if fraction is None:
        return None
    mean = max(baseline.reference * baseline.factor * fraction, MEAN_FLOOR)
    return Score(
        metric=metric,
        age=age,
        observed=observed,
        expected=mean,
        z=count_z(round(observed), mean, baseline.dispersion),
    )


def score_post(
    readings: Mapping[str, float | None],
    age: timedelta,
    baselines: Mapping[str, Baseline | None],
    *,
    metrics: tuple[str, ...],
) -> list[Score]:
    """Every metric of one reading that can be scored, highest first.

    Sorted so the caller can take the head and be done: one post raises
    one alert, under the metric that scored highest, because four
    independent alerts would put four messages about the most interesting
    post of the day into the chat inside an hour.

    ``metrics`` is passed rather than taken from the mapping's keys so
    that a metric can be measured and stored while being excluded from
    alerting — which is how comments are handled until they can be
    measured well enough to trust.
    """
    scores = [
        score
        for metric in metrics
        if (
            score := score_metric(
                metric, readings.get(metric), age, baselines.get(metric)
            )
        )
        is not None
    ]
    return sorted(scores, key=lambda entry: entry.z, reverse=True)


@dataclass(frozen=True, slots=True)
class Reading[C, P]:
    """One reading of one post, as the scorer wants it.

    ``age`` is ``observed_at`` minus the publication — computed by the
    caller, never inferred from which sample in the schedule this was meant
    to be. Samples are irregular by design, and a pass assuming the
    schedule was met would mis-age exactly the posts whose sampling was
    unusual.

    ``observed_at`` travels too, because it is when a spike crossed — which
    decides the head of a channel's event — and which reading a score came
    from.
    """

    post_key: tuple[C, P]
    age: timedelta
    values: Mapping[str, float | None]
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class Best:
    """A post's highest score, when it first crossed, and its reading."""

    score: Score
    crossed_at: datetime | None
    scored_at: datetime


def best_per_post[C, P](
    readings: Iterable[Reading[C, P]],
    baseline_for: Callable[[Reading[C, P], str], Baseline | None],
    *,
    metrics: tuple[str, ...],
    threshold: float,
    minimum: Mapping[str, float],
) -> dict[tuple[C, P], Best]:
    """Each post's highest score, across every metric and every reading.

    **One post, one score, and therefore one alert.** Separate alerts per
    metric would put several messages about the most interesting post of
    the day into the chat inside an hour.

    Across readings as well as across metrics: a post is remarkable at the
    age it was most remarkable at, and taking only the newest reading would
    miss a post that was extraordinary early and merely good later.

    The crossing is the *earliest* reading past the threshold, not the best
    one: it is when a live pass could first have raised the post, and so
    what orders a channel's spikes into a head and its folds.

    ``minimum`` sets a metric's score aside, before anything is compared,
    when its count is under the floor: it neither crosses nor becomes the
    post's best, so five comments on a channel that never gets any cannot
    take the alert a post's views had earned.
    """
    best: dict[tuple[C, P], tuple[Score, datetime]] = {}
    crossed: dict[tuple[C, P], datetime] = {}
    for reading in readings:
        scores = [
            score
            for score in score_post(
                reading.values,
                reading.age,
                {metric: baseline_for(reading, metric) for metric in metrics},
                metrics=metrics,
            )
            if score.metric not in minimum
            or score.observed >= minimum[score.metric]
        ]
        if not scores:
            continue
        key = reading.post_key
        current = best.get(key)
        if current is None or scores[0].z > current[0].z:
            best[key] = (scores[0], reading.observed_at)
        if scores[0].z >= threshold and (
            key not in crossed or reading.observed_at < crossed[key]
        ):
            crossed[key] = reading.observed_at
    return {
        key: Best(score=score, crossed_at=crossed.get(key), scored_at=moment)
        for key, (score, moment) in best.items()
    }
