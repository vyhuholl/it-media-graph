"""The role's objects, rendered for each synthetic input set and parsed.

No network and no cluster: `render.yml` renders them as a run would, and the
assertions are about the objects that come out.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from roleharness import ANSIBLE_DIR, INPUTS, REPO_ROOT, render_set

from itgraph import config as config_module
from itgraph.bot.webhook import BOT_HTTP_PORT
from itgraph.metrics.serve import METRICS_PORT

ROLE = ANSIBLE_DIR / "itgraph"
SETS = ("a", "b")

type Objects = list[dict[str, Any]]


@pytest.fixture(scope="session")
def rendered(
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, dict[str, Objects]]:
    root = tmp_path_factory.mktemp("rendered")
    return {name: render_set(name, root / name) for name in SETS}


def everything(streams: dict[str, Objects]) -> Objects:
    return [obj for objects in streams.values() for obj in objects]


def of(objects: Objects, kind: str) -> Objects:
    return [obj for obj in objects if obj["kind"] == kind]


def named(objects: Objects, kind: str, name: str) -> dict[str, Any]:
    matches = [o for o in of(objects, kind) if o["metadata"]["name"] == name]
    assert len(matches) == 1, f"expected exactly one {kind} named {name}"
    return matches[0]


def console_jobs(objects: Objects) -> dict[str, dict[str, Any]]:
    data = named(objects, "ConfigMap", "itgraph-console")["data"]
    return {
        key.removesuffix(".json"): json.loads(value)
        for key, value in data.items()
    }


def pods(
    objects: Objects,
) -> Iterator[tuple[str, dict[str, Any], dict[str, Any]]]:
    """Every pod template: (name, its labels, its spec)."""
    for obj in objects:
        if obj["kind"] in ("Deployment", "StatefulSet"):
            template = obj["spec"]["template"]
        elif obj["kind"] == "CronJob":
            template = obj["spec"]["jobTemplate"]["spec"]["template"]
        else:
            continue
        yield (
            obj["metadata"]["name"],
            template["metadata"]["labels"],
            template["spec"],
        )
    for variant, job in console_jobs(objects).items():
        template = job["spec"]["template"]
        yield (
            f"console-{variant}",
            template["metadata"]["labels"],
            template["spec"],
        )


def containers(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return spec.get("initContainers", []) + spec["containers"]


def keys_read(objects: Objects, container: dict[str, Any]) -> set[str]:
    """What the kubelet would put in the container's environment."""
    keys = {entry["name"] for entry in container.get("env", [])}
    secrets = {
        o["metadata"]["name"]: o.get("stringData", {})
        for o in of(objects, "Secret")
    }
    for source in container.get("envFrom", []):
        if "secretRef" in source:
            keys |= set(secrets[source["secretRef"]["name"]])
        else:
            keys |= set(
                named(objects, "ConfigMap", source["configMapRef"]["name"])[
                    "data"
                ]
            )
    return keys


def test_each_stream_parses_and_holds_what_it_should(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    for streams in rendered.values():
        assert set(streams) == {
            "namespace",
            "foundation",
            "secrets",
            "proxy",
            "postgres",
            "bot",
            "metrics",
            "mcp",
            "watch",
            "cronjobs",
        }


def test_one_image_everywhere(rendered: dict[str, dict[str, Objects]]) -> None:
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    images = [
        container["image"]
        for _, _, spec in pods(everything(rendered["a"]))
        for container in containers(spec)
        if "it-media-graph" in container["image"]
    ]
    assert set(images) == {inputs["itgraph_image"]}
    assert len(images) >= 11


def test_args_reach_the_entry_point(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    # A container that gives only `args` runs them through the image's
    # ENTRYPOINT; without one, `args: ["tg", "watch"]` asks the kubelet for a
    # binary called `tg`.
    final_stage = (
        (REPO_ROOT / "Dockerfile").read_text().rsplit("\nFROM ", 1)[1]
    )
    entrypoints = [
        line.strip()
        for line in final_stage.splitlines()
        if line.startswith("ENTRYPOINT")
    ]
    assert entrypoints == ['ENTRYPOINT ["itgraph"]']

    for name, _, spec in pods(everything(rendered["a"])):
        for container in containers(spec):
            if "it-media-graph" not in container["image"]:
                continue
            if "command" in container:
                assert name == "itgraph-detect" or name.startswith("console")
                continue
            assert container["args"], name
            assert container["args"][0] != "itgraph", name


@pytest.mark.parametrize("name", SETS)
def test_every_container_is_restricted_and_read_only(
    rendered: dict[str, dict[str, Objects]], name: str
) -> None:
    for pod, _, spec in pods(everything(rendered[name])):
        assert spec["automountServiceAccountToken"] is False, pod
        security = spec["securityContext"]
        assert security["runAsNonRoot"] is True, pod
        assert security["runAsUser"] != 0, pod
        assert security["seccompProfile"] == {"type": "RuntimeDefault"}, pod
        for container in containers(spec):
            own = container["securityContext"]
            assert own["readOnlyRootFilesystem"] is True, (pod, container)
            assert own["allowPrivilegeEscalation"] is False, pod
            assert own["capabilities"]["drop"] == ["ALL"], pod
        for volume in spec.get("volumes", []):
            assert not {"hostPath", "local"} & set(volume), pod


def test_postgres_runs_as_the_owner_of_its_volume_and_writes_below_mounts(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    postgres = named(
        everything(rendered["a"]), "StatefulSet", "itgraph-postgres"
    )
    spec = postgres["spec"]["template"]["spec"]
    assert spec["securityContext"]["runAsUser"] == 999
    assert spec["terminationGracePeriodSeconds"] == 120
    [container] = spec["containers"]
    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
    assert mounts == {
        "data": "/var/lib/postgresql/data",
        "run": "/var/run/postgresql",
        "tmp": "/tmp",
        "shm": "/dev/shm",
    }
    env = {entry["name"]: entry.get("value") for entry in container["env"]}
    assert env["PGDATA"].startswith(mounts["data"] + "/")
    # Over TCP: the temporary server of a first initialization has the socket
    # alone, and a probe of the socket would call that ready.
    probe = container["readinessProbe"]["exec"]["command"]
    assert probe[:3] == ["pg_isready", "-h", "127.0.0.1"]
    # A second `POSTGRES_INITDB_ARGS` would give a fresh volume a different
    # `pg_hba.conf` from the one on the live volume, and two paths to test.
    assert "POSTGRES_INITDB_ARGS" not in env
    volumes = {v["name"]: v for v in spec["volumes"]}
    assert volumes["shm"]["emptyDir"]["medium"] == "Memory"
    assert (
        volumes["data"]["persistentVolumeClaim"]["claimName"]
        == "itgraph-database"
    )
    # The claim is a plain volume, not a template the role could remake.
    assert "volumeClaimTemplates" not in postgres["spec"]


def test_the_names_the_previous_path_made_stay(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    for name in ("itgraph-watch", "itgraph-bot", "itgraph-proxy"):
        deployment = named(objects, "Deployment", name)
        assert deployment["spec"]["selector"]["matchLabels"] == {"app": name}
    postgres = named(objects, "StatefulSet", "itgraph-postgres")
    assert postgres["spec"]["selector"]["matchLabels"] == {
        "app": "itgraph-postgres"
    }
    assert postgres["spec"]["serviceName"] == "itgraph-postgres"
    assert named(objects, "Service", "itgraph-postgres")["spec"]["type"] == (
        "ClusterIP"
    )
    assert named(objects, "Service", "itgraph-proxy")


def test_the_fixed_address(rendered: dict[str, dict[str, Objects]]) -> None:
    for name, address in (("a", "192.0.2.53"), ("b", "192.0.2.54")):
        access = named(
            everything(rendered[name]), "Service", "itgraph-postgres-access"
        )
        assert access["spec"]["clusterIP"] == address
        assert access["spec"]["type"] == "ClusterIP"
        assert access["spec"]["selector"] == {"app": "itgraph-postgres"}


def test_watch_and_bot_run_one_at_a_time(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    for name in ("itgraph-watch", "itgraph-bot"):
        deployment = named(objects, "Deployment", name)
        assert deployment["spec"]["strategy"]["type"] == "Recreate"
    watch = named(objects, "Deployment", "itgraph-watch")
    assert (
        watch["spec"]["template"]["spec"]["terminationGracePeriodSeconds"]
        == 90
    )


def test_replicas_follow_whether_the_environment_collects(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    for name, replicas in (("a", 1), ("b", 0)):
        watch = named(
            everything(rendered[name]), "Deployment", "itgraph-watch"
        )
        assert watch["spec"]["replicas"] == replicas


# name -> (schedule, startingDeadline, activeDeadline). Stated in full: a
# typo'd minute belongs in a failing test, not in a cluster.
SCHEDULES = {
    "itgraph-detect": ("2-59/15 * * * *", 600, 3000),
    # The possible families, seven minutes after each detection pass and on
    # a minute no other job takes; fifteen minutes, one slot.
    "itgraph-offer-families": ("9-59/15 * * * *", 600, 900),
    # Ten minutes: under Forbid a stuck pass blocks the passes after it.
    "itgraph-yt-watch": ("*/15 * * * *", 600, 600),
    "itgraph-backup": ("40 */4 * * *", 10800, 7200),
    # The day's texts become vectors before anything else wakes; the
    # baselines' twenty-three hours, and twelve to re-embed the corpus.
    "itgraph-embed": ("0 4 * * *", 82800, 43200),
    "itgraph-tg-baselines": ("30 4 * * *", 82800, 10800),
    "itgraph-yt-refresh": ("0 5 * * *", 82800, 10800),
    # Both lookup queues, an hour after the refresh; a missed run starts
    # the same day, and the bounded pass needs no half hour.
    "itgraph-yt-lookup": ("0 6 * * *", 82800, 1800),
    # Six minutes after each poll pass; ten to finish, as the pass it follows.
    "itgraph-yt-score": ("6-59/15 * * * *", 600, 600),
    # Half an hour after the refresh, which brings the settled readings.
    "itgraph-yt-baselines": ("30 5 * * *", 82800, 10800),
    # Monday morning; six days to catch up a missed Monday.
    "itgraph-yt-weekly": ("0 10 * * 1", 518400, 1800),
    # Telegram's list, the same Monday morning and the same six days.
    "itgraph-tg-weekly": ("0 10 * * 1", 518400, 1800),
    # Telegram's rising channels, daily; a missed run starts the same day.
    "itgraph-tg-offer": ("0 11 * * *", 46800, 1800),
    # YouTube's, the same minute and the same thirteen hours.
    "itgraph-yt-offer": ("0 11 * * *", 46800, 1800),
    # Hourly, for a new seed; a late start gives way to the next hour's.
    "itgraph-yt-backfill": ("30 * * * *", 3300, 3000),
    # The subtitles pass, hourly at seven past; a missed run starts the same
    # hour, and 150 videos at four requests every three seconds and a half are
    # about 35 minutes.
    "itgraph-yt-subtitles": ("7 * * * *", 1800, 3300),
    # The reader of channel links, once a night at twenty past three; a run
    # missed while the host was off starts when it is back, the same day, and
    # fifty pages at six seconds are five minutes.
    "itgraph-yt-channel-links": ("20 3 * * *", 82800, 1800),
    # The summaries pass, hourly at twenty-seven past; a missed run starts
    # the same hour, and the deadline is the run's forty minutes and fifteen
    # more for the video in hand.
    "itgraph-yt-summaries": ("27 * * * *", 1800, 3300),
    # The radar, every quarter hour five minutes after a scoring pass; half
    # an hour for a run that reads the model and a batch of vectors.
    "itgraph-yt-radar": ("11-59/15 * * * *", 600, 1800),
    # Three minutes later, the comments of what passed: one request each.
    "itgraph-yt-radar-comments": ("13-59/15 * * * *", 600, 600),
}


def test_cronjobs_moscow_time_forbid_and_no_retry(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    jobs = of(everything(rendered["a"]), "CronJob")
    assert {job["metadata"]["name"] for job in jobs} == set(SCHEDULES)
    for job in jobs:
        name = job["metadata"]["name"]
        schedule, starting, active = SCHEDULES[name]
        spec = job["spec"]
        job_spec = spec["jobTemplate"]["spec"]
        assert spec["schedule"] == schedule, name
        assert spec["timeZone"] == "Europe/Moscow", name
        assert spec["concurrencyPolicy"] == "Forbid", name
        assert spec["startingDeadlineSeconds"] == starting, name
        assert spec["successfulJobsHistoryLimit"] == 3, name
        assert spec["failedJobsHistoryLimit"] == 3, name
        assert job_spec["backoffLimit"] == 0, name
        assert job_spec["activeDeadlineSeconds"] == active, name
        assert job_spec["template"]["spec"]["restartPolicy"] == "Never", name


def test_detection_is_sibling_containers_and_derive_comes_before_alerts(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    detect = named(everything(rendered["a"]), "CronJob", "itgraph-detect")
    spec = detect["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    assert "initContainers" not in spec
    tg_alerts, tg_score, reviews = spec["containers"]
    assert tg_alerts["name"] == "tg-alerts"
    assert tg_alerts["command"] == [
        "sh",
        "-c",
        "itgraph tg derive && itgraph tg alerts",
    ]
    assert tg_score["name"] == "tg-score"
    assert tg_score["args"] == ["tg", "score"]
    # Beside the other two, so that neither holds back a decision.
    assert reviews["args"] == ["apply-reviews"]
    assert reviews["envFrom"] == tg_score["envFrom"]


def test_every_container_of_ours_runs_in_moscow_time(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    assert named(objects, "ConfigMap", "itgraph-config")["data"]["TZ"] == (
        "Europe/Moscow"
    )
    for pod, _, spec in pods(objects):
        for container in containers(spec):
            assert "TZ" in keys_read(objects, container), pod


def test_nothing_is_exposed_outside_the_cluster(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    for service in of(objects, "Service"):
        assert service["spec"]["type"] == "ClusterIP"
    assert not of(objects, "Ingress")


def proxy_config(objects: Objects) -> dict[str, Any]:
    secret = named(objects, "Secret", "itgraph-proxy")
    config: dict[str, Any] = json.loads(secret["stringData"]["config.json"])
    return config


def test_the_proxy_has_exactly_one_way_out(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    config = proxy_config(everything(rendered["a"]))
    [inbound] = config["inbounds"]
    assert inbound["port"] == 1080
    assert inbound["settings"]["auth"] == "password"
    assert inbound["settings"]["udp"] is False
    assert inbound["settings"]["accounts"][0]["user"] == "itgraph"
    # One outbound, no freedom, no routing: whatever the VPN server cannot
    # carry has nowhere to go.
    assert len(config["outbounds"]) == 1
    assert config["outbounds"][0]["protocol"] != "freedom"
    assert "routing" not in config


def test_an_environment_that_does_not_collect_has_the_closing_outbound(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    config = proxy_config(everything(rendered["b"]))
    assert config["outbounds"] == [{"protocol": "blackhole"}]


def test_nothing_in_the_role_execs_into_the_proxy() -> None:
    for path in (ROLE / "tasks").glob("*.yml"):
        text = path.read_text()
        assert "exec" not in text or "itgraph-proxy" not in text, path.name


def keys_of(objects: Objects, kind: str, name: str) -> set[str]:
    obj = named(objects, kind, name)
    if kind == "CronJob":
        spec = obj["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    else:
        spec = obj["spec"]["template"]["spec"]
    return {
        key
        for container in containers(spec)
        for key in keys_read(objects, container)
    }


SECRET_KEYS = {
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "BOT_ADMIN_ID",
    "BOT_SEARCH_HASH_KEY",
    "BOT_TRANSLATION_API_KEY",
    "PROXY_PASSWORD",
    "B2_APPLICATION_KEY",
    "YOUTUBE_API_KEY",
    "YOUTUBE_SUMMARIES_API_KEY",
}


@pytest.mark.parametrize(
    ("kind", "name", "has"),
    [
        (
            "Deployment",
            "itgraph-bot",
            {"TELEGRAM_BOT_TOKEN", "BOT_ADMIN_ID", "BOT_SEARCH_HASH_KEY"},
        ),
        ("Deployment", "itgraph-metrics", set()),
        ("Deployment", "itgraph-mcp", set()),
        ("CronJob", "itgraph-detect", set()),
        ("CronJob", "itgraph-tg-baselines", set()),
        ("CronJob", "itgraph-yt-score", set()),
        ("CronJob", "itgraph-yt-baselines", set()),
        ("CronJob", "itgraph-yt-weekly", set()),
        ("CronJob", "itgraph-tg-weekly", set()),
        ("CronJob", "itgraph-tg-offer", set()),
        ("CronJob", "itgraph-yt-offer", {"YOUTUBE_API_KEY"}),
        ("CronJob", "itgraph-offer-families", {"YOUTUBE_API_KEY"}),
        ("CronJob", "itgraph-backup", {"B2_APPLICATION_KEY"}),
        ("CronJob", "itgraph-yt-watch", {"YOUTUBE_API_KEY"}),
        ("CronJob", "itgraph-yt-refresh", {"YOUTUBE_API_KEY"}),
        ("CronJob", "itgraph-yt-lookup", {"YOUTUBE_API_KEY"}),
        ("CronJob", "itgraph-yt-backfill", {"YOUTUBE_API_KEY"}),
        # The subtitles pass and the reader of channel links hold the
        # password of their proxy.
        ("CronJob", "itgraph-yt-subtitles", {"PROXY_PASSWORD"}),
        ("CronJob", "itgraph-yt-channel-links", {"PROXY_PASSWORD"}),
        # The summaries pass holds its provider's key.
        ("CronJob", "itgraph-yt-summaries", {"YOUTUBE_SUMMARIES_API_KEY"}),
        # The radar reaches the database alone; its comments job holds the
        # YouTube key.
        ("CronJob", "itgraph-yt-radar", set()),
        ("CronJob", "itgraph-yt-radar-comments", {"YOUTUBE_API_KEY"}),
        (
            "Deployment",
            "itgraph-watch",
            {"TELEGRAM_API_ID", "TELEGRAM_API_HASH", "PROXY_PASSWORD"},
        ),
    ],
)
def test_each_workload_holds_only_its_own_secrets(
    rendered: dict[str, dict[str, Objects]],
    kind: str,
    name: str,
    has: set[str],
) -> None:
    keys = keys_of(everything(rendered["a"]), kind, name)
    assert keys & SECRET_KEYS == has
    assert "DATABASE_URL" in keys


def test_the_bot_and_the_exporter_get_their_own_roles_url(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    for name, role in (
        ("itgraph-bot", "itgraph_bot"),
        ("itgraph-metrics", "itgraph_metrics"),
        ("itgraph-mcp", "itgraph_mcp"),
        ("itgraph-database", "itgraph"),
    ):
        url = named(objects, "Secret", name)["stringData"]["DATABASE_URL"]
        assert url.startswith(f"postgresql+asyncpg://{role}:"), name
        assert "@itgraph-postgres:5432/" in url, name


def test_the_bot_pod_threads_and_resources_are_sized_for_search(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    bot = named(everything(rendered["a"]), "Deployment", "itgraph-bot")
    container = bot["spec"]["template"]["spec"]["containers"][0]
    env = {item["name"]: item["value"] for item in container["env"]}
    assert env["OPENBLAS_NUM_THREADS"] == "1"
    assert env["OMP_NUM_THREADS"] == "1"
    assert container["resources"] == {
        "requests": {"cpu": "100m", "memory": "1Gi"},
        "limits": {"cpu": 2, "memory": "1.5Gi"},
    }


def test_the_environment_points_where_it_must(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    config = named(objects, "ConfigMap", "itgraph-config")["data"]
    # Empty, not absent: the tools run from the image, as local processes.
    assert config["POSTGRES_CONTAINER"] == ""
    assert config["BACKUP_DIR"] == "/backups"
    assert config["TELEGRAM_SESSION"].startswith("/session/")
    assert config["YOUTUBE_BACKFILL_ENABLED"] == "true"
    # The comments backfill ships off: the first days' readings are read
    # before history is walked for its comments.
    assert config["COMMENTS_BACKFILL_ENABLED"] == "false"
    assert config["YOUTUBE_ALERT_SPIKE_Z"] == "3.0"
    assert "TELEGRAM_BOT_API_URL" not in config
    telegram = named(objects, "Secret", "itgraph-telegram")["stringData"]
    assert telegram["PROXY_HOST"] == "itgraph-proxy"
    assert telegram["PROXY_PORT"] == "1080"
    assert telegram["PROXY_USERNAME"] == "itgraph"
    assert telegram["PROXY_TYPE"] == "socks5"


# The search's translation, as a suite's stand-in is asked of it.
TRANSLATION = {
    "itgraph_bot_translation_api_key": "fakeTranslationKeySetA",
    "itgraph_bot_translation_api_url": "http://model.example-invalid:8081/v1",
}
# The summaries' provider, as a vault names it for that pass.
SUMMARIZER = {
    "itgraph_yt_summaries_base_url": "https://model.example-invalid/v4",
    "itgraph_yt_summaries_model": "test-model-of-the-summaries",
}


def test_the_bot_asks_the_model_the_summaries_ask_where_a_key_is_given(
    rendered: dict[str, dict[str, Objects]],
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """With no key given — set A as it is — the bot's Secret holds no such
    setting and the ConfigMap neither the address nor the model: no translator
    is built. Given, the key is the bot's alone, and the model is the one the
    summaries ask — the address and the name the vault gives that pass, which
    the bot's pod holds none of otherwise — save that a stand-in's address
    stands in for the address alone."""
    plain = everything(rendered["a"])
    assert (
        "BOT_TRANSLATION_API_KEY"
        not in named(plain, "Secret", "itgraph-bot")["stringData"]
    )
    config = named(plain, "ConfigMap", "itgraph-config")["data"]
    assert "BOT_TRANSLATION_BASE_URL" not in config
    assert "BOT_TRANSLATION_MODEL" not in config

    def config_under(
        extra: dict[str, str], tmp: pytest.TempPathFactory
    ) -> Objects:
        return named(
            everything(
                render_set(
                    "a",
                    tmp.mktemp("translated"),
                    extra={**extra, **SUMMARIZER},
                )
            ),
            "ConfigMap",
            "itgraph-config",
        )["data"]

    config = config_under(
        {"itgraph_bot_translation_api_key": "fakeTranslationKeySetA"},
        tmp_path_factory,
    )
    assert (
        config["BOT_TRANSLATION_BASE_URL"]
        == "https://model.example-invalid/v4"
    )
    assert config["BOT_TRANSLATION_MODEL"] == "test-model-of-the-summaries"

    config = config_under(TRANSLATION, tmp_path_factory)
    assert (
        config["BOT_TRANSLATION_BASE_URL"]
        == "http://model.example-invalid:8081/v1"
    )
    assert config["BOT_TRANSLATION_MODEL"] == "test-model-of-the-summaries"

    given = everything(
        render_set(
            "a", tmp_path_factory.mktemp("translated"), extra=TRANSLATION
        )
    )
    bot = named(given, "Secret", "itgraph-bot")["stringData"]
    assert bot["BOT_TRANSLATION_API_KEY"] == "fakeTranslationKeySetA"
    for name, _labels, spec in pods(given):
        for container in containers(spec):
            holds = "BOT_TRANSLATION_API_KEY" in keys_read(given, container)
            assert holds == (name == "itgraph-bot"), name


def test_a_key_absent_means_no_youtube_job_and_no_key(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["b"])
    jobs = {job["metadata"]["name"] for job in of(objects, "CronJob")}
    # YouTube's scoring needs no key, and runs whatever the key.
    assert jobs == {
        "itgraph-detect",
        "itgraph-tg-baselines",
        "itgraph-backup",
        "itgraph-embed",
        "itgraph-yt-score",
        "itgraph-yt-baselines",
        "itgraph-yt-weekly",
        "itgraph-tg-weekly",
        "itgraph-tg-offer",
        "itgraph-yt-offer",
        # Telegram's pairs need no key, so the possible families are raised
        # whatever the key.
        "itgraph-offer-families",
    }
    assert not [
        s
        for s in of(objects, "Secret")
        if s["metadata"]["name"] == "itgraph-youtube"
    ]
    # Nor the subtitles' proxy, either of its Secrets, or its Service. Their
    # network policies are there as everywhere, selecting nothing.
    assert not [
        obj
        for obj in objects
        if obj["kind"] != "NetworkPolicy"
        and obj["metadata"]["name"]
        in {"itgraph-proxy-youtube", "itgraph-youtube-exit"}
    ]
    for _, _, spec in pods(objects):
        for container in containers(spec):
            assert "YOUTUBE_API_KEY" not in keys_read(objects, container)


@pytest.mark.parametrize("environment", SETS)
def test_telegram_s_weekly_list_runs_in_every_environment(
    rendered: dict[str, dict[str, Objects]], environment: str
) -> None:
    """Collecting or not: it reads collected data alone, so a test
    environment lists its restored copy into its own chat."""
    objects = everything(rendered[environment])
    job = named(objects, "CronJob", "itgraph-tg-weekly")
    spec = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    [container] = spec["containers"]
    assert container["args"] == ["tg", "weekly"]
    assert job["spec"]["schedule"] == "0 10 * * 1"
    assert job["spec"]["timeZone"] == "Europe/Moscow"
    keys = keys_of(objects, "CronJob", "itgraph-tg-weekly")
    assert keys & SECRET_KEYS == set()
    assert "DATABASE_URL" in keys
    assert not [m for m in spec.get("volumes", []) if "session" in m["name"]]
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database"
    }


@pytest.mark.parametrize("environment", SETS)
def test_telegram_s_rising_selection_runs_in_every_environment(
    rendered: dict[str, dict[str, Objects]], environment: str
) -> None:
    """Collecting or not: it reads collected data alone, so a test
    environment offers its restored copy into its own chat."""
    objects = everything(rendered[environment])
    job = named(objects, "CronJob", "itgraph-tg-offer")
    spec = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    [container] = spec["containers"]
    assert container["args"] == ["tg", "offer"]
    assert job["spec"]["schedule"] == "0 11 * * *"
    assert job["spec"]["timeZone"] == "Europe/Moscow"
    keys = keys_of(objects, "CronJob", "itgraph-tg-offer")
    assert keys & SECRET_KEYS == set()
    assert "DATABASE_URL" in keys
    assert not [m for m in spec.get("volumes", []) if "session" in m["name"]]
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database"
    }


@pytest.mark.parametrize("environment", SETS)
def test_the_embedding_job_runs_in_every_environment(
    rendered: dict[str, dict[str, Objects]], environment: str
) -> None:
    """Collecting or not, key or not: it needs only the database and
    the image, which carries the model, so a test environment embeds
    its restored texts like any other."""
    objects = everything(rendered[environment])
    job = named(objects, "CronJob", "itgraph-embed")
    spec = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    [container] = spec["containers"]
    assert container["args"] == ["embed"]
    assert job["spec"]["schedule"] == "0 4 * * *"
    assert job["spec"]["timeZone"] == "Europe/Moscow"
    keys = keys_of(objects, "CronJob", "itgraph-embed")
    assert keys & SECRET_KEYS == set()
    assert "DATABASE_URL" in keys
    assert not [m for m in spec.get("volumes", []) if "session" in m["name"]]
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database"
    }
    # Bounded, as the design says: four CPUs to match the wrapper's
    # ONNX threads, and memory for the model and a run of eight long
    # texts — 1.9 GiB measured on the collection host, against 4 Gi.
    assert container["resources"] == {
        "requests": {"cpu": 1, "memory": "2Gi"},
        "limits": {"cpu": 4, "memory": "4Gi"},
    }


def test_the_embed_deadline_is_an_input(tmp_path: Path) -> None:
    """Twelve hours by default (`SCHEDULES` says so). A release that
    changes the embedding model re-embeds every vector in this job's own
    run, and the inventory sets the deadline to days for it."""
    moved = render_set(
        "a",
        tmp_path / "embed-deadline",
        extra={"itgraph_embed_active_deadline": 1209600},
    )

    job = named(everything(moved), "CronJob", "itgraph-embed")
    assert (
        job["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"] == 1209600
    )
    # The schedule and the starting deadline are not the input's.
    assert (
        job["spec"]["schedule"],
        job["spec"]["startingDeadlineSeconds"],
    ) == (
        "0 4 * * *",
        82800,
    )


@pytest.mark.parametrize("environment", SETS)
def test_youtube_s_rising_selection_runs_in_every_environment(
    rendered: dict[str, dict[str, Objects]], environment: str
) -> None:
    """Collecting or not, key or not: the ranking reads collected data
    alone, so a test environment offers its restored copy into its own
    chat."""
    objects = everything(rendered[environment])
    job = named(objects, "CronJob", "itgraph-yt-offer")
    spec = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    [container] = spec["containers"]
    assert container["args"] == ["yt", "offer"]
    assert job["spec"]["schedule"] == "0 11 * * *"
    assert job["spec"]["timeZone"] == "Europe/Moscow"
    assert "DATABASE_URL" in keys_of(objects, "CronJob", "itgraph-yt-offer")
    assert not [m for m in spec.get("volumes", []) if "session" in m["name"]]


def test_youtube_s_selection_buys_payloads_where_a_key_is(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """The one call that titles the day's cards: where a key is
    configured the selection reaches YouTube for the offered channels'
    payloads."""
    objects = everything(rendered["a"])
    job = named(objects, "CronJob", "itgraph-yt-offer")
    assert keys_of(objects, "CronJob", "itgraph-yt-offer") & SECRET_KEYS == {
        "YOUTUBE_API_KEY"
    }
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database",
        "itgraph/internet",
    }


def test_youtube_s_selection_without_a_key_has_no_way_out(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """A test environment's selection holds no key and asks YouTube for
    nothing, so it has no way out either."""
    job = named(everything(rendered["b"]), "CronJob", "itgraph-yt-offer")
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database"
    }


@pytest.mark.parametrize("environment", SETS)
def test_the_possible_families_are_offered_in_every_environment(
    rendered: dict[str, dict[str, Objects]], environment: str
) -> None:
    """Collecting or not, key or not: Telegram's pairs are read from
    collected data alone, so a test environment offers its restored copy
    into its own chat."""
    objects = everything(rendered[environment])
    job = named(objects, "CronJob", "itgraph-offer-families")
    spec = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    [container] = spec["containers"]
    assert container["args"] == ["offer-families"]
    assert job["spec"]["schedule"] == "9-59/15 * * * *"
    assert job["spec"]["timeZone"] == "Europe/Moscow"
    assert "DATABASE_URL" in keys_of(
        objects, "CronJob", "itgraph-offer-families"
    )
    assert not [m for m in spec.get("volumes", []) if "session" in m["name"]]


def test_the_possible_families_buy_payloads_where_a_key_is(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """The one call that titles YouTube's cards the day their pairs are
    raised: where a key is configured, the job reaches YouTube for the
    payload-less channels' payloads."""
    objects = everything(rendered["a"])
    job = named(objects, "CronJob", "itgraph-offer-families")
    assert keys_of(
        objects, "CronJob", "itgraph-offer-families"
    ) & SECRET_KEYS == {"YOUTUBE_API_KEY"}
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database",
        "itgraph/internet",
    }


def test_the_possible_families_without_a_key_have_no_way_out(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """A test environment's run holds no key and asks YouTube for nothing:
    Telegram's pairs are offered all the same, and YouTube's cards link
    their channels by id."""
    objects = everything(rendered["b"])
    job = named(objects, "CronJob", "itgraph-offer-families")
    assert not keys_of(objects, "CronJob", "itgraph-offer-families") & (
        SECRET_KEYS
    )
    labels = job["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert {k for k in labels if k.startswith("itgraph/")} == {
        "itgraph/database"
    }


@pytest.mark.parametrize("environment", SETS)
def test_no_job_previews_the_selection(
    rendered: dict[str, dict[str, Objects]], environment: str
) -> None:
    """`--preview` names channels, and a job's output is kept."""
    for name, _, spec in pods(everything(rendered[environment])):
        for container in containers(spec):
            assert "--preview" not in container.get("args", []), name
            assert "--preview" not in " ".join(container.get("command", [])), (
                name
            )


def test_no_offsite_means_no_key_and_no_way_out(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["b"])
    backup = named(objects, "CronJob", "itgraph-backup")
    assert "B2_KEY_ID" not in keys_of(objects, "CronJob", "itgraph-backup")
    labels = backup["spec"]["jobTemplate"]["spec"]["template"]["metadata"][
        "labels"
    ]
    assert "itgraph/internet" not in labels


# What each pod may reach, by the labels that say so.
REACH = {
    "itgraph-watch": {"itgraph/database", "itgraph/telegram"},
    "itgraph-bot": {"itgraph/database", "itgraph/internet"},
    "itgraph-metrics": {"itgraph/database"},
    "itgraph-mcp": {"itgraph/database"},
    "itgraph-detect": {"itgraph/database"},
    "itgraph-tg-baselines": {"itgraph/database"},
    "itgraph-yt-score": {"itgraph/database"},
    "itgraph-yt-baselines": {"itgraph/database"},
    "itgraph-yt-weekly": {"itgraph/database"},
    "itgraph-tg-weekly": {"itgraph/database"},
    "itgraph-embed": {"itgraph/database"},
    "itgraph-tg-offer": {"itgraph/database"},
    # Where a key is configured, the one call that buys the day's
    # payloads rides with the selection.
    "itgraph-yt-offer": {"itgraph/database", "itgraph/internet"},
    # The possible families, on the same footing: the call that titles
    # YouTube's pairs rides where a key is.
    "itgraph-offer-families": {"itgraph/database", "itgraph/internet"},
    "itgraph-backup": {"itgraph/database", "itgraph/internet"},
    "itgraph-yt-watch": {"itgraph/database", "itgraph/internet"},
    "itgraph-yt-refresh": {"itgraph/database", "itgraph/internet"},
    "itgraph-yt-lookup": {"itgraph/database", "itgraph/internet"},
    "itgraph-yt-backfill": {"itgraph/database", "itgraph/internet"},
    # The subtitles pass: YouTube's site through the subtitles' proxy, and
    # never the Data API's way.
    "itgraph-yt-subtitles": {"itgraph/database", "itgraph/youtube"},
    # The reader of channel links: the site, the same way.
    "itgraph-yt-channel-links": {"itgraph/database", "itgraph/youtube"},
    # The summaries pass: its provider over the internet, from the host's
    # own address and through neither proxy.
    "itgraph-yt-summaries": {"itgraph/database", "itgraph/internet"},
    # The radar reads the database and the model in the image alone; the
    # comments job also reaches YouTube.
    "itgraph-yt-radar": {"itgraph/database"},
    "itgraph-yt-radar-comments": {"itgraph/database", "itgraph/internet"},
    "itgraph-proxy": {"itgraph/internet"},
    "itgraph-proxy-youtube": {"itgraph/internet"},
    "itgraph-postgres": set(),
    "console-plain": {"itgraph/database", "itgraph/internet"},
    "console-session": {"itgraph/database", "itgraph/telegram"},
    "console-subtitles": {"itgraph/database", "itgraph/youtube"},
    "console-summaries": {"itgraph/database", "itgraph/internet"},
    "console-backups": {"itgraph/database"},
}


def test_each_workload_carries_exactly_its_labels(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    seen = set()
    for name, labels, _ in pods(everything(rendered["a"])):
        seen.add(name)
        reach = {
            key
            for key in labels
            if key
            in {
                "itgraph/database",
                "itgraph/telegram",
                "itgraph/youtube",
                "itgraph/internet",
            }
        }
        assert reach == REACH[name], name
    assert seen == set(REACH)


def test_everything_is_denied_both_ways_first(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    deny = named(objects, "NetworkPolicy", "itgraph-deny-all")
    assert deny["spec"]["podSelector"] == {}
    assert sorted(deny["spec"]["policyTypes"]) == ["Egress", "Ingress"]
    assert "ingress" not in deny["spec"]
    assert "egress" not in deny["spec"]


def test_dns_is_opened_for_all_but_the_database(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    dns = named(everything(rendered["a"]), "NetworkPolicy", "itgraph-dns")
    assert dns["spec"]["podSelector"]["matchExpressions"] == [
        {"key": "app", "operator": "NotIn", "values": ["itgraph-postgres"]}
    ]


def test_the_internet_is_public_addresses_alone(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    policy = named(
        everything(rendered["a"]), "NetworkPolicy", "itgraph-reach-internet"
    )
    [rule] = policy["spec"]["egress"]
    [peer] = rule["to"]
    assert peer["ipBlock"]["cidr"] == "0.0.0.0/0"
    assert {"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"} <= set(
        peer["ipBlock"]["except"]
    )


def test_the_scraper_alone_reads_the_series_on_that_port_alone(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    policy = named(objects, "NetworkPolicy", "itgraph-metrics")
    [rule] = policy["spec"]["ingress"]
    assert rule["ports"] == [{"protocol": "TCP", "port": METRICS_PORT}]
    [peer] = rule["from"]
    assert peer["podSelector"]["matchLabels"] == {
        "app.kubernetes.io/name": "prometheus"
    }
    assert peer["namespaceSelector"]["matchLabels"] == {
        "kubernetes.io/metadata.name": "monitoring"
    }
    exporter = named(objects, "Deployment", "itgraph-metrics")
    [container] = exporter["spec"]["template"]["spec"]["containers"]
    assert container["args"] == ["metrics"]
    assert container["ports"] == [
        {"name": "metrics", "containerPort": METRICS_PORT}
    ]
    assert named(objects, "Service", "itgraph-metrics")


def test_no_job_runs_what_is_for_a_person_to_read(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    # Reports print handles read from YouTube or what the operator's own
    # subscriptions link to, and a job's output is kept in the cluster's logs;
    # search spends a bucket of its own. All of them are run by hand.
    manual = {
        "rising",
        "mentions",
        "tg-lookup",
        "tg-candidates",
        "mention-lookup",
        "mention-candidates",
        "featured-candidates",
        "search",
        "search-candidates",
    }
    for name, _, spec in pods(everything(rendered["a"])):
        for container in containers(spec):
            assert not manual & set(container.get("args", [])), name
    refresh = named(everything(rendered["a"]), "CronJob", "itgraph-yt-refresh")
    [container] = refresh["spec"]["jobTemplate"]["spec"]["template"]["spec"][
        "containers"
    ]
    assert container["args"] == ["yt", "refresh"]
    # The lookup itself runs unattended, and prints counts and no channel.
    lookup = named(everything(rendered["a"]), "CronJob", "itgraph-yt-lookup")
    [container] = lookup["spec"]["jobTemplate"]["spec"]["template"]["spec"][
        "containers"
    ]
    assert container["args"] == ["yt", "rising-lookups"]


@pytest.mark.parametrize("name", SETS)
def test_every_object_lives_in_the_namespace(
    rendered: dict[str, dict[str, Objects]], name: str
) -> None:
    objects = everything(rendered[name])
    namespace = yaml.safe_load((INPUTS / f"{name}.yml").read_text())[
        "itgraph_namespace"
    ]
    assert [o["metadata"]["name"] for o in of(objects, "Namespace")] == [
        namespace
    ]
    for obj in objects:
        if obj["kind"] != "Namespace":
            assert obj["metadata"]["namespace"] == namespace, obj["metadata"]


def test_the_namespace_manifest_holds_no_pod_security_label(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    # The label comes last in a run, by `kubectl label`. Were it here, a
    # first run on a live namespace could not go back.
    [namespace] = rendered["a"]["namespace"]
    assert "labels" not in namespace["metadata"]


def test_claims_and_sizes(rendered: dict[str, dict[str, Objects]]) -> None:
    claims = {
        claim["metadata"]["name"]: claim
        for claim in of(everything(rendered["a"]), "PersistentVolumeClaim")
    }
    sizes = {
        "itgraph-database": "20Gi",
        "itgraph-backups": "20Gi",
        "itgraph-session": "1Gi",
    }
    assert set(claims) == set(sizes)
    for name, size in sizes.items():
        spec = claims[name]["spec"]
        assert spec["storageClassName"] == "example-retaining-class"
        assert spec["resources"]["requests"]["storage"] == size


def test_no_value_of_one_set_is_in_the_others_objects(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """What makes a test environment's objects provably its own."""

    own = (
        "itgraph_storage_class",
        "itgraph_postgres_access_ip",
        "itgraph_image",
        "itgraph_postgres_image",
        "itgraph_proxy_image",
        "itgraph_tg_api_id",
        "itgraph_tg_api_hash",
        "itgraph_bot_token",
        "itgraph_alert_chat_id",
        "itgraph_tg_alert_topic",
        "itgraph_yt_alert_topic_en",
        "itgraph_yt_alert_topic_ru",
        "itgraph_postgres_password",
        "itgraph_bot_postgres_password",
        "itgraph_metrics_postgres_password",
        "itgraph_mcp_postgres_password",
        "itgraph_tg_proxy_password",
    )

    def values(name: str) -> set[str]:
        inputs = yaml.safe_load((INPUTS / f"{name}.yml").read_text())
        return {str(inputs[key]) for key in own}

    a, b = values("a"), values("b")
    assert a & b == set()
    for name, other in (("a", b), ("b", a)):
        text = json.dumps(everything(rendered[name]))
        for value in other:
            assert value not in text, value


def test_no_secret_is_outside_the_secret_streams(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    secrets = [
        inputs[key]
        for key in (
            "itgraph_tg_api_hash",
            "itgraph_bot_token",
            "itgraph_postgres_password",
            "itgraph_bot_postgres_password",
            "itgraph_metrics_postgres_password",
            "itgraph_mcp_postgres_password",
            "itgraph_reader_postgres_password",
            "itgraph_tg_proxy_password",
            "itgraph_yt_api_key",
            "itgraph_b2_application_key",
        )
    ]
    for stream, objects in rendered["a"].items():
        kept = [o for o in objects if o["kind"] != "Secret"]
        text = json.dumps(kept)
        for secret in secrets:
            assert secret not in text, stream


def test_the_readers_password_is_in_no_object(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """An operator's door: no workload reads it, so no Secret holds it."""
    password = yaml.safe_load((INPUTS / "a.yml").read_text())[
        "itgraph_reader_postgres_password"
    ]
    assert password

    for stream, objects in rendered["a"].items():
        assert password not in json.dumps(objects), stream


def test_a_new_bot_token_changes_the_bots_template_alone(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    changed = render_set(
        "a",
        tmp_path / "new-token",
        extra={"itgraph_bot_token": "111:fakeNewBotToken"},
    )

    def annotation(streams: dict[str, Objects], kind: str, name: str) -> str:
        obj = named(everything(streams), kind, name)
        checksum: str = obj["spec"]["template"]["metadata"]["annotations"][
            "itgraph/config-checksum"
        ]
        return checksum

    assert annotation(changed, "Deployment", "itgraph-bot") != annotation(
        rendered["a"], "Deployment", "itgraph-bot"
    )
    for name in (
        "itgraph-watch",
        "itgraph-metrics",
        "itgraph-mcp",
        "itgraph-proxy",
    ):
        assert annotation(changed, "Deployment", name) == annotation(
            rendered["a"], "Deployment", name
        ), name
    assert changed["postgres"] == rendered["a"]["postgres"]


# The chat's id and its three topics: the bot's pod holds all four,
# always, and nothing else holds any.
ALERT_KEYS = {
    "ALERT_CHAT_ID",
    "TELEGRAM_ALERT_TOPIC",
    "YOUTUBE_ALERT_TOPIC_EN",
    "YOUTUBE_ALERT_TOPIC_RU",
}


def test_the_bot_holds_the_chat_and_nothing_else_does(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])

    assert ALERT_KEYS <= keys_of(objects, "Deployment", "itgraph-bot")
    for kind, name in (
        ("Deployment", "itgraph-watch"),
        ("Deployment", "itgraph-metrics"),
        ("Deployment", "itgraph-mcp"),
        ("CronJob", "itgraph-detect"),
    ):
        keys = keys_of(objects, kind, name)
        assert not keys & ALERT_KEYS, name


def test_a_new_youtube_topic_restarts_the_bot_alone(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    changed = render_set(
        "a",
        tmp_path / "new-topic",
        extra={"itgraph_yt_alert_topic_ru": 7109},
    )

    def annotation(streams: dict[str, Objects], name: str) -> str:
        obj = named(everything(streams), "Deployment", name)
        checksum: str = obj["spec"]["template"]["metadata"]["annotations"][
            "itgraph/config-checksum"
        ]
        return checksum

    assert annotation(changed, "itgraph-bot") != annotation(
        rendered["a"], "itgraph-bot"
    )
    for name in (
        "itgraph-watch",
        "itgraph-metrics",
        "itgraph-mcp",
        "itgraph-proxy",
    ):
        assert annotation(changed, name) == annotation(rendered["a"], name)


def test_a_new_api_hash_restarts_the_collector_and_not_the_bot(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    changed = render_set(
        "a",
        tmp_path / "new-hash",
        extra={"itgraph_tg_api_hash": "fakeNewApiHash"},
    )

    def template(streams: dict[str, Objects], name: str) -> Any:
        return named(everything(streams), "Deployment", name)["spec"][
            "template"
        ]

    assert template(changed, "itgraph-watch") != template(
        rendered["a"], "itgraph-watch"
    )
    assert template(changed, "itgraph-bot") == template(
        rendered["a"], "itgraph-bot"
    )


def test_the_console_holds_no_secret_and_mounts_the_session_on_request(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    jobs = console_jobs(objects)
    assert set(jobs) == {
        "plain",
        "session",
        "subtitles",
        "summaries",
        "backups",
    }
    for job in jobs.values():
        assert job["metadata"]["generateName"] == "itgraph-console-"
        assert job["metadata"]["labels"]["itgraph/console"] == "true"
        assert job["spec"]["ttlSecondsAfterFinished"] > 0
        [container] = job["spec"]["template"]["spec"]["containers"]
        assert container["command"][0] == "sleep"
        assert "activeDeadlineSeconds" not in job["spec"]

    def mounted(variant: str) -> set[str]:
        [container] = jobs[variant]["spec"]["template"]["spec"]["containers"]
        return {m["name"] for m in container["volumeMounts"]}

    assert mounted("plain") == {"tmp"}
    assert mounted("session") == {"tmp", "session"}
    assert mounted("subtitles") == {"tmp"}
    assert mounted("summaries") == {"tmp"}
    assert mounted("backups") == {"tmp", "backups"}

    [plain] = jobs["plain"]["spec"]["template"]["spec"]["containers"]
    assert "TELEGRAM_API_HASH" not in keys_read(objects, plain)
    [session] = jobs["session"]["spec"]["template"]["spec"]["containers"]
    assert "TELEGRAM_API_HASH" in keys_read(objects, session)
    # The subtitles' variant holds its proxy's settings and no Telegram
    # credential: what the schedule's pod holds, and nothing more.
    [subtitles] = jobs["subtitles"]["spec"]["template"]["spec"]["containers"]
    assert "PROXY_PASSWORD" in keys_read(objects, subtitles)
    assert "TELEGRAM_API_HASH" not in keys_read(objects, subtitles)
    # The summaries' variant holds the provider's settings and no Telegram
    # credential: what the schedule's pod holds, and nothing more.
    [summaries] = jobs["summaries"]["spec"]["template"]["spec"]["containers"]
    assert "YOUTUBE_SUMMARIES_API_KEY" in keys_read(objects, summaries)
    assert "TELEGRAM_API_HASH" not in keys_read(objects, summaries)
    [job] = named(objects, "CronJob", "itgraph-yt-summaries")["spec"][
        "jobTemplate"
    ]["spec"]["template"]["spec"]["containers"]
    assert keys_read(objects, summaries) == keys_read(objects, job)


def test_the_console_holds_the_search_and_the_whole_corpus(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """`itgraph search` runs in a console of any variant and holds the
    model and every vector as one matrix: about 2.5 GB at the end of
    the subtitles backfill, which is to sit inside the limit."""
    for job in console_jobs(everything(rendered["a"])).values():
        [container] = job["spec"]["template"]["spec"]["containers"]
        assert container["resources"]["limits"]["memory"] == "4Gi"


def test_nothing_ignored_is_in_the_image() -> None:
    """An allowlist, so `.env`, a session or a dump cannot be named by accident."""
    rules = [
        line
        for line in (REPO_ROOT / ".dockerignore").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert rules[0] == "*"
    allowed = {rule.removeprefix("!") for rule in rules[1:]}
    assert allowed == {
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        "README.md",
        "alembic.ini",
        "src/**",
    }
    assert all(rule.startswith("!") for rule in rules[1:])


def test_the_collector_listens_on_nothing_and_the_bot_on_its_one_port(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """What the pod specs say, and what the code could do behind them: a
    port nobody declared is not opened, either way."""
    for name in SETS:
        objects = everything(rendered[name])
        watch = named(objects, "Deployment", "itgraph-watch")["spec"][
            "template"
        ]["spec"]
        for container in containers(watch):
            assert "ports" not in container, name
        bot = named(objects, "Deployment", "itgraph-bot")["spec"]["template"][
            "spec"
        ]
        [container] = containers(bot)
        assert [port["containerPort"] for port in container["ports"]] == [
            BOT_HTTP_PORT
        ]
    sources = (REPO_ROOT / "src" / "itgraph").rglob("*.py")
    listening = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in sources
        if any(
            call in path.read_text()
            for call in ("start_server(", "web.TCPSite(", "run_app(")
        )
    }
    assert listening == {
        "src/itgraph/metrics/serve.py",
        "src/itgraph/bot/webhook.py",
    }


def test_defaults_are_held_to_the_code() -> None:
    defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
    fields = config_module.Settings.model_fields
    assert (
        defaults["itgraph_quiet_from_hour"]
        == fields["watch_quiet_from_hour"].default
    )
    assert (
        defaults["itgraph_quiet_to_hour"]
        == fields["watch_quiet_to_hour"].default
    )
    assert (
        defaults["itgraph_tg_alert_spike_z"] == fields["alert_spike_z"].default
    )
    assert (
        defaults["itgraph_yt_alert_spike_z"]
        == fields["youtube_alert_spike_z"].default
    )
    assert (
        defaults["itgraph_mcp_daily_vector_limit"]
        == fields["mcp_daily_vector_limit"].default
    )
    assert (
        defaults["itgraph_mcp_daily_transcript_limit"]
        == fields["mcp_daily_transcript_limit"].default
    )
    assert (
        defaults["itgraph_mcp_daily_read_limit"]
        == fields["mcp_daily_read_limit"].default
    )
    assert (
        defaults["itgraph_mcp_rate_per_minute"]
        == fields["mcp_rate_per_minute"].default
    )
    assert (
        defaults["itgraph_mcp_vector_rate_per_minute"]
        == fields["mcp_vector_rate_per_minute"].default
    )
    assert (
        defaults["itgraph_mcp_max_concurrent_vector"]
        == fields["mcp_max_concurrent_vector"].default
    )
    # The restore's trial reads one window for whether the bot may speak:
    # the bot's, for both platforms, is that same window in the same zone.
    for platform in ("alert", "youtube_alert"):
        for edge in ("from", "to"):
            assert (
                fields[f"{platform}_quiet_{edge}_hour"].default
                == defaults[f"itgraph_quiet_{edge}_hour"]
            ), (platform, edge)
    assert (
        fields["youtube_alert_timezone"].default
        == defaults["itgraph_timezone"]
    )
    # The summaries Job's deadline is derived from the role's default, so it
    # is held to the image's.
    assert (
        defaults["itgraph_yt_summaries_run_minutes"]
        == fields["youtube_summaries_run_minutes"].default
    )
    for name, (schedule, _, _) in SCHEDULES.items():
        key = "itgraph_" + name.removeprefix("itgraph-").replace("-", "_")
        assert defaults[key + "_schedule"] == schedule, key


def test_no_public_artifact_names_anything_real(tmp_path: Path) -> None:
    forbidden = ("root@", "inventory.ini", ".vault_pass")
    for path in ROLE.rglob("*"):
        if path.is_file():
            text = path.read_text()
            for word in forbidden:
                assert word not in text, (path.name, word)


# --- the subtitles' proxy, its job and their settings ------------------------


def proxy_config_named(objects: Objects, name: str) -> dict[str, Any]:
    secret = named(objects, "Secret", name)
    config: dict[str, Any] = json.loads(secret["stringData"]["config.json"])
    return config


def test_with_a_key_the_subtitles_proxy_is_beside_the_collector_s(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    for kind in ("Deployment", "Service", "Secret"):
        named(objects, kind, "itgraph-proxy-youtube")
    deployment = named(objects, "Deployment", "itgraph-proxy-youtube")
    assert deployment["spec"]["selector"]["matchLabels"] == {
        "app": "itgraph-proxy-youtube"
    }
    assert deployment["spec"]["strategy"]["type"] == "Recreate"
    # The collector's proxy under another name: the same pod, with the same
    # restricted settings.
    collector = named(objects, "Deployment", "itgraph-proxy")
    assert (
        deployment["spec"]["template"]["spec"]["containers"]
        == collector["spec"]["template"]["spec"]["containers"]
    )
    assert (
        deployment["spec"]["template"]["spec"]["securityContext"]
        == (collector["spec"]["template"]["spec"]["securityContext"])
    )
    service = named(objects, "Service", "itgraph-proxy-youtube")
    assert service["spec"]["selector"] == {"app": "itgraph-proxy-youtube"}


def test_each_proxy_has_its_own_password_and_its_one_way_out(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    objects = everything(rendered["a"])
    pairs = (
        (
            "itgraph-proxy",
            "itgraph_tg_proxy_password",
            "itgraph_tg_proxy_outbound",
        ),
        (
            "itgraph-proxy-youtube",
            "itgraph_yt_proxy_password",
            "itgraph_yt_proxy_outbound",
        ),
    )
    for name, password, outbound in pairs:
        config = proxy_config_named(objects, name)
        [inbound] = config["inbounds"]
        assert inbound["settings"]["accounts"] == [
            {"user": "itgraph", "pass": inputs[password]}
        ]
        assert config["outbounds"] == [inputs[outbound]]
        assert "routing" not in config
    # Two configs, not one given twice.
    assert (
        inputs["itgraph_tg_proxy_password"]
        != inputs["itgraph_yt_proxy_password"]
    )
    assert (
        inputs["itgraph_tg_proxy_outbound"]
        != inputs["itgraph_yt_proxy_outbound"]
    )


def test_the_collector_s_pod_and_secret_are_what_they_were(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """The subtitles' proxy was added beside the collector's, not through it."""
    objects = everything(rendered["a"])
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    telegram = named(objects, "Secret", "itgraph-telegram")["stringData"]
    assert set(telegram) == {
        "TELEGRAM_API_ID",
        "TELEGRAM_API_HASH",
        "PROXY_TYPE",
        "PROXY_HOST",
        "PROXY_PORT",
        "PROXY_USERNAME",
        "PROXY_PASSWORD",
    }
    assert telegram["PROXY_HOST"] == "itgraph-proxy"
    assert telegram["PROXY_PASSWORD"] == inputs["itgraph_tg_proxy_password"]
    watch = named(objects, "Deployment", "itgraph-watch")["spec"]["template"]
    assert watch["metadata"]["labels"] == {
        "app": "itgraph-watch",
        "itgraph/database": "true",
        "itgraph/telegram": "true",
    }
    assert [
        container["envFrom"] for container in watch["spec"]["containers"]
    ] == [
        [
            {"configMapRef": {"name": "itgraph-config"}},
            {"secretRef": {"name": "itgraph-database"}},
            {"secretRef": {"name": "itgraph-telegram"}},
        ]
    ]


def test_the_subtitles_job_holds_its_own_proxy_s_settings_and_no_other_secret(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    objects = everything(rendered["a"])
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    exit_settings = named(objects, "Secret", "itgraph-youtube-exit")[
        "stringData"
    ]
    assert exit_settings == {
        "PROXY_TYPE": "socks5",
        "PROXY_HOST": "itgraph-proxy-youtube",
        "PROXY_PORT": "1080",
        "PROXY_USERNAME": "itgraph",
        "PROXY_PASSWORD": inputs["itgraph_yt_proxy_password"],
    }
    # Not the collector's password, which that pod cannot reach.
    assert (
        exit_settings["PROXY_PASSWORD"] != inputs["itgraph_tg_proxy_password"]
    )
    job = named(objects, "CronJob", "itgraph-yt-subtitles")["spec"][
        "jobTemplate"
    ]["spec"]["template"]
    assert job["metadata"]["labels"] == {
        "app": "itgraph-yt-subtitles",
        "itgraph/database": "true",
        "itgraph/youtube": "true",
    }
    [container] = job["spec"]["containers"]
    assert container["args"] == ["yt", "subtitles"]
    assert container["envFrom"] == [
        {"configMapRef": {"name": "itgraph-config"}},
        {"secretRef": {"name": "itgraph-database"}},
        {"secretRef": {"name": "itgraph-youtube-exit"}},
    ]


def test_the_reader_of_channel_links_runs_nightly_under_the_role_s_limit(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """With a key configured, the reader is one of the schedules a deploy
    suspends with the rest — it is in the table above — and its Job runs
    the command under the limit the role was given, from the same env as the
    subtitles' Job: the database, the config and the exit's own Secret, so
    neither an API key nor a Telegram credential. Without a key no job runs
    it: `test_a_key_absent_means_no_youtube_job_and_no_key`."""
    objects = everything(rendered["a"])
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    template = named(objects, "CronJob", "itgraph-yt-channel-links")["spec"][
        "jobTemplate"
    ]["spec"]["template"]
    assert template["metadata"]["labels"] == {
        "app": "itgraph-yt-channel-links",
        "itgraph/database": "true",
        "itgraph/youtube": "true",
    }
    [container] = template["spec"]["containers"]
    assert container["args"] == [
        "yt",
        "channel-links",
        "--limit",
        str(inputs.get("itgraph_yt_channel_links_limit", 50)),
    ]
    assert container["envFrom"] == [
        {"configMapRef": {"name": "itgraph-config"}},
        {"secretRef": {"name": "itgraph-database"}},
        {"secretRef": {"name": "itgraph-youtube-exit"}},
    ]
    assert (
        named(objects, "CronJob", "itgraph-yt-channel-links")["spec"][
            "schedule"
        ]
        == "20 3 * * *"
    )


def test_the_subtitles_settings_reach_the_pods_and_restart_nothing(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    def settings(streams: dict[str, Objects]) -> tuple[str, ...]:
        config = named(everything(streams), "ConfigMap", "itgraph-config")[
            "data"
        ]
        return (
            config["YOUTUBE_SUBTITLES_DAILY_VIDEOS"],
            config["YOUTUBE_SUBTITLES_RUN_VIDEOS"],
            config["YOUTUBE_SUBTITLES_MONTHLY_GIGABYTES"],
            config["YOUTUBE_SUBTITLES_BACKFILL_ENABLED"],
        )

    # Nothing is read until the operator says how much a day.
    assert settings(rendered["a"]) == ("0", "150", "250", "false")

    moved = render_set(
        "a",
        tmp_path / "subtitles-moved",
        extra={
            "itgraph_yt_subtitles_daily_videos": 500,
            "itgraph_yt_subtitles_run_videos": 100,
            "itgraph_yt_subtitles_monthly_gigabytes": 300,
            "itgraph_yt_subtitles_backfill_enabled": True,
        },
    )
    assert settings(moved) == ("500", "100", "300", "true")

    def annotation(streams: dict[str, Objects], name: str) -> str:
        deployment = named(everything(streams), "Deployment", name)
        checksum: str = deployment["spec"]["template"]["metadata"][
            "annotations"
        ]["itgraph/config-checksum"]
        return checksum

    # A Job reads them each time it starts: no long-running workload does.
    for name in (
        "itgraph-watch",
        "itgraph-bot",
        "itgraph-metrics",
        "itgraph-mcp",
        "itgraph-proxy",
    ):
        assert annotation(moved, name) == annotation(rendered["a"], name), name


def test_the_summaries_job_holds_its_provider_s_settings_and_nothing_else(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """The database's URL, the key and the provider's settings — and no
    Telegram credential, no password of either proxy and no YouTube key."""
    objects = everything(rendered["a"])
    inputs = yaml.safe_load((INPUTS / "a.yml").read_text())
    held = named(objects, "Secret", "itgraph-yt-summaries")["stringData"]
    assert held == {
        "YOUTUBE_SUMMARIES_API_KEY": inputs["itgraph_yt_summaries_api_key"],
        "YOUTUBE_SUMMARIES_BASE_URL": "https://api.z.ai/api/paas/v4",
        "YOUTUBE_SUMMARIES_MODEL": "glm-4.7-flash",
        # The default provider's thinking, off: a JSON object in the Secret.
        "YOUTUBE_SUMMARIES_REQUEST_EXTRA": '{"thinking": {"type": "disabled"}}',
    }
    job = named(objects, "CronJob", "itgraph-yt-summaries")["spec"][
        "jobTemplate"
    ]["spec"]["template"]
    assert job["metadata"]["labels"] == {
        "app": "itgraph-yt-summaries",
        "itgraph/database": "true",
        "itgraph/internet": "true",
    }
    [container] = job["spec"]["containers"]
    assert container["args"] == ["yt", "summarize"]
    assert container["envFrom"] == [
        {"configMapRef": {"name": "itgraph-config"}},
        {"secretRef": {"name": "itgraph-database"}},
        {"secretRef": {"name": "itgraph-yt-summaries"}},
    ]
    keys = keys_read(objects, container)
    assert (
        not {
            "TELEGRAM_API_ID",
            "TELEGRAM_API_HASH",
            "TELEGRAM_BOT_TOKEN",
            "PROXY_PASSWORD",
            "YOUTUBE_API_KEY",
        }
        & keys
    )


def test_the_summaries_settings_reach_the_pods_and_restart_nothing(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    def settings(streams: dict[str, Objects]) -> tuple[str, ...]:
        config = named(everything(streams), "ConfigMap", "itgraph-config")[
            "data"
        ]
        return (
            config["YOUTUBE_SUMMARIES_DAILY_VIDEOS"],
            config["YOUTUBE_SUMMARIES_RUN_VIDEOS"],
            config["YOUTUBE_SUMMARIES_RUN_MINUTES"],
            config["YOUTUBE_SUMMARIES_MONTHLY_TOKENS"],
            config["YOUTUBE_SUMMARIES_BACKFILL_ENABLED"],
        )

    # Nothing is asked until the operator says how much a day.
    assert settings(rendered["a"]) == ("0", "150", "40", "0", "false")

    def template(streams: dict[str, Objects], name: str) -> Any:
        return named(everything(streams), "Deployment", name)["spec"][
            "template"
        ]

    # A new key, new settings for the provider, a moved ceiling, other
    # minutes and the backfill switched on: a Job reads them each time it
    # starts, and no long-running workload does.
    moved = render_set(
        "a",
        tmp_path / "summaries-moved",
        extra={
            "itgraph_yt_summaries_api_key": "fakeOtherSummariesKeySetA",
            "itgraph_yt_summaries_base_url": "https://provider.invalid/v1",
            "itgraph_yt_summaries_model": "another-model",
            "itgraph_yt_summaries_request_extra": {},
            "itgraph_yt_summaries_daily_videos": 500,
            "itgraph_yt_summaries_run_videos": 100,
            "itgraph_yt_summaries_run_minutes": 30,
            "itgraph_yt_summaries_monthly_tokens": 50_000_000,
            "itgraph_yt_summaries_backfill_enabled": True,
        },
    )
    assert settings(moved) == ("500", "100", "30", "50000000", "true")
    # The Job's deadline is the minutes and fifteen more, for the video in
    # hand; no other Job's moves with them.
    for job in of(everything(moved), "CronJob"):
        name = job["metadata"]["name"]
        deadline = job["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"]
        expected = (
            2700 if name == "itgraph-yt-summaries" else SCHEDULES[name][2]
        )
        assert deadline == expected, name
    held = named(everything(moved), "Secret", "itgraph-yt-summaries")[
        "stringData"
    ]
    assert held["YOUTUBE_SUMMARIES_API_KEY"] == "fakeOtherSummariesKeySetA"
    assert held["YOUTUBE_SUMMARIES_BASE_URL"] == "https://provider.invalid/v1"
    assert held["YOUTUBE_SUMMARIES_MODEL"] == "another-model"
    assert held["YOUTUBE_SUMMARIES_REQUEST_EXTRA"] == "{}"
    for name in (
        "itgraph-watch",
        "itgraph-bot",
        "itgraph-metrics",
        "itgraph-mcp",
    ):
        assert template(moved, name) == template(rendered["a"], name), name


def test_without_a_summaries_key_there_is_no_job_no_secret_and_no_variant(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """Set B collects nothing and holds no summaries key: both the job and
    the Secret that would hold it are retired by name, and no pod holds it."""
    objects = everything(rendered["b"])
    assert "itgraph-yt-summaries" not in {
        job["metadata"]["name"] for job in of(objects, "CronJob")
    }
    assert "itgraph-yt-summaries" not in {
        secret["metadata"]["name"] for secret in of(objects, "Secret")
    }
    assert set(console_jobs(objects)) == {"plain", "session", "backups"}
    for _, _, spec in pods(objects):
        for container in containers(spec):
            assert "YOUTUBE_SUMMARIES_API_KEY" not in keys_read(
                objects, container
            )


def test_a_new_config_for_the_subtitles_exit_restarts_that_proxy_alone(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    def annotation(streams: dict[str, Objects], name: str) -> str:
        deployment = named(everything(streams), "Deployment", name)
        checksum: str = deployment["spec"]["template"]["metadata"][
            "annotations"
        ]["itgraph/config-checksum"]
        return checksum

    for extra in (
        {"itgraph_yt_proxy_password": "fakeAnotherYoutubePasswordAaaa"},
        {
            "itgraph_yt_proxy_outbound": {
                "protocol": "vless",
                "settings": {
                    "vnext": [
                        {
                            "address": "fake-vpn-exit-a-third.invalid",
                            "port": 443,
                        }
                    ]
                },
            }
        },
    ):
        moved = render_set("a", tmp_path / "new-exit", extra=extra)
        assert annotation(moved, "itgraph-proxy-youtube") != annotation(
            rendered["a"], "itgraph-proxy-youtube"
        )
        for name in (
            "itgraph-proxy",
            "itgraph-watch",
            "itgraph-bot",
            "itgraph-metrics",
            "itgraph-mcp",
        ):
            assert annotation(moved, name) == annotation(
                rendered["a"], name
            ), name


def test_the_subtitles_proxy_is_opened_to_the_subtitles_job_alone(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    for name in SETS:
        objects = everything(rendered[name])
        policies = {
            policy["metadata"]["name"]: policy
            for policy in of(objects, "NetworkPolicy")
        }
        reach = policies["itgraph-reach-youtube-proxy"]
        assert reach["spec"]["podSelector"]["matchLabels"] == {
            "itgraph/youtube": "true"
        }
        assert reach["spec"]["policyTypes"] == ["Egress"]
        assert reach["spec"]["egress"] == [
            {
                "to": [
                    {
                        "podSelector": {
                            "matchLabels": {"app": "itgraph-proxy-youtube"}
                        }
                    }
                ],
                "ports": [{"protocol": "TCP", "port": 1080}],
            }
        ]
        proxy = policies["itgraph-proxy-youtube"]
        assert proxy["spec"]["podSelector"]["matchLabels"] == {
            "app": "itgraph-proxy-youtube"
        }
        assert proxy["spec"]["policyTypes"] == ["Ingress"]
        assert proxy["spec"]["ingress"] == [
            {
                "from": [
                    {
                        "podSelector": {
                            "matchLabels": {"itgraph/youtube": "true"}
                        }
                    }
                ],
                "ports": [{"protocol": "TCP", "port": 1080}],
            }
        ]
        # The collector's proxy is opened as it was: to `itgraph/telegram`.
        collector = policies["itgraph-proxy"]
        assert collector["spec"]["ingress"][0]["from"] == [
            {"podSelector": {"matchLabels": {"itgraph/telegram": "true"}}}
        ]


def test_neither_label_is_carried_by_the_other_s_workloads(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """So that neither workload can be made to leave by the other's exit."""
    for name, labels, _ in pods(everything(rendered["a"])):
        if name == "itgraph-watch":
            assert "itgraph/youtube" not in labels
        elif name in (
            "itgraph-yt-subtitles",
            "itgraph-yt-channel-links",
            "console-subtitles",
        ):
            assert "itgraph/telegram" not in labels
            assert "itgraph/internet" not in labels
    # The summaries pass leaves by neither proxy: only the label that lets a
    # pod reach the internet is its own, and no proxy's.
    for name, labels, _ in pods(everything(rendered["a"])):
        if name in ("itgraph-yt-summaries", "console-summaries"):
            assert "itgraph/telegram" not in labels
            assert "itgraph/youtube" not in labels


def test_without_a_key_the_console_has_no_subtitles_variant(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """No proxy to reach and no Secret to hold: the variant would name both."""
    assert set(console_jobs(everything(rendered["b"]))) == {
        "plain",
        "session",
        "backups",
    }


# --- the bot's HTTP port, its public route and its webhook ---------------------


def test_the_bot_s_port_is_probed_and_served_whatever_the_environment(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """In an environment nothing routes to as much as in one something
    does: the cluster asks after the bot either way."""
    for streams in rendered.values():
        objects = everything(streams)
        bot = named(objects, "Deployment", "itgraph-bot")["spec"]["template"]
        [container] = containers(bot["spec"])
        assert container["ports"] == [
            {"name": "http", "containerPort": BOT_HTTP_PORT}
        ]
        # Three probes of one path, which reads nothing.
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            assert container[probe]["httpGet"] == {
                "path": "/healthz",
                "port": "http",
            }, probe
        service = named(objects, "Service", "itgraph-bot")["spec"]
        assert service["type"] == "ClusterIP"
        assert service["selector"] == {"app": "itgraph-bot"}
        assert service["ports"] == [
            {"name": "http", "port": 80, "targetPort": "http"}
        ]


# Spelled out, as every fake secret in the suite is.
WEBHOOK_SECRET = "test-webhook-secret-for-the-route"
HOST = "bot.example-invalid"
ROUTE = {
    "itgraph_public_host": HOST,
    "itgraph_webhook_secret": WEBHOOK_SECRET,
    "itgraph_cluster_issuer": "letsencrypt",
}
SERVICE = {"name": "itgraph-bot", "port": {"name": "http"}}


@pytest.fixture(scope="session")
def routed(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Objects]:
    """Set A with the bot routed in: every stream, as a run renders it."""
    return render_set("a", tmp_path_factory.mktemp("routed"), extra=ROUTE)


def annotation(streams: dict[str, Objects], name: str) -> str:
    obj = named(everything(streams), "Deployment", name)
    checksum: str = obj["spec"]["template"]["metadata"]["annotations"][
        "itgraph/config-checksum"
    ]
    return checksum


def test_a_route_exposes_two_paths_of_the_bot_and_nothing_else(
    routed: dict[str, Objects],
) -> None:
    objects = everything(routed)
    ingress = named(objects, "Ingress", "itgraph-bot")

    [rule] = ingress["spec"]["rules"]
    assert rule["host"] == HOST
    assert [
        (path["path"], path["pathType"], path["backend"]["service"])
        for path in rule["http"]["paths"]
    ] == [
        ("/itgraph/webhook", "Exact", SERVICE),
        ("/itgraph/healthz", "Exact", SERVICE),
    ]
    # Over TLS alone: the certificate of that host, and the listener of it.
    assert ingress["spec"]["tls"] == [
        {"hosts": [HOST], "secretName": "itgraph-bot-tls"}
    ]
    annotations = ingress["metadata"]["annotations"]
    assert annotations["traefik.ingress.kubernetes.io/router.entrypoints"] == (
        "websecure"
    )
    assert annotations["traefik.ingress.kubernetes.io/router.middlewares"] == (
        "itgraph-strip-prefix@kubernetescrd"
    )
    # The prefix comes off on the way in: the bot serves the two paths alone.
    middleware = named(objects, "Middleware", "strip-prefix")
    assert middleware["spec"]["stripPrefix"]["prefixes"] == ["/itgraph"]
    assert [of(routed["bot"], kind) for kind in ("Ingress", "Middleware")] == [
        [ingress],
        [middleware],
    ]


def test_a_route_s_certificate_is_asked_of_the_cluster_s_issuer(
    routed: dict[str, Objects],
) -> None:
    certificate = named(everything(routed), "Certificate", "itgraph-bot-tls")

    assert certificate["spec"] == {
        "secretName": "itgraph-bot-tls",
        "issuerRef": {"name": "letsencrypt", "kind": "ClusterIssuer"},
        "dnsNames": [HOST],
    }


def test_the_bot_s_port_admits_the_ingress_controller_alone(
    routed: dict[str, Objects],
) -> None:
    objects = everything(routed)
    policy = named(objects, "NetworkPolicy", "itgraph-bot-ingress")
    admitted = {
        "namespaceSelector": {
            "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
        },
        "podSelector": {"matchLabels": {"app.kubernetes.io/name": "traefik"}},
    }

    assert policy["spec"] == {
        "podSelector": {"matchLabels": {"app": "itgraph-bot"}},
        "policyTypes": ["Ingress"],
        "ingress": [
            {
                "from": [admitted],
                "ports": [{"protocol": "TCP", "port": BOT_HTTP_PORT}],
            }
        ],
    }
    # That policy alone opens the port, in the whole namespace.
    opening = [
        other["metadata"]["name"]
        for other in of(objects, "NetworkPolicy")
        if other is not policy
        and any(
            BOT_HTTP_PORT in [port["port"] for port in rule.get("ports", [])]
            for rule in other["spec"].get("ingress", [])
        )
    ]
    assert opening == []
    # The issuer's challenge is brought to a solver of cert-manager's, which
    # the ingress controller alone reaches, on that port alone.
    solver = named(objects, "NetworkPolicy", "itgraph-acme-solver")
    assert solver["spec"] == {
        "podSelector": {
            "matchLabels": {"acme.cert-manager.io/http01-solver": "true"}
        },
        "policyTypes": ["Ingress"],
        "ingress": [
            {"from": [admitted], "ports": [{"protocol": "TCP", "port": 8089}]}
        ],
    }


def test_the_webhook_secret_is_the_bot_s_alone(
    routed: dict[str, Objects],
) -> None:
    """Whoever holds it can post the bot an update: it goes to one pod's
    environment, from one Secret."""
    objects = everything(routed)

    assert [
        secret["metadata"]["name"]
        for secret in of(objects, "Secret")
        if "TELEGRAM_WEBHOOK_SECRET" in secret.get("stringData", {})
    ] == ["itgraph-bot"]
    assert [
        name
        for name, _labels, spec in pods(objects)
        if any(
            "TELEGRAM_WEBHOOK_SECRET" in keys_read(objects, container)
            for container in containers(spec)
        )
    ] == ["itgraph-bot"]
    elsewhere = [
        obj
        for obj in objects
        if (obj["kind"], obj["metadata"]["name"]) != ("Secret", "itgraph-bot")
    ]
    assert WEBHOOK_SECRET not in json.dumps(elsewhere)
    assert "itgraph-bot" in {o["metadata"]["name"] for o in routed["secrets"]}


def test_a_new_webhook_secret_restarts_the_bot_alone(
    routed: dict[str, Objects], tmp_path: Path
) -> None:
    rotated = render_set(
        "a",
        tmp_path / "rotated",
        extra={**ROUTE, "itgraph_webhook_secret": "anotherTestWebhookSecret"},
    )

    assert annotation(rotated, "itgraph-bot") != annotation(
        routed, "itgraph-bot"
    )
    for name in (
        "itgraph-watch",
        "itgraph-metrics",
        "itgraph-mcp",
        "itgraph-proxy",
    ):
        assert annotation(rotated, name) == annotation(routed, name), name
    assert rotated["foundation"] == routed["foundation"]


def test_without_a_route_none_of_it_is_rendered(
    rendered: dict[str, dict[str, Objects]],
) -> None:
    """What a test environment and the end-to-end cluster are given: no
    object of a kind a cluster without Traefik or cert-manager lacks, and
    no policy opening the bot's port."""
    for streams in rendered.values():
        objects = everything(streams)
        assert not of(objects, "Ingress")
        assert not of(objects, "Middleware")
        assert not of(objects, "Certificate")
        assert not [
            policy["metadata"]["name"]
            for policy in of(objects, "NetworkPolicy")
            if any(
                BOT_HTTP_PORT
                in [port["port"] for port in rule.get("ports", [])]
                for rule in policy["spec"].get("ingress", [])
            )
        ]


def test_the_radar_settings_reach_the_pods_and_restart_nothing(
    rendered: dict[str, dict[str, Objects]], tmp_path: Path
) -> None:
    def config(streams: dict[str, Objects]) -> dict[str, str]:
        return named(everything(streams), "ConfigMap", "itgraph-config")[
            "data"
        ]

    def template(streams: dict[str, Objects], name: str) -> Any:
        return named(everything(streams), "Deployment", name)["spec"][
            "template"
        ]

    assert (
        config(rendered["a"])["YOUTUBE_RADAR_WINDOW_DAYS"],
        config(rendered["a"])["YOUTUBE_RADAR_MAX_FAMILIES"],
        config(rendered["a"])["YOUTUBE_RADAR_THRESHOLD"],
        config(rendered["a"])["YOUTUBE_RADAR_FALLBACK_THRESHOLD"],
        config(rendered["a"])["YOUTUBE_RADAR_MAX_AGE_HOURS"],
    ) == ("14", "1", "0.6", "0.63", "48")
    # No subscriber listed: the bot holds an empty list.
    assert (
        named(everything(rendered["a"]), "Secret", "itgraph-bot")[
            "stringData"
        ]["BOT_SUBSCRIBER_IDS"]
        == "[]"
    )
    # And a test environment, which lists none, keeps the empty default.
    assert (
        named(everything(rendered["b"]), "Secret", "itgraph-bot")[
            "stringData"
        ]["BOT_SUBSCRIBER_IDS"]
        == "[]"
    )

    # The judging settings are read by the radar's Job at each run: moving
    # them restarts nothing.
    moved = render_set(
        "a",
        tmp_path / "radar-moved",
        extra={
            "itgraph_yt_radar_window_days": 7,
            "itgraph_yt_radar_max_families": 2,
            "itgraph_yt_radar_threshold": 0.9,
            "itgraph_yt_radar_fallback_threshold": 0.91,
            "itgraph_yt_radar_max_age_hours": 12,
            "itgraph_yt_radar_replay_days": 10,
        },
    )
    assert config(moved)["YOUTUBE_RADAR_THRESHOLD"] == "0.9"
    for name in (
        "itgraph-watch",
        "itgraph-bot",
        "itgraph-metrics",
        "itgraph-mcp",
    ):
        assert template(moved, name) == template(rendered["a"], name), name

    # The subscriber list is in the bot's Secret: a changed one restarts the
    # bot and nothing else.
    listed = render_set(
        "a",
        tmp_path / "radar-listed",
        extra={"itgraph_bot_subscribers": [100000001]},
    )
    assert template(listed, "itgraph-bot") != template(
        rendered["a"], "itgraph-bot"
    )
    for name in ("itgraph-watch", "itgraph-metrics", "itgraph-mcp"):
        assert template(listed, name) == template(rendered["a"], name), name
