# Spec Delta

## MODIFIED Requirements

### Requirement: An Alert Carries The Video's Summary Where One Is Stored

Where the video has a summary stored at the moment an alert is sent, alone or as an entry of a digest, the message SHALL quote it between the video and the link: after «📝», in italics, whole where it is short and cut with «…» where it is long, in the Russian topic its Russian text where one is stored. Where none is stored the message SHALL be the alert alone when it is sent. No summary SHALL be sent after an alert, and no entry of a daily summary SHALL carry one.

#### Scenario: A video with a summary

- **GIVEN** an alert about a video with a stored summary
- **WHEN** it is sent
- **THEN** between the video and the link the message carries «📝» and the summary's text in italics

#### Scenario: A summary made while the alert waited

- **GIVEN** an alert raised while its video had no summary, and a summary of the video stored before the alert is sent
- **WHEN** it is sent
- **THEN** the message carries that summary

#### Scenario: No summary yet

- **GIVEN** an alert about a video with no stored summary
- **WHEN** it is sent
- **THEN** the message is the signal, the video and the link, and no line of a summary

#### Scenario: Nothing follows later

- **GIVEN** an alert sent while its video had no summary
- **WHEN** a summary of the video is stored afterwards
- **THEN** no message about it is sent

#### Scenario: One past the bound

- **GIVEN** an alert about a video whose stored summary is longer than the bound
- **WHEN** it is sent
- **THEN** the message quotes the beginning of the summary, cut with «…», and carries the link

#### Scenario: A summary with markup characters

- **GIVEN** an alert about a video whose stored summary holds `<` and `&`
- **WHEN** it is sent
- **THEN** the message shows them as they are written, and its italics are closed

#### Scenario: A Russian video summarized in English

- **GIVEN** an alert about a video of a channel labelled `ru`, whose stored summary was made from an English track and has no Russian text beside it
- **WHEN** it is sent to the Russian topic
- **THEN** the message carries that summary

#### Scenario: A Russian text beside the summary

- **GIVEN** an alert about a video whose stored summary has a Russian text beside it
- **WHEN** it is sent to the Russian topic
- **THEN** the message carries the Russian text in italics after «📝», and not the English summary

#### Scenario: The same summary to the English topic

- **GIVEN** an alert about a video whose stored summary has a Russian text beside it
- **WHEN** it is sent to the English topic
- **THEN** the message carries the English summary

#### Scenario: An entry of a daily summary

- **GIVEN** an alert about a video with a stored summary, delivered directly
- **WHEN** the topic's daily summary is sent
- **THEN** its entry carries the signal, the video with its channel and the link, and no summary

### Requirement: A Summary Stored Later Is Written Into An Alert Sent On Its Own

Where a summary of the video is stored after an alert about it was sent on its own without one, the alert's message SHALL be edited to carry it: between the video and the link, as an alert sent with a summary carries it. It SHALL be done whatever the hour and whatever the age of the message, for an alert sent before this change as for a later one. The edit SHALL send no message and SHALL count towards no cap and in no daily summary.

#### Scenario: A summary arrives after the alert

- **GIVEN** an alert sent on its own while its video had no summary
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** the alert's message carries «📝» and the summary in italics between the video and the link
- **AND** no message is sent

#### Scenario: Only the summary is added

- **GIVEN** an alert sent two days ago whose message says the video was published four hours earlier, and no alert about another video of its channel folded into it since
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** beside the summary's lines the message reads as it was sent: the video still four hours old, the link unchanged

#### Scenario: A fold recorded after the alert was sent

- **GIVEN** an alert sent on its own, and an alert about another video of its channel folded into it after it went
- **WHEN** a summary of its video is written into its message
- **THEN** the message also states the fold, as an alert sent then would have

#### Scenario: The button and the preview stay

- **GIVEN** an alert whose message carries the top-comments button and shows the preview of its link
- **WHEN** a summary of its video is written into the message
- **THEN** the message still carries that button and still shows that preview

#### Scenario: An alert sent before this change

- **GIVEN** an alert sent on its own before any summary of its video was stored, and delivered before the first pass that writes summaries in
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** its message is edited as a later alert's is

#### Scenario: Two alerts sent on their own

- **GIVEN** a video with two alerts sent on their own, neither carrying a summary
- **WHEN** a summary of the video is stored and the bot looks for work
- **THEN** each alert's message is edited

#### Scenario: Inside quiet hours

- **GIVEN** a destination whose quiet window holds
- **WHEN** a summary is stored of the video of an alert it was sent on its own, and the bot looks for work
- **THEN** the message is edited then, and no message is sent

#### Scenario: Not in the daily summary

- **GIVEN** a day in which an alert's message was edited for a summary
- **WHEN** the topic's daily summary is sent
- **THEN** its entry carries the signal, the video with its channel and the link, and no summary

#### Scenario: A Russian text, in the Russian topic

- **GIVEN** an alert the Russian topic was sent on its own while its video had no summary
- **WHEN** a summary with a Russian text beside it is stored and the bot looks for work
- **THEN** the message is made to carry the Russian text, and not the English summary
