# Spec Delta

## ADDED Requirements

### Requirement: Newest Reading Governs Button Placement And Follow-Ups

For a YouTube alert, deciding whether top comments are stored for placing «👄 Топ комментариев» and handling a button press SHALL read the newest non-null reading by timestamp across `urgent_read_at`, `first_read_at`, and `second_read_at` on `yt_comment_reads`.

#### Scenario: Urgent read arrives before 7-day check

- **GIVEN** a YouTube alert delivered on its own for a young video whose only comment reading is an urgent read with 12 stored threads
- **WHEN** the bot checks for alert buttons and a user presses the button
- **THEN** the button is attached and pressing it sends the top comments from those threads

#### Scenario: Later scheduled reading supersedes an urgent reading

- **GIVEN** a video with an earlier urgent read of 10 threads followed by a newer scheduled 7-day read that stored 0 threads
- **WHEN** a user presses «👄 Топ комментариев»
- **THEN** the newest reading governs, reporting nothing left to show and sending no follow-up message
