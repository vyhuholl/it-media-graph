# text-embeddings Specification

## Purpose
Semantic vectors over the texts the project already collects — Telegram post texts, YouTube titles with descriptions, a video's summary of its subtitles and the Russian text beside it where one is stored, and the subtitles of a video as chunks — so a text can be found by what it is about, and the semantic clustering can read the same vectors.

## Requirements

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

### Requirement: Embed Once, Re-embed On Change

The system SHALL embed a Telegram text once: the raw layer keeps the first fetch of a message, so nothing changes under the embedding. A YouTube embedding SHALL carry a hash of the text it was made from, and a refresh that changes the video's title or description SHALL re-embed it; an unchanged text MUST NOT be re-embedded.

#### Scenario: An edit after the first fetch

- **GIVEN** a Telegram message that was edited after the collector stored it
- **WHEN** the embedding job runs
- **THEN** the embedding keeps the text of the first fetch, as the raw layer does

#### Scenario: A description changes on refresh

- **GIVEN** an embedded video whose refreshed payload carries a different description
- **WHEN** the embedding job runs
- **THEN** the video is re-embedded from the new text, still one embedding per video

#### Scenario: An unchanged text is left alone

- **GIVEN** an embedded video refreshed with the same title and description
- **WHEN** the embedding job runs
- **THEN** the video is not re-embedded

### Requirement: Long Texts Are Embedded From The Head

A Telegram text, or a YouTube title with description, longer than the model's input window SHALL be embedded from the head, its tail discarded, so one text yields exactly one vector. A subtitle track SHALL NOT be embedded that way: it is embedded whole, as chunks.

#### Scenario: A post longer than the window

- **GIVEN** a Telegram post whose text is longer than the model's input window
- **WHEN** it is embedded
- **THEN** one vector is made, from the beginning of the text

#### Scenario: A long description

- **GIVEN** a video whose joined title and description exceed the model's input window
- **WHEN** it is embedded
- **THEN** one vector is made, from the beginning of the joined text

### Requirement: Every Vector Names Its Model

Each embedding SHALL name the model that produced it. A row whose model is not the configured one SHALL be treated as stale and re-embedded, and search SHALL rank only vectors made by the model it embeds the query with.

#### Scenario: The configured model changes

- **GIVEN** embeddings made by one model, and a configuration that names another
- **WHEN** the embedding job runs
- **THEN** the texts are re-embedded under the new model's name

#### Scenario: Search ignores a foreign model

- **GIVEN** vectors made by two different models in the tables
- **WHEN** a search runs
- **THEN** only vectors made by the query's model are ranked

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
- **THEN** every result is a video, found by its title and description, by its summary, by the Russian text beside its summary or by a chunk of its subtitles

### Requirement: A Video's Subtitles Are Embedded As Chunks

A video's subtitles SHALL be embedded from one track: its English track where one is stored, otherwise its Russian one. The track SHALL be cut into chunks that each fit the model's input window, in order, so that every line of the track is in exactly one chunk and nothing is discarded. A line too long for one window SHALL be split between words.

#### Scenario: A video with both tracks

- **GIVEN** a video with an English track and a Russian one stored
- **WHEN** its subtitles are embedded
- **THEN** the chunks are made from the English track alone

#### Scenario: A video with Russian alone

- **GIVEN** a video with a Russian track and no English one
- **WHEN** its subtitles are embedded
- **THEN** the chunks are made from the Russian track

#### Scenario: A track longer than the window

- **GIVEN** a track three windows long
- **WHEN** its subtitles are embedded
- **THEN** it yields at least three chunks, every chunk fits the window, and every line of the track is in one of them

#### Scenario: A line longer than the window

- **GIVEN** a track whose one line is longer than the window
- **WHEN** its subtitles are embedded
- **THEN** its words are split in order over as many chunks as they need, and none is lost

#### Scenario: A track with nothing to say

- **GIVEN** a stored track with no lines, or with none that carry text
- **WHEN** the embedding job runs
- **THEN** no chunk is made for it
- **AND** it is not chunked again while it stays as it is

### Requirement: A Cut Falls Between Lines, At A Pause Where There Is One

A chunk SHALL end between two lines, never inside one. Where the next line would not fit, the chunk SHALL end before it; where a pause — a longer interval between two lines' starts than the track's lines usually have — falls among the last lines of the chunk, the chunk SHALL end at that pause instead.

#### Scenario: No pause near the end

- **GIVEN** lines of one length and no pause between them, more of them than one window holds
- **WHEN** the track is chunked
- **THEN** the first chunk holds every line that fits the window and no more
- **AND** the second begins with the first line that did not fit

#### Scenario: A pause near the end

- **GIVEN** the same lines, with a pause between two lines near where the first chunk must end
- **WHEN** the track is chunked
- **THEN** the first chunk ends at the pause

### Requirement: A Video Is Chunked Again When Its Track Changes

A video's subtitle embedding SHALL name the track its chunks were made from — its language and the time it was read — and the model that made them. A track replaced by a better one, the arrival of the video's English track, or another configured model SHALL chunk the video again, whole. While its track stays as it is, a video's chunks MUST NOT be made again.

#### Scenario: A better track replaces the stored one

- **GIVEN** a video chunked from a generated track, and a reading that stores a track written by hand in its place
- **WHEN** the embedding job runs
- **THEN** the video's chunks are made again from the track written by hand, and none of the old chunks remains

#### Scenario: The English track arrives

- **GIVEN** a video chunked from its Russian track, and a later reading that stores its English track
- **WHEN** the embedding job runs
- **THEN** its chunks are made again from the English track, and no chunk of the Russian track remains

#### Scenario: An unchanged track is left alone

- **GIVEN** a video whose track was not replaced by its second reading
- **WHEN** the embedding job runs
- **THEN** its chunks are not made again

#### Scenario: The configured model changes

- **GIVEN** chunks made by one model, and a configuration that names another
- **WHEN** the embedding job runs
- **THEN** the video is chunked again under the new model's name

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

### Requirement: A Search Takes The Days To Search Within

`itgraph search` SHALL take the days its texts are published within — the last few, or a first day and a last day, either of them optional — and rank only the texts published within them. Given no days it SHALL rank every text. A text's day SHALL be that of its post or of its video's publication, by whichever of the video's vectors it is found.

#### Scenario: The last few days

- **GIVEN** posts published today, yesterday and the day before, by UTC date
- **WHEN** a query is searched with `--days 1`
- **THEN** today's and yesterday's are ranked and the day before's is not

#### Scenario: Today alone

- **GIVEN** posts published today and yesterday
- **WHEN** a query is searched with `--days 0`
- **THEN** today's are ranked and yesterday's are not

#### Scenario: A first day

- **GIVEN** texts published before a day and from that day on
- **WHEN** a query is searched with `--start` set to that day
- **THEN** the texts published from that day on are ranked and none published before it

#### Scenario: A last day

- **GIVEN** texts published up to a day and after it
- **WHEN** a query is searched with `--end` set to that day
- **THEN** the texts published up to and on that day are ranked and none after it

#### Scenario: A first and a last day

- **GIVEN** texts published before, within and after two consecutive days
- **WHEN** a query is searched with `--start` set to the first of them and `--end` to the last
- **THEN** the texts published within the two are ranked, those of the first and of the last among them, and none outside them

#### Scenario: A video outside the days

- **GIVEN** a video published outside the days, whose title and description, summary and a chunk of its subtitles would each rank above the last place printed
- **WHEN** YouTube is searched within the days
- **THEN** the video is not listed

#### Scenario: Nothing published in the days

- **GIVEN** no embedded text published within the days
- **WHEN** a query is searched within them
- **THEN** the command says which days hold nothing and exits cleanly

### Requirement: A Day Is UTC's

A day SHALL be UTC's, which is the date a result prints. The last few days SHALL count back from today by the UTC date, wherever the command runs.

#### Scenario: Today by the UTC date

- **GIVEN** posts published at 23:30 UTC on one day and at 00:30 UTC on the next
- **WHEN** a query is searched with `--days 0` at 01:00 UTC on the next day
- **THEN** the later is ranked and the earlier is not

#### Scenario: A day's edges

- **GIVEN** texts published in the last second before a day, in its first, in its last and in the first second after it
- **WHEN** a query is searched with that day as both its first and its last
- **THEN** the texts published within the day are ranked and those published outside it are not

### Requirement: A Day Is Given As A Date Or As A Moment

A day SHALL be given as a date or as a moment, ISO 8601, and a moment SHALL be taken as the day it falls in: a first day from its first moment and a last day to its last. A moment that names no zone of its own SHALL be UTC's.

#### Scenario: A moment near midnight in another zone

- **GIVEN** texts published on 2026-11-12 and on 2026-11-13, UTC
- **WHEN** a query is searched with `--end 2026-11-13T01:00:00+03:00`
- **THEN** the texts of 2026-11-12 are ranked and those of 2026-11-13 are not

#### Scenario: A moment naming no zone

- **GIVEN** texts published on 2026-11-12 and on 2026-11-13, UTC
- **WHEN** a query is searched with `--start 2026-11-13T01:00:00`
- **THEN** the texts of 2026-11-13 are ranked and those of 2026-11-12 are not

### Requirement: An Impossible Range Is Refused

Before anything is ranked, `itgraph search` SHALL refuse a range that cannot be searched — the last few days given with a first or a last day, a count of days that is negative, a last day before the first, a day that is neither a date nor a moment — and each refusal SHALL name what is wrong.

#### Scenario: Both forms

- **WHEN** a query is searched with `--days` and with `--start` or `--end`
- **THEN** the command exits with an error naming the options and ranks nothing

#### Scenario: A negative count

- **WHEN** a query is searched with `--days -1`
- **THEN** the command exits with an error naming the option and its value and ranks nothing

#### Scenario: A last day before the first

- **WHEN** a query is searched with `--start 2026-11-05` and `--end 2026-11-01`
- **THEN** the command exits with an error naming both days and ranks nothing

#### Scenario: Neither a date nor a moment

- **WHEN** a query is searched with `--start 13.11.2026`
- **THEN** the command exits with an error naming the option and its value and ranks nothing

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

### Requirement: A Search Takes The Channels' Language

`itgraph search` SHALL take the language of the channels to look in — English, Russian or every channel's — and given one rank only the texts of the channels of that language: a post by its channel's language, a video by its channel's, by whichever of the video's vectors it is found. Given `all` or nothing it SHALL rank every text. The language SHALL go with the sources and the days.

#### Scenario: English channels alone

- **GIVEN** posts of Telegram channels labelled `en` and of ones labelled `ru` that would each rank, and videos of YouTube channels labelled `en` and `ru` that would each rank
- **WHEN** a query is searched with `--lang en`
- **THEN** the posts of the `en` channels and the videos of the `en` channels are ranked, and none of the others

#### Scenario: Russian channels alone

- **GIVEN** posts of Telegram channels labelled `en` and of ones labelled `ru` that would each rank, and videos of YouTube channels labelled `en` and `ru` that would each rank
- **WHEN** a query is searched with `--lang ru`
- **THEN** the posts of the `ru` channels and the videos of the `ru` channels are ranked, and none of the others

#### Scenario: A video outside the language

- **GIVEN** a video of a channel labelled `other`, whose title and description, summary, Russian text and a chunk of its subtitles would each rank above the last place printed
- **WHEN** YouTube is searched with `--lang en`
- **THEN** the video is not listed

#### Scenario: A channel of no language

- **GIVEN** a video of a YouTube channel with no label, and a post of a Telegram channel with none, each with a vector that would rank
- **WHEN** a query is searched with `--lang en`, and with `--lang ru`
- **THEN** neither is ranked

#### Scenario: One source

- **GIVEN** posts of Telegram channels labelled `en` and videos of YouTube channels labelled `en` that would each rank
- **WHEN** a query is searched with `--lang en` and Telegram as its source
- **THEN** the posts are ranked, and no video is

#### Scenario: With the days

- **GIVEN** posts of channels labelled `en` published today and eight days ago, and posts of channels labelled `ru` published today
- **WHEN** a query is searched with `--lang en --days 7`
- **THEN** the `en` channels' posts of the eight days are ranked, and neither their older posts nor the `ru` channels' are

#### Scenario: Nothing in the language

- **GIVEN** no embedded text of a channel of a language, beside embedded texts of channels of the other
- **WHEN** a query is searched with the language
- **THEN** the command says that nothing is embedded in it and exits cleanly

#### Scenario: Nothing in the language within the days

- **GIVEN** posts of channels labelled `en` published nine days ago, and none since
- **WHEN** a query is searched with `--lang en --days 7`
- **THEN** the command says that nothing is embedded in English within the days and exits cleanly

#### Scenario: Every channel's

- **GIVEN** texts of channels of every language that would rank
- **WHEN** a query is searched with `--lang all`, and one without `--lang`
- **THEN** every text is ranked, as it was before this change

### Requirement: The Embedding Job Labels The Channels

At the start of each run, before anything is embedded, `itgraph embed` SHALL work out every Telegram channel's language from its stored texts, as the channel inventory says — a run with nothing to embed as much as any other. `embed --fetch` SHALL NOT set a language.

#### Scenario: A channel's texts have arrived

- **GIVEN** a channel with no language whose texts were collected since the last run, beside channels labelled by the last run
- **WHEN** the embedding job runs
- **THEN** the channel has the language its texts give it, and each of the others has what its texts give it now

#### Scenario: Nothing to embed

- **GIVEN** nothing due to be embedded
- **WHEN** the embedding job runs
- **THEN** every channel's language is worked out all the same, and no vector is written

#### Scenario: One video by hand

- **GIVEN** a channel whose stored texts would give it another language than it has
- **WHEN** `embed --fetch` runs
- **THEN** the channel's language is as it was

### Requirement: A Re-embed Puts The Texts Before The Tracks

Where a run finds more due than its selections cover in one pass, the posts, the videos' texts and the summaries SHALL be embedded before a subtitle track is chunked, and the tracks due SHALL be taken newest-read first. A night's increment SHALL be embedded whole, as before.

#### Scenario: Another model configured

- **GIVEN** every vector made by another model
- **WHEN** the embedding job runs
- **THEN** the posts, the videos' texts and the summaries are embedded first, and the first track is chunked only once none of them is due

#### Scenario: The newest track first

- **GIVEN** tracks read three months ago and one read an hour ago, all due
- **WHEN** the job takes the tracks to chunk
- **THEN** the hour-old one is among them

#### Scenario: A track due while the run is among the tracks

- **GIVEN** a run among the tracks, and a track read while it runs
- **WHEN** the next tracks are taken
- **THEN** the new one goes before the tracks read earlier

#### Scenario: A night's increment

- **GIVEN** the day's posts, videos and summaries, and the day's tracks
- **WHEN** the job runs
- **THEN** all of them are embedded, as before
