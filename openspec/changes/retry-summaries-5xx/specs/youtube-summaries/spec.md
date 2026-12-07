# Spec Delta

## MODIFIED Requirements

### Requirement: A Summary Is Prose In The Track's Language

A stored summary SHALL be the model's answer as it was given, trimmed of the whitespace around it: connected prose of a few sentences, in the language of the track it was made from. The request SHALL name that language and ask for at most `youtube_summaries_max_words` words, 120 by default, and for no list, no heading and no preamble. The model may run past it and is stored as it came; an answer that is empty, cut off by its length, or longer than three times the limit SHALL NOT be stored.

#### Scenario: What the request asks

- **WHEN** a video's English track is sent
- **THEN** the request asks for a summary in English of at most 120 words, in connected sentences

#### Scenario: A Russian track

- **WHEN** a video's Russian track is sent
- **THEN** the request asks for the summary in Russian

#### Scenario: An answer far past the limit

- **GIVEN** an answer of 400 words
- **WHEN** it arrives
- **THEN** it is not stored, and the video is refused with the answer's length as the reason

#### Scenario: An answer cut off

- **GIVEN** an answer the model stopped writing at its limit of tokens
- **WHEN** it arrives
- **THEN** it is not stored, and the video is refused

### Requirement: Nothing Paces The Pass But Itself

The pass SHALL ask for one video at a time, never two requests at once, and SHALL wait `youtube_summaries_gap_seconds`, 1 by default, between the end of one request and the start of the next. Of a video it SHALL make one request, and more only after an overload or an answer of 5xx.

#### Scenario: Two videos due

- **GIVEN** two videos due
- **WHEN** a run summarizes them
- **THEN** the second request begins no earlier than the gap that follows the end of the first

#### Scenario: What a video costs

- **WHEN** a video is summarized
- **THEN** one request is made, and the tokens the answer names are counted

#### Scenario: A video asked again

- **GIVEN** a video whose first request is answered 429 with the code `1305`, and whose second is answered 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on
- **AND** two requests were made for it, twenty seconds apart

#### Scenario: A video asked again after a 5xx

- **GIVEN** a video whose first request is answered 500, and whose second is answered 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on
- **AND** two requests were made for it, twenty seconds apart

### Requirement: A Failure Ends The Run And Leaves The Video Due

An answer of 5xx SHALL first be asked again, up to `youtube_summaries_failure_retries` times, 2 by default, `youtube_summaries_overload_seconds` apart. A timeout, a connection that fails, and a 5xx once its asking-again is spent SHALL end the run as failed, leave the video due and count the failure against it. Nothing SHALL be marked by it beyond that count. Whatever ends a run on a video, its error SHALL name the video.

#### Scenario: A timeout

- **GIVEN** two videos summarized in a run
- **AND** a third whose request times out
- **WHEN** the run ends
- **THEN** the first two keep their summaries, the third is still due with one failure, and the error names the third
- **AND** the third was asked for once

#### Scenario: A provider's 500

- **GIVEN** a request answered 500 at every asking
- **WHEN** the asking-again is spent
- **THEN** the run ends as failed, and the video is due still
- **AND** its record counts three requests

#### Scenario: A 500 that clears

- **GIVEN** a video whose request is answered 500, and its second, twenty seconds later, 200
- **WHEN** the second answer arrives
- **THEN** the video is summarized, and the run reads on
- **AND** no failure is counted against it
