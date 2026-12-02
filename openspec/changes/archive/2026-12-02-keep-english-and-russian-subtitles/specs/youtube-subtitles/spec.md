# Spec Delta

## ADDED Requirements

### Requirement: An English Track For Every Video

The system SHALL keep, for every video of a seed channel, one English caption track: the video's own where it speaks English; where YouTube has dubbed it into English, the dub's own captions; where neither, YouTube's translation of the video's own captions into English. Of the video's own, a track written by hand SHALL win over a generated one, and a dub's captions over a translation.

#### Scenario: A track by hand and a generated one

- **GIVEN** a video that speaks English, with a generated track in English and one written by hand in English
- **WHEN** its subtitles are read
- **THEN** the one written by hand is kept

#### Scenario: A video dubbed into other languages

- **GIVEN** a video with generated tracks in Arabic, Bengali and English, and audio tracks whose original is English
- **WHEN** its subtitles are read
- **THEN** its own English track is kept, and neither dub is asked for

#### Scenario: The original's address listed after translations

- **GIVEN** a video that speaks English, whose English entries begin with translations made from its Arabic track and end with the English track's own address
- **WHEN** its subtitles are read
- **THEN** the video's own English track is kept, and not dropped as a translation

#### Scenario: No audio track says which is the original

- **GIVEN** a video with generated tracks in Arabic and English, its audio tracks naming no original, the Arabic track carrying a dub's mark and the English one the original's
- **WHEN** its subtitles are read
- **THEN** the English track is kept

#### Scenario: A Russian video dubbed into English

- **GIVEN** a video whose original audio is Russian, with generated tracks in Russian and English
- **WHEN** its subtitles are read
- **THEN** the English dub's captions are kept, and no translation is asked for

#### Scenario: A Russian video with no dub

- **GIVEN** a video whose original audio is Russian, with a generated track in Russian and no dub
- **WHEN** its subtitles are read
- **THEN** YouTube's translation of the Russian track into English is asked for and kept

#### Scenario: A track in English written by hand

- **GIVEN** a video whose original audio is Russian, with a generated track in Russian and a track written by hand in English
- **WHEN** its subtitles are read
- **THEN** the track written by hand in English is kept, and no translation is asked for

#### Scenario: No generated track

- **GIVEN** a video with a track written by hand in Hebrew and none generated
- **WHEN** its subtitles are read
- **THEN** YouTube's translation of the Hebrew track into English is asked for and kept

#### Scenario: A track that needs a token

- **GIVEN** a video whose only track's address marks a token as required
- **WHEN** its subtitles are read
- **THEN** that track is not asked for, nor a translation of it
- **AND** the video is recorded as having none

#### Scenario: A dub that needs a token

- **GIVEN** a video whose English dub's address marks a token as required and whose Russian track's does not
- **WHEN** its subtitles are read
- **THEN** the dub is not asked for, and the translation of the Russian track is kept

### Requirement: The Russian Original Beside It, Never A Translation

Where a video is Russian — by the language of its channel or that of its original audio — the system SHALL also keep the video's own Russian track, one written by hand over a generated one. A Russian dub or a translation into Russian SHALL NOT be kept: a video that speaks English keeps no Russian track, whatever its channel's language.

#### Scenario: A Russian video

- **GIVEN** a video of a Russian channel whose original audio is Russian, with a generated track in Russian and an English dub
- **WHEN** its subtitles are read
- **THEN** the Russian track is kept beside the English dub's captions

#### Scenario: A track by hand in Russian

- **GIVEN** a Russian video with a generated track in Russian and one written by hand in Russian
- **WHEN** its subtitles are read
- **THEN** the one written by hand is kept

#### Scenario: A Russian video on a channel of another language

- **GIVEN** a video whose channel's language is English and whose original audio is Russian
- **WHEN** its subtitles are read
- **THEN** the Russian track is kept beside the English one

#### Scenario: Russian by the channel's language

- **GIVEN** a video of a Russian channel with generated tracks in Russian and English, neither mark naming the original
- **WHEN** its subtitles are read
- **THEN** the track in the channel's language is taken as the original
- **AND** the Russian track is kept beside the English one

#### Scenario: An English video on a Russian channel

- **GIVEN** a video of a Russian channel whose original audio is English, with a generated track in English and a Russian dub
- **WHEN** its subtitles are read
- **THEN** the video's own English track is kept, and no Russian track is asked for

### Requirement: Nothing In Another Language Is Kept

No caption track in another language SHALL be kept or asked for, however it came to be — written by hand, generated or a dub's.

#### Scenario: A video in Hebrew

- **GIVEN** a video with a track written by hand in Hebrew
- **WHEN** its subtitles are read
- **THEN** only its English translation is kept, and the Hebrew track is not

#### Scenario: A video in Spanish with a dub

- **GIVEN** a video whose original audio is Spanish, with a generated track in Spanish and an English dub
- **WHEN** its subtitles are read
- **THEN** the English dub's captions are kept, and the Spanish track is not

## MODIFIED Requirements

### Requirement: A Track Is Kept As Its Lines

Each line of a stored track SHALL hold its text, its start and its duration. The row SHALL hold which track it is — the English one or the Russian one —, the track's language as YouTube named it, how it came to be — written by hand, generated, an English dub's captions or a translation — and when it was read, and nothing else of what YouTube answered.

#### Scenario: A generated track is stored

- **GIVEN** an answer holding twelve lines
- **WHEN** the track is stored
- **THEN** the row holds twelve lines, each with its text, its start and its duration
- **AND** the row says the language, that the track was generated, and the time of the reading

#### Scenario: A translation is stored

- **GIVEN** an answer to a translation of a Russian track, holding twelve lines
- **WHEN** the track is stored
- **THEN** the row says that it is the English track, that it is a translation, and the time of the reading

#### Scenario: Nothing of the answer beside the lines

- **WHEN** a track is stored
- **THEN** the row holds no address of the track, and nothing of the video's channel or counts

### Requirement: A Video Is Checked At Its Second Age

A video SHALL be read a second time by the first run after it is `youtube_subtitles_second_age_days` old, 28 by default, and never again. That reading SHALL fill a track the rule asks for and the video lacks, and SHALL replace a stored track only with one of a better kind — written by hand over any other, the original's generated over an English dub's captions, a dub's captions over a translation; otherwise the stored track and its time SHALL stay as they were. A reading taken at or past the second age SHALL count for both.

#### Scenario: A track by hand appears

- **GIVEN** a video whose first reading kept a generated track
- **AND** a second reading 28 days after publication that finds one written by hand in the same language
- **WHEN** the second reading is stored
- **THEN** the row holds the track written by hand, and its time is that of the second reading

#### Scenario: The same track again

- **GIVEN** a video that kept a generated track at its first reading
- **AND** a second reading that finds the same generated track and none written by hand
- **WHEN** the second reading is stored
- **THEN** the stored track and its time are as the first reading left them

#### Scenario: The missing track appears

- **GIVEN** a Russian video whose first reading kept its Russian track and found no English
- **AND** a second reading that finds YouTube's translation of the Russian track
- **WHEN** the second reading is stored
- **THEN** the row of the English track is added
- **AND** the Russian row and its time are as the first reading left them

#### Scenario: A dub appears after a translation

- **GIVEN** a Russian video whose first reading kept a translation of its Russian track
- **AND** a second reading that finds the English dub's captions
- **WHEN** the second reading is stored
- **THEN** the English row holds the dub's captions, and its time is that of the second reading

#### Scenario: A worse track is not taken

- **GIVEN** a Russian video whose first reading kept the English dub's captions
- **AND** a second reading that finds no dub and only a translation
- **WHEN** the second reading is stored
- **THEN** the stored English track and its time are as the first reading left them

#### Scenario: Nothing, then a track

- **GIVEN** a video recorded as having none at its first reading
- **AND** a second reading that finds a generated track
- **WHEN** the second reading is stored
- **THEN** the row holds that track

#### Scenario: Nothing both times

- **GIVEN** a video recorded as having none at both readings
- **WHEN** the second is recorded
- **THEN** the video is not asked for again

#### Scenario: A video read late

- **GIVEN** a video 40 days old that was never read
- **WHEN** its subtitles are read
- **THEN** the reading counts for both
- **AND** the video is not asked for again

### Requirement: Nothing Paces The Pass But Itself

The pass SHALL read one video at a time, and SHALL wait `youtube_subtitles_gap_seconds`, 3 by default, between any two requests. Of a video it SHALL ask for nothing a subtitle needs: no player script, no manifest, no format and no track but the English one and, where the video is Russian, the Russian one.

#### Scenario: Two videos due

- **GIVEN** two videos due
- **WHEN** a run reads them
- **THEN** no request for the second begins before the gap that follows the last request for the first

#### Scenario: What a video costs

- **WHEN** a video is read
- **THEN** nothing is asked of YouTube but the page and the player answers that name its tracks, and the tracks kept — one, or two where the video is Russian

#### Scenario: An answer that cannot be read

- **GIVEN** a video whose answer cannot be parsed
- **WHEN** it fails
- **THEN** it is not asked for again in that run

### Requirement: A Failure That Is Not YouTube's Answer

A connection that cannot be made, a timeout, a proxy that does not answer, or an answer that cannot be read SHALL end the run as failed and leave the video due. It SHALL NOT be recorded as unplayable, and a run SHALL NOT ask for a second video after such a failure. An empty answer to a translation SHALL NOT be such a failure: the run SHALL carry on, and no English track SHALL be stored for the video.

#### Scenario: The proxy is down

- **GIVEN** a proxy that refuses connections
- **WHEN** a run starts
- **THEN** it ends as failed, no reading recorded
- **AND** the next run tries again

#### Scenario: An answer that cannot be read

- **GIVEN** a video whose answer the pass cannot parse
- **WHEN** it fails
- **THEN** the run ends as failed, and the video is still due

#### Scenario: A translation that answers nothing

- **GIVEN** a video whose Russian track is kept and whose translation into English is answered with an empty body
- **WHEN** the answer arrives
- **THEN** the run carries on
- **AND** the Russian track is stored and no English track is

#### Scenario: Nothing is marked by a failure

- **GIVEN** a video that has ended ten runs by a failure that is not YouTube's answer
- **WHEN** the route is mended
- **THEN** the video is read like any other

### Requirement: A Stored Track Is Read Back By Link

`itgraph yt subtitles` given a YouTube link or a video id SHALL print what is stored of that video — for each track, which it is, its language, how it came to be, when it was read, and each line with its start — and SHALL make no request to YouTube. Where nothing is stored it SHALL say why.

#### Scenario: By link

- **GIVEN** a video whose track was read
- **WHEN** `itgraph yt subtitles` is given its link
- **THEN** it prints which track it is, the language, the kind of track, the time of the reading, then each line with its start
- **AND** YouTube is not asked for anything

#### Scenario: A video with two tracks

- **GIVEN** a Russian video with its Russian track and its English dub's captions stored
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it prints the English track first and the Russian one after, each with its kind

#### Scenario: Nothing read yet

- **GIVEN** a video that was never read
- **WHEN** `itgraph yt subtitles` is given its id
- **THEN** it says that no subtitles have been read

#### Scenario: None, and unplayable

- **GIVEN** one video recorded as having no track and one as unplayable
- **WHEN** `itgraph yt subtitles` is given each id
- **THEN** it says so for each, and for the second the reason YouTube gave

## REMOVED Requirements

### Requirement: One Track A Video

**Reason**: Every video now keeps an English track — its own, its dub's captions or a translation — and a Russian video its Russian original. One track in the video's own language left four Russian videos in ten with no English and the rest without the original.

**Migration**: `An English Track For Every Video`, `The Russian Original Beside It, Never A Translation` and `Nothing In Another Language Is Kept` above. The revision design.md describes reads again what the old rule left half done.
