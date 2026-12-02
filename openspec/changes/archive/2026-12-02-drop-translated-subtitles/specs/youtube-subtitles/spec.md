# Spec Delta

## ADDED Requirements

### Requirement: An English Track Where YouTube Has One

The system SHALL keep, for a video of a seed channel, one English caption track where YouTube has one: the video's own where it speaks English, and where YouTube has dubbed it into English, the dub's own captions. Where neither, no English track SHALL be kept and no translation SHALL be asked for. Of the video's own, a track written by hand SHALL win over a generated one.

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
- **THEN** the English dub's captions are kept

#### Scenario: A Russian video with no dub

- **GIVEN** a video whose original audio is Russian, with a generated track in Russian and no dub
- **WHEN** its subtitles are read
- **THEN** no English track is kept, and no translation is asked for

#### Scenario: A track in English written by hand

- **GIVEN** a video whose original audio is Russian, with a generated track in Russian and a track written by hand in English
- **WHEN** its subtitles are read
- **THEN** the track written by hand in English is kept

#### Scenario: No generated track

- **GIVEN** a video with a track written by hand in Hebrew and none generated
- **WHEN** its subtitles are read
- **THEN** nothing is kept, and no translation is asked for

#### Scenario: A track that needs a token

- **GIVEN** a video whose only track's address marks a token as required
- **WHEN** its subtitles are read
- **THEN** that track is not asked for
- **AND** the video is recorded as having none

#### Scenario: A dub that needs a token

- **GIVEN** a video whose English dub's address marks a token as required and whose Russian track's does not
- **WHEN** its subtitles are read
- **THEN** the dub is not asked for, and no English track is kept

### Requirement: A Track Is Kept As Its Lines, And Nothing Else Of The Answer

Each line of a stored track SHALL hold its text, its start and its duration. The row SHALL hold which track it is — the English one or the Russian one —, the track's language as YouTube named it, how it came to be — written by hand, generated or an English dub's captions — and when it was read, and nothing else of what YouTube answered.

#### Scenario: A generated track is stored

- **GIVEN** an answer holding twelve lines
- **WHEN** the track is stored
- **THEN** the row holds twelve lines, each with its text, its start and its duration
- **AND** the row says the language, that the track was generated, and the time of the reading

#### Scenario: Nothing of the answer beside the lines

- **WHEN** a track is stored
- **THEN** the row holds no address of the track, and nothing of the video's channel or counts

### Requirement: A Video's Second Reading

A video SHALL be read a second time by the first run after it is `youtube_subtitles_second_age_days` old, 28 by default, and never again. That reading SHALL fill a track the rule asks for and the video lacks, and SHALL replace a stored track only with one of a better kind — written by hand over any other, the original's generated over an English dub's captions; otherwise the stored track and its time SHALL stay as they were. A reading taken at or past the second age SHALL count for both.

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
- **AND** a second reading that finds the English dub's captions
- **WHEN** the second reading is stored
- **THEN** the row of the English track is added
- **AND** the Russian row and its time are as the first reading left them

#### Scenario: A worse track is not taken

- **GIVEN** a Russian video whose first reading kept the English dub's captions
- **AND** a second reading that finds no dub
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

### Requirement: A Failure Ends The Run And Leaves The Video Due

A connection that cannot be made, a timeout, a proxy that does not answer, or an answer that cannot be read SHALL end the run as failed and leave the video due. It SHALL NOT be recorded as unplayable, and a run SHALL NOT ask for a second video after such a failure.

#### Scenario: The proxy is down

- **GIVEN** a proxy that refuses connections
- **WHEN** a run starts
- **THEN** it ends as failed, no reading recorded
- **AND** the next run tries again

#### Scenario: An answer that cannot be read

- **GIVEN** a video whose answer the pass cannot parse
- **WHEN** it fails
- **THEN** the run ends as failed, and the video is still due

#### Scenario: Nothing is marked by a failure

- **GIVEN** a video that has ended ten runs by a failure that is not YouTube's answer
- **WHEN** the route is mended
- **THEN** the video is read like any other

## MODIFIED Requirements

### Requirement: Nothing Paces The Pass But Itself

The pass SHALL read one video at a time, and SHALL wait `youtube_subtitles_gap_seconds`, 3 by default, between any two requests. Of a video it SHALL ask for nothing a subtitle needs: no player script, no manifest, no format and no track but the English one and, where the video is Russian, the Russian one.

#### Scenario: Two videos due

- **GIVEN** two videos due
- **WHEN** a run reads them
- **THEN** no request for the second begins before the gap that follows the last request for the first

#### Scenario: What a video costs

- **WHEN** a video is read
- **THEN** nothing is asked of YouTube but the page and the player answers that name its tracks, and the tracks kept — one, or two where the video is Russian and dubbed into English

#### Scenario: An answer that cannot be read

- **GIVEN** a video whose answer cannot be parsed
- **WHEN** it fails
- **THEN** it is not asked for again in that run

### Requirement: Nothing In Another Language Is Kept

No caption track in another language SHALL be kept or asked for, however it came to be — written by hand, generated or a dub's.

#### Scenario: A video in Hebrew

- **GIVEN** a video with a track written by hand in Hebrew
- **WHEN** its subtitles are read
- **THEN** nothing is kept, and the Hebrew track is not

#### Scenario: A video in Spanish with a dub

- **GIVEN** a video whose original audio is Spanish, with a generated track in Spanish and an English dub
- **WHEN** its subtitles are read
- **THEN** the English dub's captions are kept, and the Spanish track is not

## REMOVED Requirements

### Requirement: An English Track For Every Video

**Reason**: Its last tier — where the video is neither in English nor dubbed into English, YouTube's translation of its own captions — is the one request YouTube answers with a 429 to every caller without cookies, too soon after the page that names the track. The first ever asked, in production on 2026-12-02, halted all subtitle collection; a wait of 65 seconds, probed the same evening, changed nothing. The operator's rule: no translations, and no cookies.

**Migration**: `An English Track Where YouTube Has One` above. No translation was ever stored: the run that asked for one halted before storing anything.

### Requirement: A Track Is Kept As Its Lines

**Reason**: One scenario showed a translation stored, and no translation is kept now. The requirement loses that scenario and returns under a name that says what the row holds.

**Migration**: `A Track Is Kept As Its Lines, And Nothing Else Of The Answer` above. No row changes: none holds a translation.

### Requirement: A Video Is Checked At Its Second Age

**Reason**: One scenario showed a dub replacing a translation, and no translation is kept now. The requirement loses that scenario — a dub appearing at the second reading is shown by `The missing track appears` — and returns under a plainer name.

**Migration**: `A Video's Second Reading` above.

### Requirement: A Failure That Is Not YouTube's Answer

**Reason**: One scenario made an empty answer no failure, for a translation alone. With no translation asked for, an empty answer is a failure as it always was for every track; the requirement loses that scenario and returns under a name that says what a failure does.

**Migration**: `A Failure Ends The Run And Leaves The Video Due` above.
