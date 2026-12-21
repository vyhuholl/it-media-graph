# Spec Delta

## MODIFIED Requirements

### Requirement: Semantic Search

`itgraph search` SHALL embed the query with the configured model, rank Telegram and YouTube texts together by cosine similarity to it, and print the top results with each text's channel, date and a link to the post or video. It SHALL take the sources to search — Telegram, YouTube or both — and search both unless it is given them. It SHALL reach nothing beyond the database.

#### Scenario: A query over both platforms

- **WHEN** a query is searched
- **THEN** Telegram posts and YouTube videos are ranked together, each result carrying its channel, date and link

#### Scenario: Found by meaning, not by words

- **GIVEN** a post about the query's subject that shares no word with the query
- **WHEN** the query is searched
- **THEN** the post is among the ranked results

#### Scenario: Nothing to search yet

- **GIVEN** a database with no embeddings
- **WHEN** a query is searched
- **THEN** the command says there is nothing to search and exits cleanly

#### Scenario: Telegram alone

- **WHEN** a query is searched with Telegram as its source
- **THEN** every result is a Telegram post

#### Scenario: YouTube alone

- **WHEN** a query is searched with YouTube as its source
- **THEN** every result is a video, found by its title and description, by its summary, by the Russian text beside its summary or by a chunk of its subtitles

### Requirement: A Video Is Listed Once

`itgraph search` SHALL list a video at most once, by its best vector: the one made from its title and description, the one made from its summary, the one made from the Russian text beside it, or the best of its chunks. A result found by a chunk SHALL carry the chunk's time in the video, and its link SHALL open the video at that time.

#### Scenario: Found in its subtitles

- **GIVEN** a video whose title and description rank below the last place printed, and one of whose chunks ranks above it
- **WHEN** YouTube is searched
- **THEN** the video is listed once, with the chunk's time and a link that opens the video at it

#### Scenario: Found by its summary

- **GIVEN** a video whose title, description and every chunk rank below the last place printed, and whose summary ranks above it
- **WHEN** YouTube is searched
- **THEN** the video is listed once, with its title, a link to the video and no time

#### Scenario: Found by its Russian text

- **GIVEN** a video whose title, description, summary and every chunk rank below the last place printed, and whose Russian text ranks above it
- **WHEN** YouTube is searched
- **THEN** the video is listed once, with its title, a link to the video and no time

#### Scenario: Found twice

- **GIVEN** a video whose title and description and one of its chunks both rank
- **WHEN** YouTube is searched
- **THEN** it is listed once, by whichever ranks higher

#### Scenario: Found three times

- **GIVEN** a video whose title and description, its summary and one of its chunks all rank
- **WHEN** YouTube is searched
- **THEN** it is listed once, by whichever of the three ranks highest

#### Scenario: Found four times

- **GIVEN** a video whose title and description, its summary, its Russian text and one of its chunks all rank
- **WHEN** YouTube is searched
- **THEN** it is listed once, by whichever of the four ranks highest

#### Scenario: Found by its title alone

- **GIVEN** a video with no subtitle track whose title and description rank
- **WHEN** YouTube is searched
- **THEN** it is listed with a link to the video and no time

### Requirement: Single-Video Embedding With Fetch

`itgraph embed --fetch <url|id>` SHALL verify the video exists in `yt_raw_videos` and embed only that single video's missing or stale vectors — title with description, the vectors of its stored summary, and stored subtitle chunks — without scanning other corpus items or downloading weights at runtime.

#### Scenario: Embed only the targeted video

- **GIVEN** an unembedded Telegram post, an unembedded second video, and a target stored video with a summary, a Russian text beside it and a subtitle track
- **WHEN** `itgraph embed --fetch <url|id>` runs
- **THEN** the target video gets its title+description vector, a vector of its summary and one of the Russian text beside it, and its subtitle chunk vectors
- **AND** the other post and second video remain unembedded

#### Scenario: Already up to date

- **GIVEN** a stored video whose title+description, summary (its text and the Russian text beside it), and subtitle chunks are already embedded under the configured model and hashes
- **WHEN** `itgraph embed --fetch <id>` runs
- **THEN** nothing is re-embedded and the command exits cleanly reporting zero updates

#### Scenario: Unknown video rejected

- **GIVEN** a video id absent from `yt_raw_videos`
- **WHEN** `itgraph embed --fetch <id>` runs
- **THEN** the command exits non-zero before running embeddings

### Requirement: Vectors On Demand For A Check

The system SHALL make, under the configured model, a stored video's vector of its title with description and of its summary — of the Russian text beside it too where one is stored — without the chunks of its track, and the missing or stale vectors of the texts of given channels published since a moment. Each SHALL be written as the embedding job writes it, so that the job then finds nothing due for it. Nothing SHALL be made for a video that is not stored.

#### Scenario: A video without its chunks

- **GIVEN** a stored video with a summary, a Russian text beside it, a track of three hundred chunks, and no vector of any
- **WHEN** the video's vectors are asked for without its chunks
- **THEN** the vector of its title with description and the vectors of its summary and of its Russian text are written
- **AND** no chunk is embedded and no row of chunks is made

#### Scenario: The recent texts of given channels

- **GIVEN** two channels, one hundred of whose texts were published in the last day, forty without a vector, and forty other texts without one
- **WHEN** the missing vectors of the two channels' texts published since a day ago are asked for
- **THEN** the forty are embedded and written
- **AND** the forty others are not

#### Scenario: The job finds nothing due

- **GIVEN** the vectors made on demand
- **WHEN** the embedding job runs
- **THEN** it embeds nothing of them again

#### Scenario: An unknown video

- **GIVEN** a video id absent from `yt_raw_videos`
- **WHEN** its vectors are asked for
- **THEN** the call is refused before the model is asked for anything

## ADDED Requirements

### Requirement: The Russian Text Beside A Summary Is Embedded

The Russian text stored beside a summary SHALL be embedded as one vector, beside the vectors of the video's title and description, of its summary and of its chunks, and only where such a text is stored. A summary made again SHALL take the vector of the Russian text with it.

#### Scenario: A video with a summary and its Russian text

- **GIVEN** a video with a stored summary and a Russian text stored beside it
- **WHEN** the embedding job runs
- **THEN** the summary is embedded as one vector, and the Russian text as another

#### Scenario: No Russian text stored

- **GIVEN** a video with a stored summary and no Russian text beside it
- **WHEN** the embedding job runs
- **THEN** the summary is embedded as one vector, and no second vector is made for it

#### Scenario: Made again

- **GIVEN** a video whose stored summary has a Russian text beside it, both with their vectors, and whose summary is then made again
- **WHEN** the embedding job runs
- **THEN** the new summary is embedded with the new Russian text beside it, and no vector of the replaced texts remains

### Requirement: A Summary Is Embedded Whole

A summary SHALL be due when its vectors are of another model, when the vector of its text is missing, or when a Russian text is stored beside it and has no vector. A due summary SHALL be embedded whole: every text it holds, in one write, under one model key and one moment. A summary with a vector for every text it holds MUST NOT be embedded again.

#### Scenario: Only the Russian text has no vector

- **GIVEN** a summary with a vector of its text, a Russian text beside it and no vector of that text
- **WHEN** the embedding job runs
- **THEN** both texts are embedded in one write, under one model key and one moment

#### Scenario: Both embedded

- **GIVEN** a summary with a vector of its text and of the Russian text beside it, made by the configured model
- **WHEN** the embedding job runs
- **THEN** the summary is not embedded again

#### Scenario: Both of another model

- **GIVEN** a summary with vectors of both its texts made by another model
- **WHEN** the embedding job runs
- **THEN** both texts are embedded again under the configured model's name
