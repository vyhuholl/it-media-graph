"""The role's tasks, run for real against a stub `kubectl`.

Each test states what the cluster answers and reads back what the role called.
No network and no cluster. Task files run on their own wherever one can, since a
whole run takes the longest of anything here.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from roleharness import (
    ANSIBLE_DIR,
    FAKE_KUBECTL,
    HOLDER,
    INPUTS,
    Run,
    load_holder,
    rule,
    run_role,
)

HEAD = "b7d2e4f19a30"
OLD = "a89cb273f885"
HISTORY = (
    f"<base> -> {OLD}, the past\n{OLD} -> {HEAD} (head), the metrics role\n"
)
# The bot's public route, spelled out as every fake input is.
HOST = "bot.example-invalid"
WEBHOOK_SECRET = "test-webhook-secret-for-the-run"
PUBLIC_ROUTE = {
    "itgraph_public_host": HOST,
    "itgraph_webhook_secret": WEBHOOK_SECRET,
}
SECRETS = (
    "itgraph_tg_api_hash",
    "itgraph_bot_token",
    "itgraph_webhook_secret",
    "itgraph_postgres_password",
    "itgraph_bot_postgres_password",
    "itgraph_metrics_postgres_password",
    "itgraph_reader_postgres_password",
    "itgraph_tg_proxy_password",
    "itgraph_yt_api_key",
    "itgraph_yt_summaries_api_key",
    "itgraph_b2_application_key",
)


def secrets_of(name: str = "a") -> list[str]:
    inputs = yaml.safe_load((INPUTS / f"{name}.yml").read_text())
    return [str(inputs[key]) for key in SECRETS if inputs.get(key)]


def pod_answers(
    name: str, phase: str = "Succeeded", logs: str = ""
) -> list[dict[str, Any]]:
    return [
        rule(f"get pod {name} -o jsonpath", phase),
        rule(f"logs pod/{name} ", logs),
    ]


def proxied_answers(
    logs: str, *, phase: str = "Succeeded"
) -> list[dict[str, Any]]:
    """The two probes of a collecting environment's exit: through the
    collector's proxy, and through the subtitles' where a key is configured."""
    return [
        *pod_answers("itgraph-check-proxied", phase=phase, logs=logs),
        *pod_answers("itgraph-check-proxied-youtube", phase=phase, logs=logs),
    ]


@pytest.mark.parametrize(
    ("extra", "names"),
    [
        ({"itgraph_namespace": "Not A Label"}, "itgraph_namespace"),
        (
            {"itgraph_postgres_access_ip": "nowhere"},
            "itgraph_postgres_access_ip",
        ),
        (
            {"itgraph_image": "ghcr.io/example/it-media-graph:v1"},
            "itgraph_image",
        ),
        (
            {"itgraph_proxy_image": "ghcr.io/example/x@sha256:" + "1" * 64},
            "itgraph_proxy_image",
        ),
        (
            {
                "itgraph_postgres_image": "docker.io/library/postgres:17.1@sha256:"
                + "2" * 64
            },
            "of major 16",
        ),
        ({"itgraph_postgres_password": "short"}, "itgraph_postgres_password"),
        (
            {"itgraph_reader_postgres_password": "short"},
            "itgraph_reader_postgres_password",
        ),
        (
            {
                "itgraph_reader_postgres_password": "has a @ in it and is long enough"
            },
            "itgraph_reader_postgres_password",
        ),
        (
            {"itgraph_tg_proxy_password": "has a @ in it and is long enough"},
            "itgraph_tg_proxy_password",
        ),
        (
            {"itgraph_tg_proxy_outbound": {"protocol": "blackhole"}},
            "closes every connection",
        ),
        ({"itgraph_tg_proxy_outbound": {"protocol": "freedom"}}, "`freedom`"),
        # The subtitles' proxy is held to the same, each on its own.
        (
            {"itgraph_yt_proxy_password": "has a @ in it and is long enough"},
            "itgraph_yt_proxy_password",
        ),
        (
            {"itgraph_yt_proxy_outbound": {"protocol": "blackhole"}},
            "itgraph_yt_proxy_outbound closes every connection",
        ),
        (
            {"itgraph_yt_proxy_outbound": {"protocol": "freedom"}},
            "itgraph_yt_proxy_outbound has no protocol",
        ),
        ({"itgraph_b2_application_key": ""}, "all three"),
        ({"itgraph_backup_age_recipient": ""}, "all three"),
        (
            {"itgraph_yt_alert_topic_ru": 0},
            "itgraph_yt_alert_topic_ru go together",
        ),
        (
            {"itgraph_tg_alert_topic": 0},
            "the one chat and its three topics",
        ),
        # A subscriber's id is a private chat's and listed once.
        (
            {"itgraph_bot_subscribers": [-100123]},
            "itgraph_bot_subscribers",
        ),
        (
            {"itgraph_bot_subscribers": [700001, 700001]},
            "itgraph_bot_subscribers",
        ),
        # A limit under one is a reader whose Job fails every night.
        (
            {"itgraph_yt_channel_links_limit": 0},
            "itgraph_yt_channel_links_limit",
        ),
        # The bot's public route and the token Telegram names its updates by:
        # one without the other, and neither outside its form.
        (
            {"itgraph_public_host": HOST},
            "itgraph_public_host and itgraph_webhook_secret go together",
        ),
        (
            {"itgraph_webhook_secret": WEBHOOK_SECRET},
            "itgraph_public_host and itgraph_webhook_secret go together",
        ),
        (
            {"itgraph_public_path": "itgraph"},
            "itgraph_public_path must be",
        ),
        (
            {"itgraph_public_path": "/itgraph/nested"},
            "itgraph_public_path must be",
        ),
        (
            PUBLIC_ROUTE
            | {"itgraph_webhook_secret": "has a blank in it and is long"},
            "itgraph_webhook_secret must be",
        ),
        (
            PUBLIC_ROUTE | {"itgraph_public_host": f"https://{HOST}/itgraph"},
            "itgraph_public_host must be a bare host name",
        ),
        (
            PUBLIC_ROUTE | {"itgraph_ingress_labels": {}},
            "itgraph_ingress_labels",
        ),
        # A route carries its certificate: with no issuer the Ingress would
        # name a Secret that nothing makes.
        (PUBLIC_ROUTE, "itgraph_cluster_issuer"),
    ],
)
def test_a_bad_input_is_refused_before_anything_is_called(
    tmp_path: Path, extra: dict[str, Any], names: str
) -> None:
    run = run_role(tmp_path, "main", extra=extra)

    assert run.failed
    assert names in run.output
    assert run.calls == []
    assert "has a blank in it and is long" not in run.output


def test_a_route_is_refused_where_nothing_is_collected(tmp_path: Path) -> None:
    """Set B does not collect, and so has no public route to give."""
    run = run_role(
        tmp_path,
        "main",
        inputs="b",
        extra=PUBLIC_ROUTE | {"itgraph_cluster_issuer": "letsencrypt"},
    )

    assert run.failed
    assert "itgraph_tg_collection is false" in run.output
    assert run.calls == []
    assert WEBHOOK_SECRET not in run.output


def test_a_real_outbound_is_refused_where_collection_is_off(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        inputs="b",
        extra={"itgraph_tg_proxy_outbound": {"protocol": "vless"}},
    )

    assert run.failed
    assert "a real exit has no business here" in run.output
    assert run.calls == []


def test_a_real_second_outbound_is_refused_where_collection_is_off(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        inputs="b",
        extra={"itgraph_yt_proxy_outbound": {"protocol": "vless"}},
    )

    assert run.failed
    assert "itgraph_yt_proxy_outbound is not `protocol: blackhole`" in (
        run.output
    )
    assert run.calls == []


@pytest.mark.parametrize(
    "extra",
    [
        {"itgraph_yt_api_key": "fakeYoutubeKeyGivenByMistake"},
        {"itgraph_yt_summaries_api_key": "fakeSummariesKeyGivenByMistake"},
        {
            "itgraph_backup_offsite": "b2",
            "itgraph_b2_key_id": "fake-key-id",
            "itgraph_b2_application_key": "fake-application-key",
            "itgraph_backup_age_recipient": "fake-age-recipient",
        },
    ],
)
def test_a_key_or_a_store_is_refused_where_collection_is_off(
    tmp_path: Path, extra: dict[str, Any]
) -> None:
    run = run_role(tmp_path, "main", inputs="b", extra=extra)

    assert run.failed
    # The three inputs are named, and no value of them printed.
    assert "itgraph_yt_api_key must be empty" in run.output
    assert "itgraph_yt_summaries_api_key must be empty" in run.output
    assert "itgraph_backup_offsite must be none" in run.output
    assert run.calls == []
    assert "fakeYoutubeKeyGivenByMistake" not in run.output
    assert "fakeSummariesKeyGivenByMistake" not in run.output
    assert "fake-application-key" not in run.output


@pytest.mark.parametrize(
    "name",
    [
        "itgraph_tg_collection",
        # Empty is how the reader is left out, so leaving it out is refused.
        "itgraph_reader_postgres_password",
        # And how a summaries pass is left out: an inventory that forgets the
        # key fails, rather than a production that silently runs without one.
        "itgraph_yt_summaries_api_key",
    ],
)
def test_a_missing_input_is_refused_by_name(tmp_path: Path, name: str) -> None:
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    del inputs[name]
    custom = tmp_path / "inputs.yml"
    custom.write_text(yaml.safe_dump(inputs))
    # A set of its own, in place of the shared one.
    run = run_role(
        tmp_path,
        "main",
        inputs=str(custom.with_suffix("")),
    )

    assert run.failed
    assert name in run.output
    assert run.calls == []


@pytest.mark.parametrize(
    "address",
    [
        "http://provider.invalid/v1",
        "https://provider.invalid/v1?key=fakeKeyInTheAddress",
        "provider.invalid/v1",
    ],
)
def test_an_address_that_is_not_https_is_refused_before_anything_changes(
    tmp_path: Path, address: str
) -> None:
    """Every summaries request carries the key and what was collected."""
    run = run_role(
        tmp_path,
        "inputs",
        extra={
            "itgraph_yt_summaries_api_key": "fakeSummariesKeyForTheAddress",
            "itgraph_yt_summaries_base_url": address,
        },
    )

    assert run.failed
    assert (
        "itgraph_yt_summaries_base_url must be an HTTPS address" in run.output
    )
    assert run.calls == []
    assert "fakeSummariesKeyForTheAddress" not in run.output


def test_an_address_is_not_asked_of_an_environment_without_a_key(
    tmp_path: Path,
) -> None:
    """No key, no request: the address is nobody's to refuse."""
    run = run_role(tmp_path, "inputs", inputs="b")

    assert not run.failed


# Every public variable whose name took its platform's mark, with the name that
# replaced it. An inventory may still set one under the old name, and nothing would
# read it or say so: the role refuses the run and names both.
RETIRED_VARIABLES = [
    ("itgraph_telegram_api", "itgraph_tg_api"),
    ("itgraph_telegram_api_id", "itgraph_tg_api_id"),
    ("itgraph_telegram_api_hash", "itgraph_tg_api_hash"),
    ("itgraph_telegram_collection", "itgraph_tg_collection"),
    ("itgraph_telegram_alert_topic", "itgraph_tg_alert_topic"),
    ("itgraph_session_path", "itgraph_tg_session_path"),
    ("itgraph_alert_spike_z", "itgraph_tg_alert_spike_z"),
    ("itgraph_baselines_schedule", "itgraph_tg_baselines_schedule"),
    ("itgraph_weekly_schedule", "itgraph_tg_weekly_schedule"),
    ("itgraph_offer_schedule", "itgraph_tg_offer_schedule"),
    ("itgraph_proxy_outbound", "itgraph_tg_proxy_outbound"),
    ("itgraph_proxy_password", "itgraph_tg_proxy_password"),
    ("itgraph_youtube_api_key", "itgraph_yt_api_key"),
    ("itgraph_youtube_alert_topic_en", "itgraph_yt_alert_topic_en"),
    ("itgraph_youtube_alert_topic_ru", "itgraph_yt_alert_topic_ru"),
    ("itgraph_youtube_alert_spike_z", "itgraph_yt_alert_spike_z"),
    ("itgraph_youtube_backfill_enabled", "itgraph_yt_backfill_enabled"),
    ("itgraph_subtitles_daily_videos", "itgraph_yt_subtitles_daily_videos"),
    ("itgraph_subtitles_run_videos", "itgraph_yt_subtitles_run_videos"),
    (
        "itgraph_subtitles_monthly_gigabytes",
        "itgraph_yt_subtitles_monthly_gigabytes",
    ),
    (
        "itgraph_subtitles_backfill_enabled",
        "itgraph_yt_subtitles_backfill_enabled",
    ),
    ("itgraph_proxy_outbound_youtube", "itgraph_yt_proxy_outbound"),
    ("itgraph_proxy_password_youtube", "itgraph_yt_proxy_password"),
]


def an_accepted_value(name: str) -> Any:
    """What the role already runs on for this variable: the synthetic set's
    value where it gives one, and elsewhere the role's own default."""
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    if name in inputs:
        return inputs[name]
    defaults = yaml.safe_load(
        (ANSIBLE_DIR / "itgraph" / "defaults" / "main.yml").read_text()
    )
    assert name in defaults, name
    return defaults[name]


# Every pair in one run: the refusal names each old name with the one that
# replaced it — not the first alone, as a loop of assertions stopped at its
# first failure — and nothing was called for any of them.
def test_every_variable_under_a_retired_name_is_refused_and_named(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "inputs",
        extra={old: "set under the old name" for old, _ in RETIRED_VARIABLES},
    )

    assert run.failed
    for old, new in RETIRED_VARIABLES:
        assert (
            f"{old} is a name this role no longer reads: set {new} instead"
            in run.output
        )
    assert run.calls == []


# One name alone, which another retired name begins: it alone is named. A
# lookup hands back what it found as one text, and without a list the shorter
# name is found inside it.
def test_a_retired_name_another_one_begins_is_not_named_for_it(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path, "inputs", extra={"itgraph_proxy_outbound_youtube": "set"}
    )

    assert run.failed
    assert (
        "itgraph_proxy_outbound_youtube is a name this role no longer reads"
        in run.output
    )
    assert (
        "itgraph_proxy_outbound is a name this role no longer reads"
        not in run.output
    )


def test_the_same_variables_under_their_new_names_pass(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "inputs",
        extra={new: an_accepted_value(new) for _, new in RETIRED_VARIABLES},
    )

    assert not run.failed, run.output


@pytest.mark.parametrize("password", ["", "fakeReaderPasswordLongEnough"])
def test_the_readers_password_may_be_empty(
    tmp_path: Path, password: str
) -> None:
    run = run_role(
        tmp_path,
        "inputs",
        extra={"itgraph_reader_postgres_password": password},
    )

    assert not run.failed, run.output


def apply_extra(stdin: str = "kind: Thing\n") -> dict[str, Any]:
    return {
        "__itgraph_what": "a stream",
        "__itgraph_stream": stdin,
    }


def test_an_unchanged_stream_is_not_applied(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "apply", rules=[rule("^diff ", rc=0)], extra=apply_extra()
    )

    assert not run.failed, run.output
    assert len(run.called("diff")) == 1
    assert run.called("apply") == []


def test_a_changed_stream_is_applied_with_the_same_field_manager(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path, "apply", rules=[rule("^diff ", rc=1)], extra=apply_extra()
    )

    assert not run.failed, run.output
    [applied] = run.called("apply")
    assert "--server-side" in applied["args"]
    assert "--field-manager=itgraph" in applied["args"]
    assert applied["stdin"].startswith("kind: Thing")


def test_a_failed_diff_fails_the_run(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "apply", rules=[rule("^diff ", rc=2)], extra=apply_extra()
    )

    assert run.failed
    assert run.called("apply") == []


def test_a_check_only_diffs(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", rc=1),
            rule("get namespace itgraph", "namespace/itgraph"),
        ],
        arguments=["--check", "--diff"],
    )

    assert not run.failed, run.output
    assert run.changing() == []
    assert len(run.called("diff")) == 9


def test_a_secrets_diff_is_never_shown(tmp_path: Path) -> None:
    # --diff shows what a run would change; a Secret's change is the Secret.
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", "MARKER-LINE\n", rc=1),
            rule("get namespace itgraph", "namespace/itgraph"),
        ],
        arguments=["--check", "--diff"],
    )

    assert not run.failed, run.output
    shown = {
        section.split("]")[0]: section
        for section in run.output.split("TASK [")
        if section.startswith("itgraph : Show the diff of ")
    }
    assert "MARKER-LINE" in shown["itgraph : Show the diff of foundation"], (
        shown
    )
    for secret in ("secrets", "proxy"):
        assert (
            "MARKER-LINE" not in shown[f"itgraph : Show the diff of {secret}"]
        )


def test_a_check_on_a_new_namespace_says_what_it_leaves_out(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[rule("^diff ", rc=1), rule("get namespace itgraph", "")],
        arguments=["--check"],
    )

    assert not run.failed, run.output
    assert "does not exist yet" in run.output
    assert run.changing() == []
    assert len(run.called("diff")) == 1


# How a lock names whoever holds it where no run can be looked up.
OLDER_RELEASE = "itgraph"
ANOTHER_MACHINE = "elsewhere/1/1"
HELD_BY = ["a run that is going", "an older release", "another machine"]
CONFLICT = (
    'Error from server (Conflict): error when replacing "Lease": Operation cannot '
    'fulfilled on leases.coordination.k8s.io "itgraph-deploy": the object has been '
    "modified; please apply your changes to the latest version and try again"
)
NOT_FOUND = (
    'Error from server (NotFound): error when replacing "Lease": '
    'leases.coordination.k8s.io "itgraph-deploy" not found'
)
# A helper that answers `me` with more than a Lease allows for a name.
TOO_LONG = (
    f"{shlex.quote(sys.executable)} -c {shlex.quote('print("x" * 200)')}"
)

# A stub put in front of the stand-in `kubectl`: it passes every call on, and
# at the call that takes the lock writes what the helper says of the name in
# it — this machine's, a playbook's, and going — while the run is still going.
VERDICT = """\
import json
import subprocess
import sys
import types
from pathlib import Path

import yaml

verdict, helper, stand_in, *words = sys.argv[1:]
given = sys.stdin.read()
if words[:1] == ["create"]:
    holder = types.ModuleType("holder")
    exec(Path(helper).read_text(), holder.__dict__)
    identity = yaml.safe_load(given)["spec"]["holderIdentity"]
    machine, pid, _ = identity.split("/")
    found = holder.read(int(pid))
    Path(verdict).write_text(
        json.dumps(
            [
                machine == holder.machine(),
                holder.is_run(found.arguments),
                holder.alive(identity) == "alive",
            ]
        )
    )
said = subprocess.run(
    [sys.executable, stand_in, *words], input=given, text=True, capture_output=True
)
sys.stdout.write(said.stdout)
sys.stderr.write(said.stderr)
raise SystemExit(said.returncode)
"""


def holder() -> ModuleType:
    """The helper as a module, to name a process the way it does."""
    return load_holder()


def who_holds_it(held_by: str) -> str:
    if held_by == "a run that is going":
        helper = holder()
        pid = os.getpid()
        return f"{helper.machine()}/{pid}/{helper.read(pid).started}"
    return {
        "an older release": OLDER_RELEASE,
        "another machine": ANOTHER_MACHINE,
    }[held_by]


def a_run_that_ended() -> str:
    """The name of a run that has ended: a process started for this, and gone."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return f"{holder().machine()}/{child.pid}/0"


def lease_as(held_by: str, age_seconds: int) -> str:
    """The lock as the cluster returns it, taken by `held_by` so many seconds
    before the frozen moment."""
    from datetime import UTC, datetime, timedelta

    taken = datetime(2026, 11, 6, 12, 0, tzinfo=UTC) - timedelta(
        seconds=age_seconds
    )
    return json.dumps(
        {
            "apiVersion": "coordination.k8s.io/v1",
            "kind": "Lease",
            "metadata": {
                "name": "itgraph-deploy",
                "namespace": "itgraph",
                "resourceVersion": "76543",
            },
            "spec": {
                "holderIdentity": held_by,
                "leaseDurationSeconds": 7200,
                "acquireTime": taken.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            },
        }
    )


def lock_rules(*readings: str) -> list[dict[str, Any]]:
    """What the cluster says of the lock at each reading, the last of them from
    then on. No lock at all is an empty reading."""
    return [
        *(rule("get lease", reading, times=1) for reading in readings[:-1]),
        rule("get lease", readings[-1]),
    ]


FREE = ""
FROZEN = {"__itgraph_lock_now": "2026-11-06T12:00:00.000000Z"}
# The same moment, as the lock's: a run that has just taken it.
LOCKED = {**FROZEN, "__itgraph_locked_at": FROZEN["__itgraph_lock_now"]}


def test_the_lock_names_the_run_that_took_it_while_it_is_taking_it(
    tmp_path: Path,
) -> None:
    # Read as the lock is taken, by a stub put in front of the stand-in: the
    # name is of this machine, of a process that is going, and of the playbook.
    verdict, stub = tmp_path / "verdict", tmp_path / "kubectl.py"
    stub.write_text(VERDICT)
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(FREE),
        extra={
            "itgraph_kubectl": [
                sys.executable,
                str(stub),
                str(verdict),
                str(HOLDER),
                str(FAKE_KUBECTL),
            ]
        },
    )

    assert not run.failed, run.output
    assert json.loads(verdict.read_text()) == [True, True, True]
    [created] = run.called("create")
    identity = yaml.safe_load(created["stdin"])["spec"]["holderIdentity"]

    # The run has ended with its answer, its process with it, as the helper says.
    assert holder().alive(identity) == "dead"


def test_the_lock_a_run_that_ended_left_is_taken_over_at_its_first_reading(
    tmp_path: Path,
) -> None:
    ended = a_run_that_ended()
    run = run_role(
        tmp_path, "lock", rules=lock_rules(lease_as(ended, 60)), extra=FROZEN
    )

    assert not run.failed, run.output
    assert len(run.called("get", "lease")) == 1
    assert run.called("delete", "lease") == []
    assert run.called("create") == []
    [replaced] = run.called("replace")
    lease = yaml.safe_load(replaced["stdin"])
    assert lease["metadata"]["resourceVersion"] == "76543"
    assert lease["spec"]["acquireTime"] == FROZEN["__itgraph_lock_now"]
    # Taken in this run's own name, and not the ended one's.
    assert lease["spec"]["holderIdentity"] != ended
    assert lease["spec"]["holderIdentity"].split("/")[0] == holder().machine()


@pytest.mark.parametrize("held_by", HELD_BY)
def test_a_lock_two_hours_old_is_taken_over_whatever_holds_it(
    tmp_path: Path, held_by: str
) -> None:
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(lease_as(who_holds_it(held_by), 7200)),
        extra=FROZEN,
    )

    assert not run.failed, run.output
    assert len(run.called("get", "lease")) == 1
    [replaced] = run.called("replace")
    assert yaml.safe_load(replaced["stdin"])["metadata"][
        "resourceVersion"
    ] == ("76543")
    assert run.called("delete", "lease") == []
    assert run.called("create") == []


@pytest.mark.parametrize("held_by", HELD_BY)
def test_a_lock_a_second_short_of_two_hours_is_waited_for(
    tmp_path: Path, held_by: str
) -> None:
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(lease_as(who_holds_it(held_by), 7199), FREE),
        extra=FROZEN,
    )

    assert not run.failed, run.output
    # Read twice, and nothing of the other run's taken or removed.
    assert len(run.called("get", "lease")) == 2
    assert run.called("replace") == []
    assert run.called("delete", "lease") == []
    assert len(run.called("create")) == 1


def test_a_lock_outliving_an_hour_given_as_text_is_taken_over(
    tmp_path: Path,
) -> None:
    # A number given on the command line arrives as text. The life is still that
    # hour and one more: 3620 seconds, and this lock is ten past it.
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(lease_as(ANOTHER_MACHINE, 3630)),
        extra={**FROZEN, "__itgraph_jobs_wait": "20"},
    )

    assert not run.failed, run.output
    assert len(run.called("replace")) == 1


def test_a_poll_given_as_text_is_waited_by(tmp_path: Path) -> None:
    # The e2e gives both as text on the command line; a wait counts by the poll.
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(
            lease_as(who_holds_it("a run that is going"), 60), FREE
        ),
        extra={
            **FROZEN,
            "__itgraph_jobs_wait": "20",
            "__itgraph_lock_poll": "0",
        },
    )

    assert not run.failed, run.output
    assert len(run.called("get", "lease")) == 2
    assert run.called("replace") == []
    assert len(run.called("create")) == 1


def test_losing_the_race_for_the_lock_changes_nothing_else(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "lock",
        rules=[
            rule("get lease", FREE),
            rule("^create ", rc=1, stderr="already exists"),
        ],
    )

    assert run.failed
    assert [call for call in run.changing() if "create" not in call] == []


def test_losing_the_race_for_a_takeover_changes_nothing_else(
    tmp_path: Path,
) -> None:
    # Another waiter replaced the lock first: what was read is no longer there.
    run = run_role(
        tmp_path,
        "lock",
        rules=[
            rule("get lease", lease_as(a_run_that_ended(), 60)),
            rule(" replace -f -", rc=1, stderr=CONFLICT),
        ],
        extra=FROZEN,
    )

    assert run.failed
    assert "Conflict" in run.output
    assert len(run.called("replace")) == 1
    assert [call for call in run.changing() if "replace" not in call] == []


def test_a_lock_gone_before_its_takeover_is_created(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "lock",
        rules=[
            rule("get lease", lease_as(a_run_that_ended(), 60)),
            rule(" replace -f -", rc=1, stderr=NOT_FOUND),
        ],
        extra=FROZEN,
    )

    assert not run.failed, run.output
    assert len(run.called("replace")) == 1
    [created] = run.called("create")
    # Created fresh: no version of what was read goes with it.
    assert (
        "resourceVersion" not in yaml.safe_load(created["stdin"])["metadata"]
    )


@pytest.mark.parametrize("helper_says", ["nothing", "a name too long"])
def test_where_no_run_can_be_named_the_lock_names_the_project(
    tmp_path: Path, helper_says: str
) -> None:
    # Such a lock goes by its age, as one left by a release that named none.
    asking = {"nothing": "true", "a name too long": TOO_LONG}[helper_says]
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(FREE),
        extra={"__itgraph_holder_help": asking},
    )

    assert not run.failed, run.output
    [created] = run.called("create")
    assert (
        yaml.safe_load(created["stdin"])["spec"]["holderIdentity"] == "itgraph"
    )


def test_the_helper_failing_to_run_fails_the_run_at_the_lock(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "lock",
        rules=lock_rules(FREE),
        extra={"__itgraph_holder_help": "false"},
    )

    assert run.failed
    assert "returned 1" in run.output
    assert run.calls == []


def role_extra(key: str = "bot") -> dict[str, Any]:
    return {
        "__itgraph_role": {
            "key": key,
            "role": "itgraph_bot",
            "password": "fakeNewPasswordForThisRole",
        }
    }


def marks_read(**annotations: str) -> dict[str, Any]:
    """The Secret's marks as a deploy reads them once for every role
    (tasks/deploy.yml), and hands to each."""
    return {
        "__itgraph_password_marks": {
            "stdout": json.dumps({"metadata": {"annotations": annotations}})
        }
    }


def test_a_password_reaches_psql_on_stdin_alone(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "password", extra={**role_extra(), **marks_read()}
    )

    assert not run.failed, run.output
    [altered] = [call for call in run.calls if "psql" in call["args"]]
    assert "ALTER ROLE itgraph_bot LOGIN PASSWORD" in altered["stdin"]
    for call in run.calls:
        assert "fakeNewPasswordForThisRole" not in " ".join(call["args"])
    assert "fakeNewPasswordForThisRole" not in run.output
    # The Secret is not asked for its marks here: a deploy read them once.
    assert run.called("get", "secret") == []
    [marked] = run.called("annotate")
    assert "itgraph-postgres" in marked["args"]


def test_a_password_already_set_is_not_set_again(tmp_path: Path) -> None:
    import hashlib

    hash_of = hashlib.sha256(b"fakeNewPasswordForThisRole").hexdigest()
    run = run_role(
        tmp_path,
        "password",
        extra={
            **role_extra(),
            **marks_read(**{"itgraph/password-bot": hash_of}),
        },
    )

    assert not run.failed, run.output
    assert [call for call in run.calls if "psql" in call["args"]] == []
    # Nor is its mark written again: it is as declared.
    assert run.called("annotate") == []


def test_a_failed_password_is_not_marked_as_set(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "password",
        rules=[rule(" psql ", rc=1)],
        extra={**role_extra(), **marks_read()},
    )

    assert run.failed
    assert run.called("annotate") == []
    assert "fakeNewPasswordForThisRole" not in run.output


def reader_extra(
    password: str = "fakeNewPasswordForTheReader",
) -> dict[str, Any]:
    return {
        "__itgraph_role": {
            "key": "reader",
            "role": "itgraph_reader",
            "password": password,
            "end_sessions": True,
        }
    }


def changes(run: Run) -> list[str]:
    """What the run gave psql to change, statement by statement."""
    return [call["stdin"] for call in run.calls if "-f" in call["args"]]


def test_a_new_reader_password_ends_its_sessions_after_the_change(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "password",
        extra={**reader_extra(), **marks_read()},
    )

    assert not run.failed, run.output
    [statements] = changes(run)
    altered = statements.index("ALTER ROLE itgraph_reader LOGIN PASSWORD")
    ended = statements.index("pg_terminate_backend")
    assert altered < ended
    assert "usename = 'itgraph_reader'" in statements
    [marked] = run.called("annotate")
    assert any(
        arg.startswith("itgraph/password-reader=") for arg in marked["args"]
    )
    for call in run.calls:
        assert "fakeNewPasswordForTheReader" not in " ".join(call["args"])
    assert "fakeNewPasswordForTheReader" not in run.output


def test_a_new_bot_password_ends_no_session(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "password",
        extra={**role_extra(), **marks_read()},
    )

    assert not run.failed, run.output
    [statements] = changes(run)
    assert "pg_terminate_backend" not in statements


@pytest.mark.parametrize(
    ("can_log_in", "mark"),
    [
        ("t", None),  # a login given by hand
        ("f", "a-stale-mark"),  # a run that died before removing the mark
        ("t", "a-mark"),  # a password set by an earlier run
    ],
)
def test_an_empty_password_takes_the_login_away(
    tmp_path: Path, can_log_in: str, mark: str | None
) -> None:
    run = run_role(
        tmp_path,
        "password",
        rules=[rule("rolcanlogin", can_log_in)],
        extra={
            **reader_extra(""),
            **marks_read(
                **({"itgraph/password-reader": mark} if mark else {})
            ),
        },
    )

    assert not run.failed, run.output
    [statements] = changes(run)
    taken = statements.index(
        "ALTER ROLE itgraph_reader NOLOGIN PASSWORD NULL;"
    )
    assert taken < statements.index("pg_terminate_backend")
    removed = run.called("annotate", "itgraph/password-reader-")
    assert len(removed) == (1 if mark else 0)
    assert [c for c in run.called("annotate") if c not in removed] == []


def test_an_empty_password_on_a_role_that_cannot_log_in_changes_nothing(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "password",
        rules=[rule("rolcanlogin", "f")],
        extra={**reader_extra(""), **marks_read()},
    )

    assert not run.failed, run.output
    assert changes(run) == []
    assert run.changing() == []


SCHEDULES = {
    "items": [
        {"metadata": {"name": "itgraph-detect"}, "spec": {}},
        {"metadata": {"name": "itgraph-backup"}, "spec": {"suspend": False}},
        {
            "metadata": {"name": "itgraph-tg-baselines"},
            "spec": {"suspend": True},
        },
    ]
}
MARK = "itgraph/suspended-by-run"
# What a run writes to suspend a schedule, and to put it back: the flag and
# the mark of who set it, in one patch.
SUSPENDING = (
    '{"spec": {"suspend": true}, "metadata": {"annotations": '
    '{"itgraph/suspended-by-run": "true"}}}'
)
PUTTING_BACK = (
    '{"spec": {"suspend": false}, "metadata": {"annotations": '
    '{"itgraph/suspended-by-run": null}}}'
)


def cronjobs(*items: tuple[str, bool, bool]) -> dict[str, Any]:
    """The namespace's schedules as the role reads them: each by its name, by
    whether it is suspended, and by whether a run marked it so."""
    return {
        "items": [
            {
                "metadata": {
                    "name": name,
                    "annotations": {MARK: "true"} if marked else {},
                },
                "spec": {"suspend": suspended},
            }
            for name, suspended, marked in items
        ]
    }


def job_line(
    name: str,
    started: str = "",
    deadline: int | None = None,
    *,
    running: bool = False,
) -> str:
    """A Job as the role reads it: its name, when it started, its deadline in seconds, its conditions."""
    conditions = "" if running else "SuccessCriteriaMet,Complete"
    return f"{name} {started} {deadline if deadline is not None else ''} {conditions}\n"


def stopping_rules() -> list[dict[str, Any]]:
    return [
        rule("get cronjobs", json.dumps(SCHEDULES)),
        rule(
            "get jobs",
            job_line("itgraph-detect-1", "2026-11-06T11:50:00Z", 3000),
        ),
        rule("get deployment itgraph-watch", "deployment.apps/itgraph-watch"),
        rule("get deployment itgraph-bot", ""),
        rule("get pods -l app=itgraph-watch", ""),
    ]


def test_writers_stop_and_a_suspended_schedule_is_left_alone(
    tmp_path: Path,
) -> None:
    run = run_role(tmp_path, "quiesce", rules=stopping_rules(), extra=LOCKED)

    assert not run.failed, run.output
    patched = [call["args"] for call in run.called("patch")]
    assert {args[args.index("cronjob") + 1] for args in patched} == {
        "itgraph-detect",
        "itgraph-backup",
    }
    # Each in one patch: the flag, and the mark of a run having set it.
    assert {args[args.index("-p") + 1] for args in patched} == {SUSPENDING}
    # Marked before it is stopped, and only what exists.
    [marked] = run.called("annotate")
    assert "itgraph-watch" in marked["args"]
    assert "itgraph/stopped-by-run=true" in marked["args"]
    [scaled] = run.called("scale")
    assert "itgraph-watch" in scaled["args"]
    assert "--replicas=0" in scaled["args"]
    # The console's own Job is no writer to wait for.
    assert all(
        "itgraph/console!=true" in call["args"]
        for call in run.called("get", "jobs")
    )


def test_a_running_job_is_waited_for(tmp_path: Path) -> None:
    started = "2026-11-06T11:59:30Z"
    run = run_role(
        tmp_path,
        "quiesce",
        rules=[
            rule("get cronjobs", json.dumps({"items": []})),
            rule(
                "get jobs",
                job_line("itgraph-detect-1", started, 3000, running=True),
                times=1,
            ),
            rule("get jobs", job_line("itgraph-detect-1", started, 3000)),
        ],
        extra=LOCKED,
    )

    assert not run.failed, run.output
    # Asked until it has ended.
    assert len(run.called("get", "jobs")) == 2


def test_a_job_is_asked_about_for_as_long_as_its_deadline_allows(
    tmp_path: Path,
) -> None:
    # Asked more times than a run once gave every Job alike: this one's deadline
    # lets it run for 55 minutes, and it ends on the sixty-third ask.
    started = "2026-11-06T11:57:00Z"
    run = run_role(
        tmp_path,
        "quiesce",
        rules=[
            rule("get cronjobs", json.dumps({"items": []})),
            rule(
                "get jobs",
                job_line(
                    "itgraph-yt-subtitles-1", started, 3300, running=True
                ),
                times=62,
            ),
            rule(
                "get jobs", job_line("itgraph-yt-subtitles-1", started, 3300)
            ),
        ],
        extra=LOCKED,
    )

    assert not run.failed, run.output
    assert len(run.called("get", "jobs")) == 63


@pytest.mark.parametrize(
    ("name", "started_ago", "deadline"),
    [
        ("itgraph-embed-backfill", 60, 43200),
        ("itgraph-by-hand", 60, None),
        ("itgraph-pending", None, None),
    ],
)
def test_a_job_still_running_when_the_hour_is_up_stops_it_naming_it(
    tmp_path: Path, name: str, started_ago: int | None, deadline: int | None
) -> None:
    from datetime import UTC, datetime, timedelta

    # The clock runs for real and the hour is two seconds, the delay one: with no
    # delay the asks would outpace the clock, and the count would end the loop.
    taken = datetime.now(UTC)
    started = (
        (taken - timedelta(seconds=started_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        if started_ago is not None
        else ""
    )
    run = run_role(
        tmp_path,
        "quiesce",
        rules=[
            rule("get jobs", job_line(name, started, deadline, running=True)),
            *stopping_rules(),
        ],
        extra={
            "__itgraph_locked_at": taken.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "__itgraph_jobs_wait": 2,
            "__itgraph_jobs_delay": 1,
        },
    )

    assert run.failed
    assert name in run.output, run.output
    assert "still running an hour after this run took its lock" in run.output
    assert f"delete job {name}" in run.output
    # A person decides about it, knowing what it was doing: nothing is stopped.
    assert run.called("scale") == []


def test_a_job_still_running_past_its_deadline_stops_it_naming_it(
    tmp_path: Path,
) -> None:
    # Its deadline, and the margin past it, fell three minutes before the frozen moment.
    run = run_role(
        tmp_path,
        "quiesce",
        rules=[
            rule(
                "get jobs",
                job_line(
                    "itgraph-yt-refresh-1",
                    "2026-11-06T11:50:00Z",
                    300,
                    running=True,
                ),
            ),
            *stopping_rules(),
        ],
        extra=LOCKED,
    )

    assert run.failed
    assert (
        "itgraph-yt-refresh-1 is still running past its deadline, where Kubernetes "
        "should have ended it"
    ) in run.output, run.output
    assert "delete job itgraph-yt-refresh-1" in run.output
    assert run.called("scale") == []


@pytest.mark.parametrize(
    ("suspended_here", "left", "put_back"),
    [
        (
            ["itgraph-detect", "itgraph-backup"],
            [],
            ["itgraph-backup", "itgraph-detect"],
        ),
        ([], ["itgraph-yt-refresh"], ["itgraph-yt-refresh"]),
        (
            ["itgraph-detect"],
            ["itgraph-yt-refresh"],
            ["itgraph-detect", "itgraph-yt-refresh"],
        ),
        # A run that suspended nothing and found nothing left touches nothing.
        ([], [], []),
    ],
)
def test_the_schedules_go_back_and_no_other(
    tmp_path: Path,
    suspended_here: list[str],
    left: list[str],
    put_back: list[str],
) -> None:
    run = run_role(
        tmp_path,
        "resume",
        extra={
            "__itgraph_suspending": suspended_here,
            "__itgraph_left_suspended": left,
        },
    )

    assert not run.failed, run.output
    patched = [call["args"] for call in run.called("patch")]
    assert (
        sorted(args[args.index("cronjob") + 1] for args in patched) == put_back
    )
    assert all(PUTTING_BACK in args for args in patched)


def test_a_schedule_a_run_left_suspended_is_not_suspended_again(
    tmp_path: Path,
) -> None:
    # A run that did not finish left the baselines suspended; the weekly one
    # an operator suspended. Neither is this run's to suspend.
    left = cronjobs(
        ("itgraph-detect", False, False),
        ("itgraph-tg-baselines", True, True),
        ("itgraph-tg-weekly", True, False),
    )
    run = run_role(
        tmp_path,
        "quiesce",
        rules=[rule("get cronjobs", json.dumps(left)), *stopping_rules()[1:]],
        extra=LOCKED,
    )

    assert not run.failed, run.output
    patched = [call["args"] for call in run.called("patch")]
    assert [args[args.index("cronjob") + 1] for args in patched] == [
        "itgraph-detect"
    ]


def test_a_schedule_since_deleted_is_no_failure(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "resume",
        rules=[rule("patch cronjob", rc=1, stderr="NotFound")],
        extra={"__itgraph_suspending": ["itgraph-alerts"]},
    )

    assert not run.failed, run.output


# What the role asks of a database that is there. First the catalogue — which
# channels table, whether the schema's version is kept, how many columns lost
# their type — then of the tables that answer names, the channels and the
# version in one.
CATALOGUE_READ = r"pg_attribute"
COUNTED = r"count\(\*\) FROM (tg_)?channels"
HELD_READ = rf"string_agg\(version_num|{COUNTED}"


def state_rules(
    *,
    channels: str = "12",
    table: str = "tg_channels",
    dangling: str = "0",
    version: str = OLD,
    versioned: bool = True,
    history: str = HISTORY,
) -> list[dict[str, Any]]:
    """The answers of a database that is there and whole, as they stand before
    anything runs."""
    asked = [
        rule(
            "get statefulset itgraph-postgres",
            "statefulset.apps/itgraph-postgres",
        ),
        rule(
            CATALOGUE_READ, f"{table}|{'t' if versioned else 'f'}|{dangling}\n"
        ),
    ]
    if table != "-" or versioned:
        held = "|".join([channels] * (table != "-") + [version] * versioned)
        asked.append(rule(HELD_READ, held + "\n"))
    return [
        *asked,
        # The version asked again after anything may have migrated: at head from
        # then on, as a migration leaves it.
        rule("version_num FROM alembic_version", HEAD + "\n"),
        *pod_answers("itgraph-check-revisions", logs=history),
    ]


def test_every_pod_the_role_runs_once_waits_for_the_network_policies(
    tmp_path: Path,
) -> None:
    """A new pod is refused for a moment, and `curl` does not ask twice."""
    run = run_role(
        tmp_path,
        "exit_check",
        rules=[
            *pod_answers("itgraph-check-direct", logs=ADDRESS),
            *proxied_answers(OTHER),
        ],
    )

    assert not run.failed, run.output
    created = [yaml.safe_load(call["stdin"]) for call in run.called("create")]
    # Direct, through the collector's proxy, and through the subtitles'.
    assert len(created) == 3
    for pod in created:
        [init] = pod["spec"]["initContainers"]
        assert init["command"][0] == "sleep"
        assert init["securityContext"]["readOnlyRootFilesystem"] is True
        assert init["image"] == pod["spec"]["containers"][0]["image"]
    # Each carries the one-shot label, by which the pods a killed run left are
    # found; and each probe reads its proxy's password from that proxy's Secret.
    assert all(
        pod["metadata"]["labels"]["itgraph/one-shot"] == "true"
        for pod in created
    )
    by_name = {pod["metadata"]["name"]: pod for pod in created}
    collector, subtitles = (
        by_name["itgraph-check-proxied"],
        by_name["itgraph-check-proxied-youtube"],
    )
    assert collector["spec"]["containers"][0]["envFrom"] == [
        {"secretRef": {"name": "itgraph-telegram"}}
    ]
    assert subtitles["spec"]["containers"][0]["envFrom"] == [
        {"secretRef": {"name": "itgraph-youtube-exit"}}
    ]
    assert collector["metadata"]["labels"] == {
        "app": "itgraph-check-proxied",
        "itgraph/one-shot": "true",
        "itgraph/telegram": "true",
    }
    assert subtitles["metadata"]["labels"] == {
        "app": "itgraph-check-proxied-youtube",
        "itgraph/one-shot": "true",
        "itgraph/youtube": "true",
    }
    assert (
        collector["spec"]["containers"][0]["command"]
        == (subtitles["spec"]["containers"][0]["command"])
    )


def test_a_schema_at_head_is_not_behind(tmp_path: Path) -> None:
    run = run_role(tmp_path, "database_state", rules=state_rules(version=HEAD))

    assert not run.failed, run.output
    # The pod asking the image holds no credential and reaches nothing.
    [created] = run.called("create")
    assert "secretRef" not in created["stdin"]
    assert "itgraph/database" not in created["stdin"]


# A database nobody has made a table in: the first deploy's. Nothing is counted
# and no version read, since either would be an error read as zero or as none.
def test_a_database_with_no_tables_is_asked_nothing_of_its_tables(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "database_state",
        rules=state_rules(table="-", versioned=False),
    )

    assert not run.failed, run.output
    [asked] = run.called("psql")
    assert not re.search(HELD_READ, " ".join(asked["args"]))


def test_a_broken_database_stops_a_run(tmp_path: Path) -> None:
    run = run_role(tmp_path, "database_state", rules=state_rules(dangling="3"))

    assert run.failed
    assert "3 column(s) reference a type" in run.output
    assert "deploy/runbook.md" in run.output
    assert run.called("create") == []


def test_a_failed_count_is_not_read_as_empty(tmp_path: Path) -> None:
    # The stub answers by the first rule that matches: the failing one stands first.
    run = run_role(
        tmp_path,
        "database_state",
        rules=[rule(COUNTED, rc=2, stderr="no such thing"), *state_rules()],
    )

    assert run.failed
    assert run.called("create") == []


@pytest.mark.parametrize("probe", [CATALOGUE_READ, COUNTED])
@pytest.mark.parametrize(
    "answer", [{"rc": 1}, {"stdout": "\n"}], ids=["none", "empty"]
)
def test_a_probe_that_could_not_answer_stops_a_run(
    tmp_path: Path, probe: str, answer: dict[str, Any]
) -> None:
    """An error, or an empty line where a field was to be: neither is an answer,
    whichever of the two calls it comes from."""
    run = run_role(
        tmp_path,
        "database_state",
        rules=[rule(probe, **answer), *state_rules()],
    )

    assert run.failed
    assert run.called("create") == []


@pytest.mark.parametrize("table", ["tg_channels", "channels"])
def test_the_channels_are_counted_under_either_name(
    tmp_path: Path, table: str
) -> None:
    """The first deploy of the prefixed tables still finds `channels`.

    So does a database left at an older revision. Under either name the
    channels are counted, and a broken database stops the run.
    """
    run = run_role(
        tmp_path,
        "database_state",
        rules=state_rules(table=table, channels="12", dangling="3"),
    )

    assert run.failed
    assert "in a database holding 12 channels" in run.output.replace("\n", " ")
    [counted] = [c for c in run.joined() if re.search(COUNTED, c)]
    assert f"count(*) FROM {table}" in counted


def test_no_channels_table_counts_none(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "database_state",
        rules=state_rules(table="-", dangling="3", version=HEAD),
    )

    assert not run.failed, run.output
    assert [c for c in run.joined() if re.search(COUNTED, c)] == []


def test_a_schema_ahead_of_the_image_names_both(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "database_state", rules=state_rules(version="ffffffffffff")
    )

    assert run.failed
    assert "ffffffffffff" in run.output
    assert HEAD in run.output


def test_an_image_that_names_no_head_stops_a_run(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "database_state", rules=state_rules(history="traceback")
    )

    assert run.failed
    assert "did not name its revisions" in run.output


def test_no_database_yet_is_a_schema_to_create(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "database_state",
        rules=[
            rule("get statefulset", ""),
            *pod_answers("itgraph-check-revisions", logs=HISTORY),
        ],
    )

    assert not run.failed, run.output
    assert [call for call in run.calls if "psql" in call["args"]] == []


MIGRATE = {
    "__itgraph_schema_head": HEAD,
    "__itgraph_schema_current": OLD,
}


def test_at_head_nothing_is_migrated(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "migrate",
        rules=[rule("version_num FROM alembic_version", HEAD + "\n")],
        extra={**MIGRATE, "__itgraph_schema_behind": False},
    )

    assert not run.failed, run.output
    assert run.called("create") == []


def test_behind_it_migrates_from_the_image_with_its_dump(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "migrate",
        rules=[
            *pod_answers(
                "itgraph-migrate",
                logs=(
                    "backed up to /backups/premigration/"
                    "premigration-20261117T090000Z.dump (1 bytes)\n"
                ),
            ),
            rule("version_num FROM alembic_version", HEAD + "\n"),
        ],
        extra={**MIGRATE, "__itgraph_schema_behind": True},
    )

    assert not run.failed, run.output
    [created] = run.called("create")
    pod = yaml.safe_load(created["stdin"])
    [container] = pod["spec"]["containers"]
    # A list of arguments: a folded block once split a command like this in two.
    assert container["command"] == ["alembic", "upgrade", "head"]
    assert {m["name"] for m in container["volumeMounts"]} == {"tmp", "backups"}
    assert pod["metadata"]["labels"]["itgraph/database"] == "true"


def test_a_failed_migration_stops_the_run(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "migrate",
        rules=[*pod_answers("itgraph-migrate", phase="Failed", logs="boom")],
        extra={**MIGRATE, "__itgraph_schema_behind": True},
    )

    assert run.failed
    assert "no workload was given the new image" in run.output


def test_a_schema_still_behind_stops_the_run(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "migrate",
        rules=[rule("version_num FROM alembic_version", OLD + "\n")],
        extra={**MIGRATE, "__itgraph_schema_behind": False},
    )

    assert run.failed
    assert "no workload is created, changed or restarted" in run.output


ADDRESS = "198.51.100.7"
OTHER = "198.51.100.8"


def exit_rules(
    direct: str, proxied: str, *, ok: bool = True
) -> list[dict[str, Any]]:
    return [
        *pod_answers("itgraph-check-direct", logs=direct),
        *proxied_answers(proxied, phase="Succeeded" if ok else "Failed"),
    ]


def test_two_different_addresses_pass(tmp_path: Path) -> None:
    run = run_role(tmp_path, "exit_check", rules=exit_rules(ADDRESS, OTHER))

    assert not run.failed, run.output
    assert ADDRESS not in run.output
    assert OTHER not in run.output


def test_a_proxy_going_out_directly_fails_saying_so(tmp_path: Path) -> None:
    run = run_role(tmp_path, "exit_check", rules=exit_rules(ADDRESS, ADDRESS))

    assert run.failed
    assert "the host's own" in run.output
    assert ADDRESS not in run.output.replace("host's own", "")


def test_a_proxy_that_does_not_answer_fails(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "exit_check", rules=exit_rules(ADDRESS, "", ok=False)
    )

    assert run.failed
    assert "must both answer" in run.output


def test_the_proxy_password_is_never_an_argument(tmp_path: Path) -> None:
    run = run_role(tmp_path, "exit_check", rules=exit_rules(ADDRESS, OTHER))

    secret = yaml.safe_load((INPUTS / "a.yml").read_text())[
        "itgraph_tg_proxy_password"
    ]
    for call in run.calls:
        assert secret not in " ".join(call["args"])
        assert secret not in call["stdin"]
    # The pod's own shell expands it from its environment.
    proxied = [c for c in run.called("create") if "proxied" in c["stdin"]]
    assert "${PROXY_PASSWORD}" in proxied[0]["stdin"]


def test_where_collection_is_off_the_proxy_must_refuse(tmp_path: Path) -> None:
    good = run_role(
        tmp_path,
        "exit_check",
        inputs="b",
        rules=[*pod_answers("itgraph-check-proxied", phase="Failed")],
    )
    assert not good.failed, good.output
    assert [c for c in good.called("create") if "direct" in c["stdin"]] == []

    bad = run_role(
        tmp_path,
        "exit_check",
        inputs="b",
        rules=[*pod_answers("itgraph-check-proxied", logs=ADDRESS)],
    )
    assert bad.failed
    assert "should close every one" in bad.output


def test_the_session_gate_passes_on_a_file(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "session_gate",
        rules=[*pod_answers("itgraph-check-session")],
    )

    assert not run.failed, run.output
    [created] = run.called("create")
    pod = yaml.safe_load(created["stdin"])
    [container] = pod["spec"]["containers"]
    # Only ever read-only, and only tests the file.
    assert container["volumeMounts"][0]["readOnly"] is True
    assert "cat" not in container["command"]
    assert "cp" not in container["command"]


def test_no_session_stops_the_run_and_says_not_to_make_one(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "session_gate",
        rules=[*pod_answers("itgraph-check-session", phase="Failed")],
    )

    assert run.failed
    assert "itgraph tg login" in run.output
    assert "deploy/runbook.md" in run.output


def test_no_task_writes_to_the_session_volume() -> None:
    from roleharness import ANSIBLE_DIR

    tasks = ANSIBLE_DIR / "itgraph" / "tasks"
    for path in tasks.glob("*.yml"):
        text = path.read_text()
        assert "> /session" not in text, path.name
        assert "itgraph.session" not in text or path.name == "defaults", (
            path.name
        )


def collector_rules(phase: str, logs: str) -> list[dict[str, Any]]:
    return [*pod_answers("itgraph-check-collector", phase=phase, logs=logs)]


ROUTE = "INFO itgraph.tg.client Telegram route: socks5 proxy at itgraph-proxy:1080\n"


def test_the_collector_spec_must_log_its_route_and_fail(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "collector_spec",
        inputs="b",
        rules=collector_rules("Failed", ROUTE + "ConnectionError\n"),
    )

    assert not run.failed, run.output
    [created] = run.called("create")
    pod = yaml.safe_load(created["stdin"])
    [container] = pod["spec"]["containers"]
    assert container["args"] == ["tg", "watch", "--cycles", "1"]
    assert pod["spec"]["restartPolicy"] == "Never"
    assert pod["metadata"]["labels"]["itgraph/telegram"] == "true"
    assert {"name": "session", "mountPath": "/session"} in container[
        "volumeMounts"
    ]
    # Deleted when read.
    assert run.called("delete", "itgraph-check-collector")


@pytest.mark.parametrize(
    ("phase", "logs"),
    [
        ("Succeeded", ROUTE),
        ("Failed", "no route logged, it died before\n"),
        ("Failed", "Telegram route: direct, no proxy configured\n"),
    ],
)
def test_anything_else_from_the_collector_spec_fails(
    tmp_path: Path, phase: str, logs: str
) -> None:
    run = run_role(
        tmp_path,
        "collector_spec",
        inputs="b",
        rules=collector_rules(phase, logs),
    )

    assert run.failed
    assert run.called("delete", "itgraph-check-collector")


WATCH = {"__itgraph_workload": "deployment/itgraph-watch"}


def test_a_rollout_that_finishes_is_left_alone(tmp_path: Path) -> None:
    run = run_role(tmp_path, "rollout", extra=WATCH)

    assert not run.failed, run.output
    assert run.called("undo") == []


def test_a_rollout_that_does_not_finish_is_put_back(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "rollout",
        rules=[
            rule("rollout status", rc=1),
            rule("get deployment/itgraph-watch", "2"),
            rule("logs deployment/itgraph-watch", "a stack trace\n"),
        ],
        extra={**WATCH, "__itgraph_revisions_before": {"itgraph-watch": "1"}},
    )

    assert run.failed
    assert len(run.called("undo")) == 1
    assert "put back to its previous template" in run.output
    assert "a stack trace" in run.output


def test_a_rollout_this_run_only_scaled_up_is_not_undone(
    tmp_path: Path,
) -> None:
    """An undo would go to a template older than the one it was running."""
    run = run_role(
        tmp_path,
        "rollout",
        rules=[
            rule("rollout status", rc=1),
            rule("get deployment/itgraph-watch", "2"),
        ],
        extra={**WATCH, "__itgraph_revisions_before": {"itgraph-watch": "2"}},
    )

    assert run.failed
    assert run.called("undo") == []
    assert "this run gave it no new template" in run.output


def test_a_rollout_in_a_restore_is_not_undone(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "rollout",
        rules=[
            rule("rollout status", rc=1),
            rule("get deployment/itgraph-watch", "2"),
        ],
        extra=WATCH,
    )

    assert run.failed
    assert run.called("undo") == []


LONG_RUNNING = (
    "itgraph-postgres",
    "itgraph-bot",
    "itgraph-metrics",
    "itgraph-proxy",
    "itgraph-proxy-youtube",
    "itgraph-watch",
)
# The settling read: one call for every long-running workload's pods, by label.
PODS_READ = "get pods -l app in"


def pod_json(name: str, restarts: int, ready: bool, of: str) -> dict[str, Any]:
    """A pod as the settling read answers it: its name, the workload its label
    says it is of, its restarts and whether it is ready."""
    return {
        "metadata": {"name": name, "labels": {"app": of}},
        "status": {
            "containerStatuses": [
                {
                    "restartCount": restarts,
                    "ready": ready,
                    "lastState": {
                        "terminated": {"reason": "Error", "exitCode": 1}
                    },
                }
            ]
        },
    }


def pods_json(*pods: tuple[str, int, bool], of: str = "itgraph-watch") -> str:
    return json.dumps(
        {
            "items": [
                pod_json(name, restarts, ready, of)
                for name, restarts, ready in pods
            ]
        }
    )


def settled(
    *,
    restarted: dict[str, int] | None = None,
    without: tuple[str, ...] = (),
) -> str:
    """One pod of every long-running workload, ready and never restarted, but for
    those named: restarted so many times, or not there to be read."""
    return json.dumps(
        {
            "items": [
                pod_json(
                    f"{workload}-0",
                    (restarted or {}).get(workload, 0),
                    True,
                    workload,
                )
                for workload in LONG_RUNNING
                if workload not in without
            ]
        }
    )


SETTLE = {
    "__itgraph_long_running": ["itgraph-watch"],
    "__itgraph_new_templates": ["itgraph-watch"],
}


def test_an_old_restart_does_not_fail_a_run(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "settle",
        rules=[rule(PODS_READ, pods_json(("w", 12, True)))],
        extra=SETTLE,
    )

    assert not run.failed, run.output


def test_a_restart_while_settling_fails_and_puts_it_back(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "settle",
        rules=[
            rule(PODS_READ, pods_json(("w", 0, True)), times=1),
            rule(PODS_READ, pods_json(("w", 1, True))),
        ],
        extra=SETTLE,
    )

    assert run.failed
    assert "w restarted, last exit Error 1" in run.output
    assert len(run.called("undo")) == 1


def test_a_pod_not_ready_fails_and_what_this_run_did_not_change_stays(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "settle",
        rules=[rule(PODS_READ, pods_json(("w", 3, False)))],
        extra={**SETTLE, "__itgraph_new_templates": []},
    )

    assert run.failed
    assert "w is not ready" in run.output
    assert run.called("undo") == []


@pytest.mark.parametrize("workload", LONG_RUNNING)
def test_a_pod_of_any_long_running_workload_is_read_in_the_one_call(
    tmp_path: Path, workload: str
) -> None:
    """Every workload's pods in one call, each known by its own label: a restart of
    the last of them is found no less than one of the first, and named as its
    workload's."""
    run = run_role(
        tmp_path,
        "settle",
        rules=[
            rule(PODS_READ, settled(), times=1),
            rule(PODS_READ, settled(restarted={workload: 1})),
        ],
        extra={**SETTLE, "__itgraph_long_running": list(LONG_RUNNING)},
    )

    assert run.failed
    assert f"{workload}-0 restarted, last exit Error 1" in run.output
    # One call a reading, whatever the workloads.
    assert len(run.called("get", "pods")) == 2


def test_of_what_restarted_only_the_workload_given_a_new_template_is_put_back(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "settle",
        rules=[
            rule(PODS_READ, settled(), times=1),
            rule(
                PODS_READ,
                settled(
                    restarted={"itgraph-bot": 1, "itgraph-proxy-youtube": 2}
                ),
            ),
        ],
        extra={
            **SETTLE,
            "__itgraph_long_running": list(LONG_RUNNING),
            "__itgraph_new_templates": ["itgraph-bot"],
        },
    )

    assert run.failed
    assert "itgraph-bot-0 restarted" in run.output
    assert "itgraph-proxy-youtube-0 restarted" in run.output
    undone = [" ".join(call["args"]) for call in run.called("undo")]
    assert len(undone) == 1
    assert "deployment/itgraph-bot" in undone[0]


def test_a_workload_the_read_names_no_pod_of_fails_the_run(
    tmp_path: Path,
) -> None:
    """A folded read is not trusted to be whole: an answer that came back without
    a workload's pod says nothing of that workload, and passes nothing."""
    run = run_role(
        tmp_path,
        "settle",
        rules=[rule(PODS_READ, settled(without=("itgraph-metrics",)))],
        extra={**SETTLE, "__itgraph_long_running": list(LONG_RUNNING)},
    )

    assert run.failed
    assert "itgraph-metrics has no pod to read" in run.output
    assert run.called("undo") == []


def test_a_proxied_route_passes(tmp_path: Path) -> None:
    run = run_role(
        tmp_path, "route", rules=[rule("logs deployment/itgraph-watch", ROUTE)]
    )

    assert not run.failed, run.output


def test_a_direct_route_fails_saying_so(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "route",
        rules=[
            rule(
                "logs deployment/itgraph-watch",
                "Telegram route: direct, no proxy configured\n",
            ),
            rule(" exec ", ""),
        ],
    )

    assert run.failed
    assert "connected directly" in run.output


def test_no_route_from_a_collector_just_started_fails_saying_so(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "route",
        rules=[rule("logs deployment/itgraph-watch", "nothing yet\n")],
        extra={"__itgraph_route_retries": 1, "__itgraph_changed": ["watch"]},
    )

    assert run.failed
    assert "not getting as far as connecting" in run.output
    assert run.called("exec") == []


def test_a_long_running_collector_is_read_from_its_environment(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "route",
        rules=[
            rule("logs deployment/itgraph-watch", "rotated away\n"),
            rule("printenv", "socks5\nitgraph-proxy\n1080\n"),
        ],
        extra={"__itgraph_route_retries": 1},
    )

    assert not run.failed, run.output


def test_polls_that_advance_pass(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "polls",
        rules=[
            rule("startedAt", "2026-11-06T09:00:00Z"),
            rule("count\\(\\*\\) FROM tg_poll_state", "3\n"),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output


def test_polls_that_never_come_fail(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "polls",
        rules=[
            rule("startedAt", "2026-11-06T09:00:00Z"),
            rule("count\\(\\*\\) FROM tg_poll_state", "0\n"),
        ],
        extra={"__itgraph_now_hour": 12, "__itgraph_tg_polls_retries": 1},
    )

    assert run.failed
    assert "concluded no poll since it started" in run.output


def test_inside_quiet_hours_polls_are_not_asked_about(tmp_path: Path) -> None:
    run = run_role(tmp_path, "polls", extra={"__itgraph_now_hour": 6})

    assert not run.failed, run.output
    assert run.calls == []


def test_polls_are_not_waited_for_into_quiet_hours(tmp_path: Path) -> None:
    """At 01:57 a five-minute wait would end in the collector's sleep."""
    run = run_role(
        tmp_path,
        "polls",
        extra={
            "__itgraph_now_hour": 1,
            "__itgraph_now_minute": 57,
            "__itgraph_tg_polls_delay": 10,
        },
    )

    assert not run.failed, run.output
    assert run.calls == []


def test_polls_with_the_wait_to_spare_are_waited_for(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "polls",
        rules=[
            rule("startedAt", "2026-11-06T09:00:00Z"),
            rule("count\\(\\*\\) FROM tg_poll_state", "3\n"),
        ],
        extra={
            "__itgraph_now_hour": 1,
            "__itgraph_now_minute": 50,
            "__itgraph_tg_polls_delay": 10,
        },
    )

    assert not run.failed, run.output
    assert [c for c in run.joined() if "tg_poll_state" in c]


@pytest.mark.parametrize(
    ("bounds", "hour", "asked"),
    [
        # Past midnight: 22:00 to 06:00 holds at 23:00 and at 03:00.
        ((22, 6), 23, False),
        ((22, 6), 3, False),
        ((22, 6), 12, True),
        # Equal bounds are no quiet hours at all, as the code reads them.
        ((2, 2), 2, True),
    ],
)
def test_quiet_hours_are_read_as_the_code_reads_them(
    tmp_path: Path, bounds: tuple[int, int], hour: int, asked: bool
) -> None:
    run = run_role(
        tmp_path,
        "polls",
        rules=[
            rule("startedAt", "2026-11-06T09:00:00Z"),
            rule("count\\(\\*\\) FROM tg_poll_state", "3\n"),
        ],
        extra={
            "__itgraph_now_hour": hour,
            "itgraph_quiet_from_hour": bounds[0],
            "itgraph_quiet_to_hour": bounds[1],
        },
    )

    assert not run.failed, run.output
    assert bool([c for c in run.joined() if "tg_poll_state" in c]) is asked


def deployments(*items: tuple[str, int, bool]) -> str:
    return json.dumps(
        {
            "items": [
                {
                    "metadata": {
                        "name": name,
                        "annotations": (
                            {"itgraph/stopped-by-run": "true"}
                            if marked
                            else {}
                        ),
                    },
                    "spec": {"replicas": replicas},
                }
                for name, replicas, marked in items
            ]
        }
    )


# The read of what has left the templates and still stands: every name in one
# call, answered as `kubectl get -o name` names what stands.
GONE_READ = r"get deployment/itgraph-console .* -o name"


def standing(*gone: str) -> dict[str, Any]:
    """That these stand, of everything that has left the templates."""
    return rule(GONE_READ, "".join(line + "\n" for line in gone))


def leftovers_deleted(run: Run) -> list[str]:
    """The pods a run deleted as what a killed run left: by the name their read
    answered, `pod/<name>`."""
    return [
        call["args"][-1]
        for call in run.called("delete")
        if call["args"][-1].startswith("pod/")
    ]


def deleted(run: Run) -> list[str]:
    """Each delete a run made: what it named, as the call named it."""
    return [
        call["args"][call["args"].index("delete") + 1]
        for call in run.calls
        if "delete" in call["args"]
    ]


def whole_run_rules(
    *,
    version: str = HEAD,
    deployed: str = '{"items": []}',
    channels: str = "12",
    diffed: dict[str, int] | None = None,
    marks: str = "",
) -> list[dict[str, Any]]:
    """A cluster on which everything answers as it should."""
    return [
        rule("get namespace itgraph", "namespace/itgraph"),
        rule("get lease", ""),
        rule("get deployment itgraph-watch itgraph-bot", deployed),
        rule("get storageclass", "Retain"),
        *state_rules(version=version, channels=channels),
        *pod_answers("itgraph-migrate"),
        *pod_answers("itgraph-check-direct", logs=ADDRESS),
        *proxied_answers(OTHER),
        *pod_answers("itgraph-check-session"),
        rule("get secret itgraph-postgres", marks),
        rule("get cronjobs", json.dumps(SCHEDULES)),
        rule("get jobs", ""),
        rule("get deployment itgraph-watch ", "deployment.apps/itgraph-watch"),
        rule("get deployment itgraph-bot ", "deployment.apps/itgraph-bot"),
        rule("get pods -l app=itgraph-watch -o name", ""),
        rule("get pods -l app=itgraph-bot -o name", ""),
        rule(PODS_READ, settled()),
        rule("logs deployment/itgraph-watch", ROUTE),
        rule("startedAt", "2026-11-06T09:00:00Z"),
        rule("count\\(\\*\\) FROM tg_poll_state", "3\n"),
    ]


def marks_set() -> str:
    import hashlib

    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    return json.dumps(
        {
            "metadata": {
                "annotations": {
                    f"itgraph/password-{key}": hashlib.sha256(
                        inputs[name].encode()
                    ).hexdigest()
                    for key, name in (
                        ("owner", "itgraph_postgres_password"),
                        ("bot", "itgraph_bot_postgres_password"),
                        ("metrics", "itgraph_metrics_postgres_password"),
                        ("reader", "itgraph_reader_postgres_password"),
                    )
                }
            }
        }
    )


def assert_no_secret_anywhere(run: Run, name: str = "a") -> None:
    for secret in secrets_of(name):
        assert secret not in run.output, secret
        for call in run.calls:
            assert secret not in " ".join(call["args"]), secret


def test_a_first_run_on_a_live_namespace_stops_writers_first(
    tmp_path: Path,
) -> None:
    left_by_the_previous_path = (
        "deployment.apps/itgraph-console",
        "cronjob.batch/itgraph-alerts",
        "cronjob.batch/itgraph-score",
        "secret/itgraph-env",
    )
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", rc=1),
            standing(*left_by_the_previous_path),
            *whole_run_rules(version=OLD),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    joined = run.joined()

    def first(word: str) -> int:
        return next(i for i, call in enumerate(joined) if word in call)

    # Stopped, then the database, then the migration, then the workloads.
    assert first("scale deployment itgraph-watch --replicas=0") < first(
        "rollout status statefulset/itgraph-postgres"
    )
    assert first("patch cronjob") < first(
        "rollout status statefulset/itgraph-postgres"
    )
    assert first("rollout status statefulset/itgraph-postgres") < first(
        "get pod itgraph-migrate"
    )
    assert first("get pod itgraph-migrate") < first(
        "rollout status deployment/itgraph-bot"
    )
    assert first("get pod itgraph-check-session") < first(
        "rollout status deployment/itgraph-watch"
    )
    # The label comes last of everything.
    assert first("label namespace") > first(
        "rollout status deployment/itgraph-watch"
    )
    # The schedules go back at the end, and the operator's suspended one is
    # never touched.
    assert PUTTING_BACK in " ".join(joined)
    assert not [
        call for call in joined if "patch cronjob itgraph-tg-baselines" in call
    ]
    assert report_of(run).endswith("put back: 0")

    # By name, and never a claim.
    assert not [
        call for call in joined if " delete " in f" {call} " and "pvc" in call
    ]
    # Exactly what stands, and nothing else: read in one call, deleted each.
    assert [
        name
        for name in deleted(run)
        if "/" in name and not name.startswith("pod/")
    ] == list(left_by_the_previous_path)
    assert_no_secret_anywhere(run)
    assert "migration:" in run.output


def test_a_run_with_nothing_to_change_stops_and_restarts_nothing(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=whole_run_rules(version=HEAD, marks=marks_set()),
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    assert run.called("apply") == []
    assert run.called("scale") == []
    assert run.called("patch") == []
    # None of a password's handling touches psql's write path.
    assert [call for call in run.calls if "ALTER" in call["stdin"]] == []
    # Nothing is as it should not be, and so nothing is written: no mark is put
    # on or taken off, and nothing left over is deleted.
    assert run.called("annotate") == []
    assert leftovers_deleted(run) == []
    assert [name for name in deleted(run) if "/" in name] == []
    # And each read of a list is the one call: what has left the templates, the
    # pods before and after settling, and the Secret's marks for four roles.
    assert len(run.called("get", "deployment/itgraph-console")) == 1
    assert (
        sum(
            "app in (" in " ".join(c["args"])
            for c in run.called("get", "pods")
        )
        == 2
    )
    assert len(run.called("get", "secret", "itgraph-postgres")) == 1
    assert "migration: none needed" in run.output
    assert "restarted: none" in run.output
    # Nothing was left for it, and it says so: the line is said only of some.
    assert "puts back when it ends" not in run.output
    assert report_of(run).endswith("put back: 0")


def test_what_a_killed_run_left_is_cleared_under_the_lock(
    tmp_path: Path,
) -> None:
    """The pods a run that was killed left, found by the label every pod the
    role runs once carries: they would refuse the next run's of the same name."""
    left = rule(
        "get pod -l itgraph/one-shot=true -o name",
        "pod/itgraph-check-session\npod/itgraph-trial-backup\n",
    )
    run = run_role(
        tmp_path,
        "main",
        rules=[left, *whole_run_rules(version=HEAD, marks=marks_set())],
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    joined = run.joined()

    def first(word: str) -> int:
        return next(i for i, call in enumerate(joined) if word in call)

    # Read once the lock is this run's — the lease is taken right after its
    # reading — and cleared before any pod of this run's own is started.
    assert (
        first("get lease")
        < first("get pod -l itgraph/one-shot=true")
        < first("delete pod/itgraph-trial-backup")
        < first("get pod itgraph-check-revisions -o jsonpath")
    )
    assert leftovers_deleted(run) == [
        "pod/itgraph-check-session",
        "pod/itgraph-trial-backup",
    ]
    # And what this run ran once, it read and deleted as before.
    assert run.called(
        "delete", "pod", "itgraph-check-session", "--ignore-not-found"
    )


# What a run that was interrupted left: the refresh and the subtitles suspended
# and marked, the weekly one already put back by it, and the baselines
# suspended by an operator.
LEFT_BY_A_RUN = cronjobs(
    ("itgraph-detect", False, False),
    ("itgraph-backup", False, False),
    ("itgraph-tg-baselines", True, False),
    ("itgraph-tg-weekly", False, False),
    ("itgraph-yt-refresh", True, True),
    ("itgraph-yt-subtitles", True, True),
)
SAID = (
    "2 schedules a run that did not finish left suspended, which this run "
    "puts back when it ends: itgraph-yt-refresh, itgraph-yt-subtitles"
)


def patched_schedules(run: Run) -> list[tuple[str, str]]:
    """Each patch of a schedule, in order: which, and with what."""
    return [
        (args[args.index("cronjob") + 1], args[args.index("-p") + 1])
        for call in run.called("patch", "cronjob")
        for args in [call["args"]]
    ]


def report_of(run: Run) -> str:
    """The run's report: the one line that ends by counting what it put back."""
    [report] = [
        line for line in run.output.splitlines() if "put back:" in line
    ]
    return report.rstrip('"')


def test_schedules_a_run_left_suspended_are_put_back_by_a_run_that_stops_nothing(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("get cronjobs", json.dumps(LEFT_BY_A_RUN)),
            *whole_run_rules(version=HEAD, marks=marks_set()),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    # Their mark made them this run's, though it suspended none of its own. The
    # one the interrupted run had already put back is not found, and the
    # operator's is left as it was.
    assert sorted(patched_schedules(run)) == [
        ("itgraph-yt-refresh", PUTTING_BACK),
        ("itgraph-yt-subtitles", PUTTING_BACK),
    ]
    assert run.output.count(SAID) == 1
    assert report_of(run).endswith("put back: 2")


def test_schedules_a_run_left_suspended_are_put_back_by_a_run_that_stops_writers(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", rc=1),
            rule("get cronjobs", json.dumps(LEFT_BY_A_RUN)),
            *whole_run_rules(version=OLD),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    # Its own three suspended and marked, the two left ones never suspended
    # again, the operator's never touched; and all five put back at the end.
    # A loop over a difference goes in no order of its own.
    patches = patched_schedules(run)
    assert sorted(patches) == sorted(
        [
            ("itgraph-detect", SUSPENDING),
            ("itgraph-backup", SUSPENDING),
            ("itgraph-tg-weekly", SUSPENDING),
            ("itgraph-detect", PUTTING_BACK),
            ("itgraph-backup", PUTTING_BACK),
            ("itgraph-tg-weekly", PUTTING_BACK),
            ("itgraph-yt-refresh", PUTTING_BACK),
            ("itgraph-yt-subtitles", PUTTING_BACK),
        ]
    )
    assert [put == PUTTING_BACK for _, put in patches] == sorted(
        put == PUTTING_BACK for _, put in patches
    )
    # Said once, at the reading after the lock, and not again at the other.
    assert run.output.count(SAID) == 1
    assert report_of(run).endswith("put back: 2")


def test_schedules_a_run_left_suspended_are_put_back_when_the_run_fails(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("get cronjobs", json.dumps(LEFT_BY_A_RUN)),
            rule("rollout status statefulset/itgraph-postgres", rc=1),
            *whole_run_rules(version=OLD),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    # What it suspended and what it found left are put back all the same.
    assert sorted(
        name for name, put in patched_schedules(run) if put == PUTTING_BACK
    ) == [
        "itgraph-backup",
        "itgraph-detect",
        "itgraph-tg-weekly",
        "itgraph-yt-refresh",
        "itgraph-yt-subtitles",
    ]
    assert run.output.count(SAID) == 1


def test_a_new_password_for_another_role_stops_nothing(tmp_path: Path) -> None:
    marks = json.loads(marks_set())
    for key in ("bot", "metrics", "reader"):
        marks["metadata"]["annotations"][f"itgraph/password-{key}"] = "other"
    run = run_role(
        tmp_path,
        "main",
        rules=whole_run_rules(version=HEAD, marks=json.dumps(marks)),
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    assert run.called("scale") == []
    assert run.called("patch") == []
    altered = [c["stdin"] for c in run.calls if "ALTER" in c["stdin"]]
    assert len(altered) == 3
    assert not [role for role in altered if "ROLE itgraph " in role]
    assert_no_secret_anywhere(run)


def test_taking_the_readers_password_away_stops_nothing(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            *whole_run_rules(version=HEAD, marks=marks_set()),
            rule("rolcanlogin", "t"),
        ],
        extra={
            "__itgraph_now_hour": 12,
            "itgraph_reader_postgres_password": "",
        },
    )

    assert not run.failed, run.output
    assert run.called("scale") == []
    assert run.called("patch") == []
    altered = [c["stdin"] for c in run.calls if "ALTER" in c["stdin"]]
    assert altered == [
        (
            "ALTER ROLE itgraph_reader NOLOGIN PASSWORD NULL;"
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE usename = 'itgraph_reader' AND pid <> pg_backend_pid();\n"
        )
    ]
    assert "restarted: none" in run.output
    assert_no_secret_anywhere(run)


def test_a_new_password_for_the_owner_stops_writers(tmp_path: Path) -> None:
    marks = json.loads(marks_set())
    marks["metadata"]["annotations"]["itgraph/password-owner"] = "other"
    run = run_role(
        tmp_path,
        "main",
        rules=whole_run_rules(version=HEAD, marks=json.dumps(marks)),
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    assert run.called("scale", "--replicas=0")
    assert_no_secret_anywhere(run)


def test_only_a_workload_with_a_new_template_is_put_back(
    tmp_path: Path,
) -> None:
    def at(revision: str) -> str:
        items = json.loads(
            deployments(("itgraph-watch", 1, False), ("itgraph-bot", 1, False))
        )["items"]
        for item in items:
            item["metadata"]["annotations"] = {
                "deployment.kubernetes.io/revision": (
                    revision
                    if item["metadata"]["name"] == "itgraph-bot"
                    else "7"
                )
            }
        return json.dumps({"items": items})

    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("get deployment itgraph-watch itgraph-bot", at("1"), times=1),
            rule("get deployment itgraph-watch itgraph-bot", at("2")),
            # Both restart while settling, and only the bot has a new template.
            rule(PODS_READ, settled(), times=1),
            rule(
                PODS_READ,
                settled(restarted={"itgraph-watch": 1, "itgraph-bot": 1}),
            ),
            *whole_run_rules(version=HEAD, marks=marks_set()),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    assert "itgraph-bot-0 restarted" in run.output
    undone = [" ".join(c["args"]) for c in run.called("undo")]
    assert len(undone) == 1
    assert "deployment/itgraph-bot" in undone[0]


def test_a_database_that_restarts_while_settling_fails_and_stays(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule(PODS_READ, settled(), times=1),
            rule(PODS_READ, settled(restarted={"itgraph-postgres": 1})),
            *whole_run_rules(version=HEAD, marks=marks_set()),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    assert "itgraph-postgres-0 restarted" in run.output
    assert run.called("undo") == []


def test_a_collector_stopped_by_hand_is_refused_before_anything(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=whole_run_rules(
            deployed=deployments(
                ("itgraph-watch", 0, False), ("itgraph-bot", 1, False)
            )
        ),
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    assert "scaled to zero by hand" in run.output
    assert "scripts/on-host.sh --loop start" in run.output
    assert run.called("scale") == []
    assert run.called("apply") == []
    # The lock is released on the way out.
    assert run.called("delete", "lease")


def test_a_collector_a_dead_run_stopped_is_taken_up_again(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=whole_run_rules(
            deployed=deployments(
                ("itgraph-watch", 0, True), ("itgraph-bot", 0, True)
            ),
            marks=marks_set(),
        ),
        extra={"__itgraph_now_hour": 12},
    )

    assert not run.failed, run.output
    assert "scaled to zero by hand" not in run.output
    # Started again, and the marks that told of the stop taken off both: read
    # among the workloads as they now are, and from nowhere else.
    cleared = [
        call["args"][call["args"].index("deployment") + 1]
        for call in run.called("annotate", "itgraph/stopped-by-run-")
    ]
    assert sorted(cleared) == ["itgraph-bot", "itgraph-watch"]


def test_a_class_that_deletes_its_volume_is_refused_before_any_claim(
    tmp_path: Path,
) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("get storageclass", "Delete"),
            *whole_run_rules(),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    assert "reclaims with Delete" in run.output
    assert run.called("apply") == []


def test_a_warning_from_the_label_fails_the_run(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule(
                "label namespace",
                stderr="Warning: existing pods in namespace violate",
            ),
            *whole_run_rules(marks=marks_set()),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    assert run.called("delete", "lease")


def test_a_failure_midway_puts_the_schedules_back(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "main",
        rules=[
            rule("^diff ", rc=1),
            rule("rollout status statefulset/itgraph-postgres", rc=1),
            *whole_run_rules(version=OLD),
        ],
        extra={"__itgraph_now_hour": 12},
    )

    assert run.failed
    assert PUTTING_BACK in " ".join(run.joined())
    assert "next run of this role starts them" in run.output
    assert run.called("delete", "lease")
    # The database is for a person to read, and the message says where.
    assert "this run does not put it back" in run.output
    assert "deploy/runbook.md" in run.output
    assert run.called("undo") == []


def test_a_run_where_collection_is_off(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "main",
        inputs="b",
        rules=[
            rule("^diff ", rc=1),
            rule("get namespace itgraph-b", "namespace/itgraph-b"),
            *pod_answers("itgraph-check-proxied", phase="Failed"),
            *pod_answers(
                "itgraph-check-collector", phase="Failed", logs=ROUTE
            ),
            *whole_run_rules(version=OLD),
        ],
    )

    assert not run.failed, run.output
    joined = " | ".join(run.joined())
    # The collector is applied, at zero replicas, and never waited for.
    assert "rollout status deployment/itgraph-watch" not in joined
    assert "itgraph-check-session" not in joined
    assert "itgraph-check-direct" not in joined
    assert "get pod itgraph-check-collector" in joined
    assert "polls: not collecting here" in run.output
    assert_no_secret_anywhere(run, "b")


def test_a_deploy_deletes_the_schedules_their_new_names_replaced(
    tmp_path: Path,
) -> None:
    """Each old CronJob would go on launching the previous release's image and
    arguments beside `itgraph-tg-*`: what stands of them is read in one call
    and deleted by name, in the run that applies."""
    retired = ("itgraph-baselines", "itgraph-weekly", "itgraph-offer")
    run = run_role(
        tmp_path,
        "main",
        inputs="b",
        rules=[
            rule("^diff ", rc=1),
            rule("get namespace itgraph-b", "namespace/itgraph-b"),
            standing(*[f"cronjob.batch/{name}" for name in retired]),
            *pod_answers("itgraph-check-proxied", phase="Failed"),
            *pod_answers(
                "itgraph-check-collector", phase="Failed", logs=ROUTE
            ),
            *whole_run_rules(version=OLD),
        ],
    )

    assert not run.failed, run.output
    assert [name for name in deleted(run) if name.startswith("cronjob.")] == [
        f"cronjob.batch/{name}" for name in retired
    ]


DUMP = "/tmp/fake-dump.dump"
RESTORE = {
    "itgraph_restore_from": DUMP,
    "itgraph_restore_allowed": True,
    "__itgraph_now_hour": 12,
    "__itgraph_trial_delay": 0,
}

# What the two previews print on a copy: each list, then its second wind.
YT_PREVIEW = (
    "week of 2026-11-09: en: 0 listed; preview, nothing written\n"
    "en:\n"
    "  nothing at or above the floor\n"
    "  second wind (in the shadow):\n"
    "    nothing sped up\n"
)
TG_PREVIEW = (
    "week of 2026-11-09: 0 listed; preview, nothing written\n"
    "  nothing at or above the threshold\n"
    "  second wind (in the shadow):\n"
    "    nothing sped up\n"
)


def restore_rules() -> list[dict[str, Any]]:
    return [
        rule("get lease", ""),
        rule("get cronjobs", json.dumps(SCHEDULES)),
        rule("get jobs", ""),
        rule("get deployment itgraph-watch", ""),
        rule("get deployment itgraph-bot", "deployment.apps/itgraph-bot"),
        rule("get pods -l app=itgraph-bot", ""),
        *state_rules(version=OLD),
        *pod_answers("itgraph-migrate"),
        *pod_answers("itgraph-trial-baselines"),
        *pod_answers("itgraph-trial-yt-baselines"),
        *pod_answers("itgraph-trial-yt-weekly", logs=YT_PREVIEW),
        *pod_answers("itgraph-trial-weekly", logs=TG_PREVIEW),
        *pod_answers(
            "itgraph-trial-backup",
            logs="/backups/weekly/full-20261106T090000Z.dump",
        ),
        rule("count\\(\\*\\) FROM tg_baseline_runs", "1\n", times=1),
        rule("count\\(\\*\\) FROM tg_baseline_runs", "2\n"),
        rule("count\\(\\*\\) FROM yt_baseline_runs", "0\n", times=1),
        rule("count\\(\\*\\) FROM yt_baseline_runs", "1\n"),
        rule("count\\(\\*\\) FROM yt_weekly_lists", "3\n"),
        rule("count\\(\\*\\) FROM tg_weekly_lists", "2\n"),
        rule("yt_alerts WHERE band = 2147483647", "2|0|en,ru\n"),
        rule("band = 2147483647", "1\n"),
        rule("pg_restore", "public.channels 12\n"),
    ]


def test_a_restore_is_refused_where_collection_is_on(tmp_path: Path) -> None:
    run = run_role(tmp_path, "restore", inputs="a", extra=RESTORE)

    assert run.failed
    assert "data that cannot be rebuilt" in run.output
    assert run.calls == []


def test_a_restore_is_refused_without_the_input(tmp_path: Path) -> None:
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        extra={"itgraph_restore_from": DUMP},
    )

    assert run.failed
    assert "itgraph_restore_allowed is not true" in run.output
    assert run.calls == []


def test_a_file_that_is_no_dump_touches_nothing(tmp_path: Path) -> None:
    dump = tmp_path / "text.dump"
    dump.write_text("not a dump\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[rule("pg_restore --list", rc=1, stderr="not an archive")],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert "is not a dump pg_restore can read" in run.output
    assert run.changing() == []


def test_a_restore_in_order(tmp_path: Path) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=restore_rules(),
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert not run.failed, run.output
    joined = run.joined()

    def first(word: str) -> int:
        return next(i for i, call in enumerate(joined) if word in call)

    assert first("patch cronjob") < first("dropdb --force")
    assert first("scale deployment itgraph-bot --replicas=0") < first(
        "dropdb --force"
    )
    assert first("dropdb --force") < first("get pod itgraph-migrate")
    assert first("get pod itgraph-migrate") < first("VACUUM (FULL)")
    assert first("VACUUM (FULL)") < first(
        "scale deployment itgraph-bot --replicas=1"
    )
    assert first("scale deployment itgraph-bot --replicas=1") < first(
        "get pod itgraph-trial-baselines"
    )
    # YouTube's refresh is tried on the copy too, after Telegram's.
    assert first("get pod itgraph-trial-baselines") < first(
        "get pod itgraph-trial-yt-baselines"
    )
    # And the weekly list, by preview, after it.
    assert first("get pod itgraph-trial-yt-baselines") < first(
        "get pod itgraph-trial-yt-weekly"
    )
    # Telegram's weekly list, by preview, after YouTube's.
    assert first("get pod itgraph-trial-yt-weekly") < first(
        "get pod itgraph-trial-weekly"
    )
    assert first("get pod itgraph-trial-weekly") < first(
        "get pod itgraph-trial-backup"
    )
    assert "A baseline run of each platform" in run.output
    assert "the weekly list computed by preview" in run.output
    assert "Telegram's weekly list computed by preview" in run.output
    # The alert is raised on a restored post, and read back as delivered.
    assert first("get pod itgraph-trial-backup") < first(
        "INSERT INTO tg_alerts"
    )
    [raised] = [call for call in joined if "INSERT INTO tg_alerts" in call]
    assert "FROM tg_raw_messages" in raised
    # Neutralise before read-back, each as one script on stdin.
    scripts = [call["stdin"] for call in run.calls if call["stdin"]]
    assert any("DELETE FROM tg_channels" in script for script in scripts)
    assert any("still holds" in script for script in scripts)
    # The migration takes no dump of what is not yet neutralised.
    [migrate] = [
        c for c in run.called("create") if "itgraph-migrate" in c["stdin"]
    ]
    assert "ITGRAPH_SKIP_BACKUP" in migrate["stdin"]
    # Never the session's volume, and the replacing script stays one script.
    assert "session" not in " ".join(joined)
    [replace] = [call for call in joined if "dropdb --force itgraph" in call]
    assert "pg_restore --exit-on-error --no-owner -d itgraph" in replace
    assert PUTTING_BACK in " ".join(joined)
    assert run.called("delete", "lease")
    assert "Delivered through the bot: an alert" in run.output
    # A synthetic video per language after Telegram's, delivered to both
    # topics, and removed whatever came of it.
    assert first("INSERT INTO tg_alerts") < first("INSERT INTO yt_raw_videos")
    [youtube] = [call for call in joined if "INSERT INTO yt_alerts" in call]
    assert "lang IN ('en', 'ru')" in youtube
    assert first("INSERT INTO yt_raw_videos") < first(
        "DELETE FROM yt_raw_videos WHERE video_id LIKE 'itgTrial%'"
    )
    assert "YouTube: to the topics en,ru" in run.output
    assert_no_secret_anywhere(run, "b")


def test_a_restore_puts_back_what_a_run_left_suspended(tmp_path: Path) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    left = cronjobs(
        ("itgraph-detect", False, False),
        ("itgraph-tg-baselines", True, False),
        ("itgraph-yt-refresh", True, True),
    )
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[rule("get cronjobs", json.dumps(left)), *restore_rules()],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert not run.failed, run.output
    # Its own, suspended and put back; the left one put back; the operator's
    # as it was found.
    assert sorted(patched_schedules(run)) == sorted(
        [
            ("itgraph-detect", SUSPENDING),
            ("itgraph-detect", PUTTING_BACK),
            ("itgraph-yt-refresh", PUTTING_BACK),
        ]
    )
    assert run.output.count("1 schedule a run that did not finish") == 1
    assert "put back: 1." in run.output


def test_a_youtube_alert_not_delivered_fails_the_restore(
    tmp_path: Path,
) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            rule("yt_alerts WHERE band = 2147483647", "2|1|en\n", times=None),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert "delivered en of 2 YouTube alerts" in run.output
    # The synthetic videos are removed even so.
    assert [
        c
        for c in run.joined()
        if "DELETE FROM yt_raw_videos WHERE video_id LIKE 'itgTrial%'" in c
    ]


def test_a_read_back_that_fails_empties_the_database(tmp_path: Path) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            rule(
                "psql -X -U itgraph -d itgraph -v ON_ERROR_STOP=1 -q -f -",
                rc=3,
                stderr="a restored copy still holds recent repliers: 1",
                times=None,
            ),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert "The database was emptied" in run.output
    emptied = [
        call for call in run.joined() if "dropdb --force --if-exists" in call
    ]
    assert len(emptied) == 1
    # And the bot is not started on it.
    assert "scale deployment itgraph-bot --replicas=1" not in " ".join(
        run.joined()
    )
    assert PUTTING_BACK in " ".join(run.joined())
    assert run.called("delete", "lease")
    assert "The bot is left stopped" in run.output


def test_a_youtube_refresh_that_writes_nothing_fails_the_restore(
    tmp_path: Path,
) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            rule("count\\(\\*\\) FROM yt_baseline_runs", "0\n"),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert "YouTube baseline refresh wrote no run" in run.output


def test_a_weekly_list_written_by_the_trial_fails_the_restore(
    tmp_path: Path,
) -> None:
    """The trial is a preview: a list written would pre-empt the copy's own
    scheduled pass for that week."""
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            rule("count\\(\\*\\) FROM yt_weekly_lists", "0\n", times=1),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert (
        "The weekly list failed on the restored data, printed no second "
        "wind, or wrote" in run.output
    )


def test_a_telegram_list_written_by_the_trial_fails_the_restore(
    tmp_path: Path,
) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            rule("count\\(\\*\\) FROM tg_weekly_lists", "0\n", times=1),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert (
        "Telegram's weekly list failed on the restored data, printed no "
        "second wind, or wrote" in run.output
    )


@pytest.mark.parametrize(
    ("pod", "says"),
    [
        ("itgraph-trial-yt-weekly", "The weekly list failed"),
        ("itgraph-trial-weekly", "Telegram's weekly list failed"),
    ],
)
def test_a_preview_without_its_second_wind_fails_the_restore(
    tmp_path: Path, pod: str, says: str
) -> None:
    """A preview that ran but printed no section is an image without it."""
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            *pod_answers(pod, logs="week of 2026-11-09: 0 listed\n"),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert f"{says} on the restored data, printed no second wind" in (
        run.output
    )


def test_a_trial_that_writes_nothing_fails_the_restore(tmp_path: Path) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=[
            rule("count\\(\\*\\) FROM tg_baseline_runs", "1\n"),
            *restore_rules(),
        ],
        extra={**RESTORE, "itgraph_restore_from": str(dump)},
    )

    assert run.failed
    assert "wrote no run" in run.output
    # Past neutralising, so the copy is kept, with the bot running on it.
    assert [c for c in run.joined() if "dropdb --force --if-exists" in c] == []
    assert "The bot runs on the neutralised copy" in run.output
    assert "The bot is left stopped" not in run.output


def test_inside_quiet_hours_the_alert_is_reported_as_not_proven(
    tmp_path: Path,
) -> None:
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=restore_rules(),
        extra={
            **RESTORE,
            "itgraph_restore_from": str(dump),
            "__itgraph_now_hour": 3,
        },
    )

    assert not run.failed, run.output
    assert "could not be proven" in run.output
    assert [c for c in run.joined() if "INSERT INTO tg_alerts" in c] == []
    assert "YouTube: could not be proven" in run.output
    assert [c for c in run.joined() if "INSERT INTO yt_raw_videos" in c] == []


def test_trials_are_not_started_when_quiet_hours_would_overtake_them(
    tmp_path: Path,
) -> None:
    """At 01:58 the bot would fall quiet before its five-minute wait ended."""
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=restore_rules(),
        extra={
            **RESTORE,
            "itgraph_restore_from": str(dump),
            "__itgraph_now_hour": 1,
            "__itgraph_now_minute": 58,
            "__itgraph_trial_delay": 10,
        },
    )

    assert not run.failed, run.output
    assert "the bot falls quiet at 2:00" in run.output
    assert [c for c in run.joined() if "INSERT INTO tg_alerts" in c] == []
    assert "YouTube: could not be proven" in run.output
    assert [c for c in run.joined() if "INSERT INTO yt_raw_videos" in c] == []


def test_trials_with_both_waits_to_spare_are_run(tmp_path: Path) -> None:
    """Ten minutes of waiting, Telegram's and YouTube's, fit before 02:00."""
    dump = tmp_path / "real.dump"
    dump.write_bytes(b"fake dump bytes\n")
    run = run_role(
        tmp_path,
        "restore",
        inputs="b",
        rules=restore_rules(),
        extra={
            **RESTORE,
            "itgraph_restore_from": str(dump),
            "__itgraph_now_hour": 1,
            "__itgraph_now_minute": 45,
            "__itgraph_trial_delay": 10,
        },
    )

    assert not run.failed, run.output
    assert [c for c in run.joined() if "INSERT INTO tg_alerts" in c]
    assert [c for c in run.joined() if "INSERT INTO yt_raw_videos" in c]


# --- the bot's public route, taken away ----------------------------------------

# What a route renders, as `kubectl get -o name` names what stands of it. The
# first three are of kinds every cluster has. The rest are of kinds not every
# cluster does — the end-to-end cluster has neither — and a call naming a kind
# the server lacks fails whole, a read with `--ignore-not-found` as much as a
# delete: they go only where the cluster says it has the kind.
BUILT_IN_OF_THE_ROUTE = (
    "ingress.networking.k8s.io/itgraph-bot",
    "networkpolicy.networking.k8s.io/itgraph-bot-ingress",
    "networkpolicy.networking.k8s.io/itgraph-acme-solver",
)
OF_OTHER_KINDS = (
    "middleware.traefik.io/strip-prefix",
    "certificate.cert-manager.io/itgraph-bot-tls",
    "secret/itgraph-bot-tls",
)
# Those kinds as `kubectl api-resources -o name` names them.
TRAEFIK = "middlewares.traefik.io"
CERT_MANAGER = "certificates.cert-manager.io"


@contextmanager
def _fake_telegram_webhook() -> Iterator[str]:
    """Minimal HTTP stub so routed deploy tests never call api.telegram.org."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            body = json.dumps(
                {
                    "ok": True,
                    "result": {"url": ""}
                    if self.path.endswith("/getWebhookInfo")
                    else True,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    ("route", "has", "stands"),
    [
        # No route, on a cluster with neither kind: what a test environment and
        # the end-to-end cluster are given, and all of the route that stands is
        # of kinds every cluster has.
        ({}, (), BUILT_IN_OF_THE_ROUTE),
        # No route, on a cluster with both kinds: nothing of it is left behind.
        ({}, (TRAEFIK, CERT_MANAGER), BUILT_IN_OF_THE_ROUTE + OF_OTHER_KINDS),
        # No route, with Traefik's kind alone: what stands of it is taken, and
        # the certificate's kind is in no call.
        ({}, (TRAEFIK,), BUILT_IN_OF_THE_ROUTE + OF_OTHER_KINDS[:1]),
        # A route: none of it is to go, and the cluster is not asked what it has.
        (
            PUBLIC_ROUTE | {"itgraph_cluster_issuer": "letsencrypt"},
            (TRAEFIK, CERT_MANAGER),
            (),
        ),
    ],
    ids=["none", "both-kinds", "traefik-alone", "routed"],
)
def test_what_a_route_rendered_is_deleted_once_it_is_no_longer_given(
    tmp_path: Path,
    route: dict[str, Any],
    has: tuple[str, ...],
    stands: tuple[str, ...],
) -> None:
    """What stands of the route is read in one call and deleted, each by name:
    only what stands, and a kind the cluster has not is in no call."""
    with _fake_telegram_webhook() if route else nullcontext() as api_base:
        extra: dict[str, Any] = {**route, "__itgraph_now_hour": 12}
        if api_base is not None:
            extra["itgraph_tg_api"] = api_base
        run = run_role(
            tmp_path,
            "main",
            rules=[
                standing(*stands),
                *whole_run_rules(version=HEAD, marks=marks_set()),
                *(
                    [rule("api-resources", "\n".join(has) + "\n")]
                    if has
                    else []
                ),
            ],
            extra=extra,
        )

    assert not run.failed, run.output
    of_the_route = BUILT_IN_OF_THE_ROUTE + OF_OTHER_KINDS
    assert [name for name in deleted(run) if name in of_the_route] == list(
        stands
    )
    [read] = run.called("get", "deployment/itgraph-console")
    asked = " ".join(read["args"])
    for kind in (TRAEFIK, CERT_MANAGER):
        assert (f"{kind}/" in asked) == (kind in has and not route)
    # Only a run that takes a route away has a use for the cluster's kinds.
    assert bool(run.called("api-resources")) == (not route)
    assert WEBHOOK_SECRET not in run.output
    assert not [
        call for call in run.calls if WEBHOOK_SECRET in " ".join(call["args"])
    ]
