# Tasks

Tasks marked **(operator)** reach a server, YouTube or the test environment, and are the operator's. The agent sends no request to YouTube, runs no pass and no CronJob, and points nothing at the production database.

Rules for every task:

- Every task that changes code ends on a green `make validate`. Every task that changes the role also ends on a green `make test-e2e`.
- Migrations are verified on a scratch database whose name ends in `_test`.
- Fixtures are synthetic: fake ids are spelled as obviously fake, and no real channel, video, title or line of a subtitle is used. The subtitle XML under `tests/fixtures/` is written for the tests. Logs name ids only.
- No value from the production database enters a file, an artifact or a commit. Aggregates only.
- The engine is never run in a test: a fake stands behind the one seam task 4.1 makes, and answers only what this change asks of it.

## 1. Schema

- [x] 1.1 One revision creates `yt_raw_subtitles`, `yt_subtitle_reads` and `yt_subtitle_runs` as design.md, Decision 4 describes, with the three enum types of their own, every video key cascading from `yt_raw_videos`, an index on the runs' `started_at`, and `GRANT SELECT` of a run's `started_at`, `finished_at`, `outcome` and `resumed_at` to the exporter's role. Verify: a scratch `_test` database goes up and back down cleanly and no type is left behind; `tests/test_schema_names.py` passes, the revision and the models naming the same things.
- [x] 1.2 The models of the three tables. Verify: the reader-role test selects from each; `tests/test_metrics_role.py` has the exporter read the four columns of a run and get a permission error on `videos_due`, `requests`, `bytes`, `error` and on every column of the other two; the test that removes a video finds its subtitle row and its reading gone with it.

## 2. Settings

- [x] 2.1 `config.py` gains `youtube_subtitles_first_age_hours` (48), `youtube_subtitles_second_age_days` (28), `youtube_subtitles_daily_videos` (0), `youtube_subtitles_run_videos` (150), `youtube_subtitles_monthly_gigabytes` (250), `youtube_subtitles_gap_seconds` (3.0) and `youtube_subtitles_backfill_enabled` (off), each bound on its declaration, and a validator that the second age lies past the first. Verify: `tests/test_config.py` covers every bound and the pair; settings load with the proxy's settings and no Telegram credentials, as a workload that holds only the first would.

## 3. Dependencies and the image

- [x] 3.1 `uv add yt-dlp` with no extra, and `uv add "httpx[socks]"`. Verify: `uv.lock` names the engine's resolved version and `socksio`; `make validate` green with nothing else changed.
- [x] 3.2 The image's own check grows: in the environment CI builds, `yt_dlp` and `socksio` import, and the engine turns a `socks5h://` address into SOCKS options without a network. Verify: the image builds on a push to master; the check fails if the extra of 3.1 is taken out.

## 4. The engine's seam

- [x] 4.1 `yt/subtitles.py` is the one place the engine is built, with the parameters of Decision 3, behind a function the tests replace; `extract` returns the tracks a video has — language, by hand or generated, the address — or raises one of 4.2's errors. Verify: unit tests over a fake engine read the parameters it was given: every retry count zero, `player_skip` with `js`, `skip` with `hls`, `dash` and `translated_subs`, neither write flag, no cache directory, the gap, and the proxy as `socks5h://` built from the settings.
- [x] 4.2 What the engine raises is classified as Decision 6 says: an expected error carrying YouTube's bot phrase, or the engine's own "likely being blocked", is a bot check; a 429 or a 403 is one whatever its text; a transport error, or an error raised unmarked, is a failure; any other expected error is a refusal with its reason. Verify: tests over synthetic exceptions, one per row of the table, and one that a 429 wrapped as an expected error is still a bot check.
- [x] 4.3 The track is chosen as Decision 3 says, and one whose address carries `exp=xpe` or `exp=xpv` is passed over as needing a token. Verify: a table test for a track by hand and a generated one in one language, a generated one with translations, tracks by hand alone, and a token-flagged address.
- [x] 4.4 The track is fetched by httpx through the same proxy, `fmt` and `xosf` dropped, and its XML parsed into lines of `start`, `duration` and `text`, empty ones dropped. A 403 or a 429 is a bot check, anything else a failure. Verify: tests over `httpx.MockTransport` and a synthetic XML fixture under `tests/fixtures/`, covering an entity, an empty line and a body that is not XML; the mock sees `socks5h` and the stripped query.
- [x] 4.5 Bytes are counted where the engine reads (Decision 8) and by the track's client; the pass fails closed before its first request where the attribute it wraps is missing. Verify: a test drives the wrapper over a fake response; a test with a fake engine that lacks the attribute raises before any request.
- [x] 4.6 The engine's logger passes warnings and nothing below, and the pass's log line is the one of Decision 10. Verify: a test runs the pass with a fake engine that emits the proxy password in a debug line, a warning and an error, and finds the password in none of what was captured.

## 5. The database side and the pass

- [x] 5.1 `db/yt_subtitles.py`: the due list of Decision 5 — ages from `actualEndTime` where the payload has one, a broadcast without an end never due, the backfill's switch, the order — and the allowance, `min(run videos, daily ceiling less those of the last 24 hours)`, with the budget checked before each video. Verify: tests on the test database with synthetic videos for every scenario of "A New Video Is Read At Its First Age", "A Video Is Checked At Its Second Age", "The Backfill Is Off Until Switched On", "Due Videos Are Read Longest First", "A Video That Failed Is Read After The Others" and "A Broadcast That Has Not Ended Is Not Due".
- [x] 5.2 The writers: a track stored, or replaced only by a better one or where there was none; a reading recorded, both stages at once at or past the second age; a refusal with its reason; a failure counted with `last_attempt_at`; a run recorded; the open halt read; a resume; a skip; a reading taken back. Verify: tests for each, and that a run halted and not resumed makes a later run record itself as halted without touching the engine.
- [x] 5.3 `run_subtitles`: the open halt first, then the videos one at a time, each committed before the next, the allowance re-read before each, the gap between requests, three refusals in a row ending the run with their readings taken back, `--limit`. Verify: tests with the fake engine for every scenario of "Nothing Paces The Pass But Itself", "A Daily Ceiling Of Videos", "A Monthly Budget Of Traffic", "One Bot Check Ends Collection Until A Person Resumes It", "A Failure That Is Not YouTube's Answer", "Refusals Are Recorded, Not Retried", "Each Run Is Recorded" and "A Run By Hand Is Bounded And Reports"; and `itgraph yt quota` reports the same units before and after a run.

## 6. The command

- [x] 6.1 `itgraph yt subtitles` in `cli.py`: with no argument it runs the pass; `--limit`, `--resume` and `--skip` as the specs say; given a link or a video id it prints the stored track — language, kind, time read, then each line with its start as minutes and seconds — and says why where nothing is stored. Verify: tests print a synthetic track by link and by id with the engine's seam never called, say so for a video never read, one with none and one unplayable, and run the pass, the resume and the skip; with no proxy configured the command exits non-zero naming the setting, before any request.

## 7. The series

- [x] 7.1 `itgraph_youtube_subtitles_last_run_timestamp_seconds{outcome}` and `itgraph_youtube_subtitles_halted` in `metrics/series.py`, from the runs' moments and outcome alone. Verify: `tests/test_metrics.py` covers each subtitles scenario of `collection-monitoring`: runs by outcome, halted, resumed, none.

## 8. The role

- [x] 8.1 The inputs in `meta/argument_specs.yml`, `defaults/main.yml` and `vars/main.yml` — the second outbound and password, the three defaults, the switch and the schedule, the Secret `itgraph-youtube-exit` and the label `itgraph/youtube` — and the checks in `tasks/inputs.yml`: the second password's form, and the second outbound `blackhole` exactly where the environment does not collect. Verify: `tests/test_deploy_role_run.py` has the wrong second outbound each way fail before changing anything, naming the input and printing neither value; `make ansible-lint` green.
- [x] 8.2 The second proxy: `templates/proxy.yaml.j2` renders both proxies from a list, `tasks/render.yml` streams and checksums the second, `tasks/deploy.yml` applies and follows it where a key is configured, the lists of Deployments name it only there, and `__itgraph_retired_youtube` deletes it, its Service and its two Secrets by name. Verify: `tests/test_deploy_role.py` — with a key the Deployment, the Service and the two Secrets are rendered and each proxy's configuration names exactly one outbound and no `routing`; without a key none is; the collector's Secret still holds `PROXY_*` beside the Telegram credentials, and the collector's pod spec is unchanged.
- [x] 8.3 Two network policies open the second proxy to `itgraph/youtube` alone. Verify: the label table of `tests/test_deploy_role.py` gains `itgraph-yt-subtitles` with the database and the youtube label, `itgraph-proxy-youtube` with the internet, and `console-subtitles` with the database and the youtube label; a test reads the two policies and finds the second proxy's ingress from `itgraph/youtube` and its egress to the internet.
- [x] 8.4 The CronJob `itgraph-yt-subtitles`: hourly at seven past, deadlines 1800 and 3300, the configuration, the database's Secret and `itgraph-youtube-exit`, rendered only where a key is. Verify: `SCHEDULES` and the secrets table of `tests/test_deploy_role.py` gain it, and the test that each job holds only its secrets finds no YouTube key and no Telegram credential in it.
- [x] 8.5 `tasks/exit_check.yml` reads the direct address once and then each proxy that exists; the console ConfigMap gains the `subtitles` variant; `scripts/on-host.sh` takes `--subtitles`. Verify: the role tests render the variant with the database and the youtube label and `itgraph-youtube-exit` alone; `tests/test_on_host.py` covers the flag; `make test-e2e` green.
- [x] 8.6 `deploy/ansible/e2e.sh` checks that, without a key, there is no `itgraph-proxy-youtube`, no `itgraph-yt-subtitles` and no `itgraph-youtube-exit`. Verify: `make test-e2e` green, and fails if the gate on the key is removed.

## 9. Documents

- [x] 9.1 `src/itgraph/README.md`: the Proxy section's table gains `yt subtitles` through the second proxy, its paragraph says why there are two and names the Data API where it said YouTube, the YouTube section's "no proxy here" is corrected, and a Subtitles section says what is read, when, how it is stopped and resumed. Verify: every command and setting it names exists; `make validate` green.
- [x] 9.2 `docs/PLAN.md`: the paragraph that says YouTube is reached direct gains the subtitles' exception, with what the probes measured. Verify: it names the change and no provider.
- [x] 9.3 `docs/privacy.html`: the subtitles in the list of what is read, the sentence about the API key corrected, and the retention paragraph's word on a track. Verify: the page's existing test passes; every sentence is checked against the code and the specs, and where they disagree the task stops and asks.
- [x] 9.4 `deploy/runbook.md`: the inputs, the first run by hand, the resume and the skip, where the ceiling is raised and the backfill switched on, and that a bump of the engine runs the by-hand check again. Verify: each command it names exists.
- [x] 9.5 `.env.example`, where it lists settings of their kind. Verify: the names match `config.py`.

## 10. Integration and hand-over

- [x] 10.1 `deploy/runbook.md` names what the server's repository needs: the vaulted outbound and password, the inventory's inputs with the ceiling at 0, the pin, a panel of runs by outcome, and two alert rules — `itgraph_youtube_subtitles_halted` at 1 for five minutes, and no complete subtitles run for three hours where the job is scheduled. Verify: a reader of the runbook can do each without this design.
- [x] 10.2 `make validate` and `make test-e2e` are green with everything above.
- [x] 10.3 **(operator)** In the server's repository: the vault, the production inventory with `itgraph_subtitles_daily_videos: 0`, the example inventory, the pin at the tag.
- [x] 10.4 **(operator)** Deploy to the test environment, then to production: the migration's dump, the exit check passing on the second proxy, the job recording complete empty runs, and the collector's proxy not restarted. Verify: the deploy's own checks pass; its report names only the second proxy as restarted.
- [x] 10.5 **(operator)** The first run by hand, `scripts/on-host.sh --subtitles yt subtitles --limit 3`: read the requests and bytes a video cost, the stored tracks by id, the two series. Verify: no bot check, the tracks are whole, and Open Questions 1 and 3 are answered with numbers.
- [x] 10.6 **(operator)** The ceiling at 500 for the first days — read the refusals, the failures, the bytes a video and the size on disk — then at 3,000, then the backfill switched on. Verify: the counts rise by no more than the ceilings, `itgraph_youtube_subtitles_halted` stays 0, and the short videos' yield is read before any minimum length is proposed.

## Workflow follow-up

- A release is tagged once 10.2 is green, and the operator deploys it, the test environment first (`deploy/runbook.md`).
- Archive this change after the project's review requirements are satisfied.
