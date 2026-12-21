# Spec Delta

## MODIFIED Requirements

### Requirement: How Alike A Video And A Post Are

Where a summary is stored the video SHALL be represented by `0.7` times the vector of its summary plus `0.3` times the vector of its title with description, made unit length; otherwise by the vector of its title with description. A post SHALL be close where its cosine with it is at least `threshold` — at least `fallback_threshold` where the title with description stands alone. Vectors of another model, of the Russian text beside a summary, and subtitle chunks SHALL NOT be compared.

#### Scenario: The blend

- **GIVEN** a candidate with a stored summary, and a post at cosine 0.86 with the blend, 0.9 with the summary alone and 0.7 with the title alone
- **WHEN** the candidate is judged with `threshold` 0.85
- **THEN** the post is close

#### Scenario: The title alone, under its own threshold

- **GIVEN** a candidate judged by its title with description, and a post at cosine 0.855 with it
- **WHEN** the candidate is judged with `threshold` 0.85 and `fallback_threshold` 0.86
- **THEN** the post is not close

#### Scenario: The video's own vectors are made

- **GIVEN** a candidate with a stored summary and no vector of it
- **WHEN** the candidate is judged
- **THEN** the summary's vector and the title's are made first, and no subtitle chunk is embedded

#### Scenario: A vector of another model

- **GIVEN** posts with vectors made by two models
- **WHEN** a candidate is judged
- **THEN** only the configured model's are compared

#### Scenario: The Russian text beside the summary

- **GIVEN** a candidate with a stored summary whose vector is below `threshold` with every post of the window, and a Russian text beside it whose vector is at cosine 0.9 with one of them
- **WHEN** the candidate is judged
- **THEN** no post is close, and the candidate passes
