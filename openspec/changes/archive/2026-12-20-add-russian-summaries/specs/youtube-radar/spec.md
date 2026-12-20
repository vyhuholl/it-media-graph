# Spec Delta

## MODIFIED Requirements

### Requirement: A Subscriber Is Told Of A Passed Video

A passed video SHALL reach every started subscriber, each as one message: the alert that made it a candidate, rendered as a YouTube alert is — its signal, the video with its channel and age, its stored summary, in Russian where a Russian text is stored beside it and in English otherwise, the link and its chapters — under the heading «🔥 **Горячая тема на Западе, о которой ещё молчит RU IT-Telegram**».

#### Scenario: The message

- **GIVEN** a passed candidate whose alert is a views alert z 3.4 about a video with a stored summary and a Russian text beside it
- **WHEN** it is sent
- **THEN** the message opens with the heading in bold, then reads as that alert: the views signal with its z, the video and its channel with its age, the summary in Russian, the link and the chapters of its description

#### Scenario: No Russian text stored

- **GIVEN** a passed candidate about a video with a stored summary and no Russian text beside it
- **WHEN** it is sent
- **THEN** the message carries the summary in English

#### Scenario: The topic is unchanged

- **GIVEN** a passed candidate
- **WHEN** its alert is delivered
- **THEN** the English topic receives the alert as it would without the radar, and no radar message
