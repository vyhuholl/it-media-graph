# Spec Delta

## MODIFIED Requirements

### Requirement: Forms Counted, Never Followed

The system SHALL count, and never turn into a reference, a custom URL (`youtube.com/c/<name>` or `youtube.com/<name>`), a playlist page, a link through a link shortener, a link to Telegram, and a bare mention of a handle the inventory does not carry. A Telegram link SHALL be counted by number only and its name never shown in what the mention graph reports; the affiliation detection across the platforms may read its name, as `cross-platform-affiliation` states.

#### Scenario: A custom URL

- **GIVEN** a description containing `youtube.com/c/FakeCustom`
- **WHEN** references are read
- **THEN** it references nothing
- **AND** one custom URL is counted

#### Scenario: A shortened link

- **GIVEN** a description containing `bit.ly/fake-short`
- **WHEN** references are read
- **THEN** it references nothing
- **AND** one shortened link is counted

#### Scenario: A Telegram link

- **GIVEN** a description containing `t.me/fake_tg_channel`
- **WHEN** references are read
- **THEN** it references nothing
- **AND** one Telegram link is counted, and the name `fake_tg_channel` appears nowhere in what is reported

#### Scenario: A Telegram link read for affiliation

- **GIVEN** a description containing `t.me/fake_tg_channel`, and a Telegram channel in the inventory whose username is `fake_tg_channel`
- **WHEN** affiliation is detected across the platforms
- **THEN** the link is read by its name there, and may propose a pair
- **AND** the mention graph still counts it as not followed, and its reports still show no name
