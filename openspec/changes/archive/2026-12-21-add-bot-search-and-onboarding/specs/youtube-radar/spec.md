# Spec Delta

## MODIFIED Requirements

### Requirement: A Subscriber Is Told Of A Passed Video

A passed video SHALL reach every started subscriber as one message — rendered as a YouTube alert under «🔥 **Горячая тема на Западе, о которой ещё молчит RU IT-Telegram**», with its summary in Russian where stored and in English otherwise — carrying the inline button `🔎 Похожее` (distinct from `🔍` on `🔍 Поиск`) alongside `👄 Топ комментариев` when top comments are stored.

#### Scenario: The message

- **GIVEN** a passed candidate whose alert is a views alert z 3.4 about a video with a stored summary and a Russian text beside it
- **WHEN** it is sent
- **THEN** the message opens with the heading in bold, then reads as that alert: the views signal with its z, the video and its channel with its age, the summary in Russian, the link and the chapters of its description
- **AND** it carries `🔎 Похожее`

#### Scenario: No Russian text stored

- **GIVEN** a passed candidate about a video with a stored summary and no Russian text beside it
- **WHEN** it is sent
- **THEN** the message carries the summary in English
- **AND** it carries `🔎 Похожее`

#### Scenario: The topic is unchanged

- **GIVEN** a passed candidate
- **WHEN** its alert is delivered
- **THEN** the English topic receives the alert as it would without the radar, with no radar heading and no `🔎 Похожее` button
