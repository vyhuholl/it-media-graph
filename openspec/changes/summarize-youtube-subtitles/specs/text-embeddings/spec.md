# Spec Delta

## MODIFIED Requirements

### Requirement: What Is Embedded

The system SHALL embed the text of every Telegram message the raw layer holds, the title and description of every YouTube video the raw layer holds, title and description joined into one text, the summary of every video that has one, and the subtitles of every video that has a track, as chunks. A message without text SHALL NOT be embedded. A video without a description SHALL still be embedded from its title alone.

#### Scenario: A post with text

- **GIVEN** a Telegram message whose stored payload carries a non-empty text
- **WHEN** the embedding job runs
- **THEN** the text is embedded

#### Scenario: A media-only message

- **GIVEN** a Telegram message whose stored payload carries no text
- **WHEN** the embedding job runs
- **THEN** no embedding is made for it

#### Scenario: A video without a description

- **GIVEN** a YouTube video whose payload carries a title and an empty description
- **WHEN** the embedding job runs
- **THEN** the title alone is embedded

#### Scenario: A video with subtitles and a description

- **GIVEN** a video with a title, a description and a stored subtitle track
- **WHEN** the embedding job runs
- **THEN** the video keeps one embedding made from its title and description
- **AND** its track gets one embedding a chunk

#### Scenario: A video with a summary

- **GIVEN** a video with a stored summary
- **WHEN** the embedding job runs
- **THEN** the summary is embedded as one vector, beside the video's title and description and its chunks

### Requirement: The Embedding Job

`itgraph embed` SHALL embed texts, video summaries and subtitle chunks whose embedding is missing or stale, and nothing else, in batches; an interrupted run SHALL be continued by the next, without re-embedding what is already done. The job SHALL reach nothing beyond the database: the model travels in the image, and nothing is downloaded at runtime.

#### Scenario: The nightly increment

- **GIVEN** posts and videos collected since the last run, beside rows embedded before
- **WHEN** the embedding job runs
- **THEN** the new texts are embedded and the earlier rows are not touched

#### Scenario: An interrupted backfill resumes

- **GIVEN** a backfill that stopped part way through the corpus
- **WHEN** the job runs again
- **THEN** it continues from where it stopped, embedding only what is still missing

#### Scenario: A burst is spread over runs

- **GIVEN** a day that added thousands of texts in a new seed's history walk
- **WHEN** one run's batches end
- **THEN** the run finishes and the next run's work is what remained

#### Scenario: Nothing beyond the database

- **WHEN** the job's pod is rendered
- **THEN** it holds the configuration and the database's URL and no other secret, and may reach the database and nothing else

#### Scenario: A long track among the day's texts

- **GIVEN** a track due whose chunks take several batches to embed, beside the day's new posts
- **WHEN** the embedding job runs
- **THEN** every chunk of the track is embedded and stored with its video's row, and the posts are embedded too

#### Scenario: A run that dies inside a track

- **GIVEN** a track whose chunks are embedded in several batches
- **WHEN** the run dies after the first of them and before the video is written
- **THEN** no chunk of that video is stored
- **AND** the next run chunks the video from its first line

#### Scenario: Summaries written since the last run

- **GIVEN** summaries written since the embedding job last ran
- **WHEN** the job runs
- **THEN** each is embedded whole, and the summaries embedded before are not touched

#### Scenario: A summary replaced

- **GIVEN** a video summarized again, its new summary stored in place of the old
- **WHEN** the embedding job runs
- **THEN** the new summary is embedded and no vector of the old one remains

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
- **THEN** every result is a video, found by its title and description, by its summary or by a chunk of its subtitles

### Requirement: A Video Is Listed Once

`itgraph search` SHALL list a video at most once, by its best vector: the one made from its title and description, the one made from its summary, or the best of its chunks. A result found by a chunk SHALL carry the chunk's time in the video, and its link SHALL open the video at that time.

#### Scenario: Found in its subtitles

- **GIVEN** a video whose title and description rank below the last place printed, and one of whose chunks ranks above it
- **WHEN** YouTube is searched
- **THEN** the video is listed once, with the chunk's time and a link that opens the video at it

#### Scenario: Found by its summary

- **GIVEN** a video whose title, description and every chunk rank below the last place printed, and whose summary ranks above it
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

#### Scenario: Found by its title alone

- **GIVEN** a video with no subtitle track whose title and description rank
- **WHEN** YouTube is searched
- **THEN** it is listed with a link to the video and no time
