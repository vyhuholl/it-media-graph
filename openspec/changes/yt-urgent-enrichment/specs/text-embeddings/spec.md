# Spec Delta

## ADDED Requirements

### Requirement: Single-Video Embedding With Fetch

`itgraph embed --fetch <url|id>` SHALL verify the video exists in `yt_raw_videos` and embed only that single video's missing or stale vectors — title with description, stored summary vector, and stored subtitle chunks — without scanning other corpus items or downloading weights at runtime.

#### Scenario: Embed only the targeted video

- **GIVEN** an unembedded Telegram post, an unembedded second video, and a target stored video with a summary and subtitle track
- **WHEN** `itgraph embed --fetch <url|id>` runs
- **THEN** the target video gets its title+description vector, summary vector, and subtitle chunk vectors
- **AND** the other post and second video remain unembedded

#### Scenario: Already up to date

- **GIVEN** a stored video whose title+description, summary, and subtitle chunks are already embedded under the configured model and hashes
- **WHEN** `itgraph embed --fetch <id>` runs
- **THEN** nothing is re-embedded and the command exits cleanly reporting zero updates

#### Scenario: Unknown video rejected

- **GIVEN** a video id absent from `yt_raw_videos`
- **WHEN** `itgraph embed --fetch <id>` runs
- **THEN** the command exits non-zero before running embeddings
