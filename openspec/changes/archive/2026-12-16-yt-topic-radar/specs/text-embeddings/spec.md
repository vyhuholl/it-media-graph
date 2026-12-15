# Spec Delta

## ADDED Requirements

### Requirement: Vectors On Demand For A Check

The system SHALL make, under the configured model, a stored video's vector of its title with description and of its summary without the chunks of its track, and the missing or stale vectors of the texts of given channels published since a moment. Each SHALL be written as the embedding job writes it, so that the job then finds nothing due for it. Nothing SHALL be made for a video that is not stored.

#### Scenario: A video without its chunks

- **GIVEN** a stored video with a summary, a track of three hundred chunks, and no vector of any
- **WHEN** the video's vectors are asked for without its chunks
- **THEN** the vector of its title with description and the vector of its summary are written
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
