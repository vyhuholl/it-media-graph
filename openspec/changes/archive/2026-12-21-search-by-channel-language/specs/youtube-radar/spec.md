# Spec Delta

## MODIFIED Requirements

### Requirement: A Video Is Compared With The Russian Telegram Of The Window

The comparison set SHALL be the Telegram posts published in the `window_days` before the moment of the check, with a stored text and a vector of the configured model, from seed channels that are not vacancy feeds and are labelled `ru` — the language the channel inventory works out from a channel's texts. Before the first comparison of a run, the pass SHALL make the missing vectors of those channels' texts inside the window.

#### Scenario: Inside the window and outside it

- **GIVEN** a close post published ten days ago and one published fifteen days ago
- **WHEN** a candidate is judged with a window of fourteen days
- **THEN** the first is compared and counts, and the second is not

#### Scenario: A vacancy feed is out

- **GIVEN** a seed channel labelled `vacancies` whose post is close
- **WHEN** a candidate is judged
- **THEN** that post is not compared

#### Scenario: A channel writing in another language

- **GIVEN** a seed channel labelled `en` and one labelled `ru`, neither a vacancy feed
- **WHEN** a candidate is judged
- **THEN** only the second channel's posts are compared

#### Scenario: The label decides, and not the texts of the moment

- **GIVEN** a seed channel labelled `en` whose stored texts are nine tenths Cyrillic, and one labelled `ru` whose are a tenth
- **WHEN** a candidate is judged
- **THEN** only the second channel's posts are compared

#### Scenario: A post of the last hours

- **GIVEN** a close post of such a channel, published two hours ago and without a vector
- **WHEN** the radar pass judges a candidate
- **THEN** the post's vector is made first, and the post counts

#### Scenario: Nothing to judge

- **GIVEN** no candidate ready to be judged
- **WHEN** the radar pass runs
- **THEN** no vector is made and nothing changes
