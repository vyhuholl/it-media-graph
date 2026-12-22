-- Reads back, on the real rows, what neutralise.sql removed and anything in a
-- payload that names a person, and fails on any that remains,
-- naming it. An empty answer is the whole point here, so a statement that did not
-- run must show as a number that is not zero.
--
-- People are looked for by type, anywhere in a payload, not at a list of paths: a
-- list of paths missed the paid reactors once. The types are those of the rule in
-- `tg/payload.py`, which the collector applies, and a test holds them to it. The
-- last entry is YouTube's kind of the same rule — the author of a comment, held
-- by its four fields, which the comment request's own test keeps nulled.
DO $readback$
DECLARE
  found text[] := '{}';
  checks constant text[][] := ARRAY[
    ['channels from the operator''s subscriptions',
     $q$SELECT count(*) FROM tg_channels WHERE discovered_via = 'own_subscriptions'$q$],
    ['notes on channels',
     $q$SELECT count(*) FROM tg_channels WHERE kind_note IS NOT NULL OR reject_note IS NOT NULL$q$],
    ['notes on YouTube channels',
     $q$SELECT count(*) FROM yt_channels WHERE kind_note IS NOT NULL OR reject_note IS NOT NULL$q$],
    ['notes on affiliation decisions',
     $q$SELECT count(*) FROM tg_affiliation_candidates WHERE decision_note IS NOT NULL$q$],
    ['notes on YouTube affiliation decisions',
     $q$SELECT count(*) FROM yt_affiliation_candidates WHERE decision_note IS NOT NULL$q$],
    ['notes on decisions across the platforms',
     $q$SELECT count(*) FROM affiliation_candidates WHERE decision_note IS NOT NULL$q$],
    ['pending mentions',
     $q$SELECT count(*) FROM tg_pending_mentions$q$],
    ['undelivered alerts',
     $q$SELECT count(*) FROM tg_alerts WHERE delivered_at IS NULL$q$],
    ['undelivered YouTube alerts',
     $q$SELECT count(*) FROM yt_alerts WHERE delivered_at IS NULL$q$],
    ['undelivered weekly lists',
     $q$SELECT count(*) FROM yt_weekly_lists WHERE delivered_at IS NULL$q$],
    ['undelivered weekly list entries',
     $q$SELECT count(*) FROM yt_weekly_entries WHERE delivered_at IS NULL$q$],
    ['undelivered Telegram weekly lists',
     $q$SELECT count(*) FROM tg_weekly_lists WHERE delivered_at IS NULL$q$],
    ['undelivered Telegram weekly list entries',
     $q$SELECT count(*) FROM tg_weekly_entries WHERE delivered_at IS NULL$q$],
    ['undelivered Telegram second wind entries',
     $q$SELECT count(*) FROM tg_weekly_revivals WHERE delivered_at IS NULL$q$],
    ['undelivered YouTube second wind entries',
     $q$SELECT count(*) FROM yt_weekly_revivals WHERE delivered_at IS NULL$q$],
    ['undelivered rising offers',
     $q$SELECT count(*) FROM tg_rising_offers WHERE delivered_at IS NULL$q$],
    ['unapplied rising decisions',
     $q$SELECT count(*) FROM tg_rising_offers WHERE decided_at IS NOT NULL AND applied_at IS NULL$q$],
    ['undelivered YouTube rising offers',
     $q$SELECT count(*) FROM yt_rising_offers WHERE delivered_at IS NULL$q$],
    ['unapplied YouTube rising decisions',
     $q$SELECT count(*) FROM yt_rising_offers WHERE decided_at IS NOT NULL AND applied_at IS NULL$q$],
    ['undelivered Telegram family cards',
     $q$SELECT count(*) FROM tg_affiliation_offers WHERE delivered_at IS NULL$q$],
    ['undelivered Telegram candidate cards',
     $q$SELECT count(*) FROM tg_affiliation_offers WHERE review_channel_id IS NOT NULL AND review_delivered_at IS NULL$q$],
    ['undelivered YouTube family cards',
     $q$SELECT count(*) FROM yt_affiliation_offers WHERE delivered_at IS NULL$q$],
    ['undelivered YouTube candidate cards',
     $q$SELECT count(*) FROM yt_affiliation_offers WHERE review_channel_id IS NOT NULL AND review_delivered_at IS NULL$q$],
    ['undelivered cross-platform family cards',
     $q$SELECT count(*) FROM affiliation_offers WHERE delivered_at IS NULL$q$],
    ['undelivered cross-platform Telegram candidate cards',
     $q$SELECT count(*) FROM affiliation_offers WHERE review_tg_channel_id IS NOT NULL AND review_tg_delivered_at IS NULL$q$],
    ['undelivered cross-platform YouTube candidate cards',
     $q$SELECT count(*) FROM affiliation_offers WHERE review_yt_channel_id IS NOT NULL AND review_yt_delivered_at IS NULL$q$],
    ['open day summary markers',
     $q$SELECT count(*) FROM bot_daily_summaries WHERE sent_at IS NULL$q$],
    ['undelivered radar alerts',
     $q$SELECT count(*) FROM yt_radar_deliveries WHERE delivered_at IS NULL$q$],
    ['radar subscribers',
     $q$SELECT count(*) FROM bot_subscribers$q$],
    ['bot search trials',
     $q$SELECT count(*) FROM bot_search_trials$q$],
    ['known bot chats',
     $q$SELECT count(*) FROM bot_known_chats$q$],
    ['MCP tokens',
     $q$SELECT count(*) FROM mcp_tokens$q$],
    ['MCP usage rows',
     $q$SELECT count(*) FROM mcp_usage_days$q$],
    ['recorded alert message ids',
     $q$SELECT count(*) FROM tg_alerts WHERE message_id IS NOT NULL$q$],
    ['recorded YouTube alert message ids',
     $q$SELECT count(*) FROM yt_alerts WHERE message_id IS NOT NULL$q$],
    ['recorded radar alert message ids',
     $q$SELECT count(*) FROM yt_radar_deliveries WHERE message_id IS NOT NULL$q$],
    ['recorded Telegram family card message ids',
     $q$SELECT count(*) FROM tg_affiliation_offers WHERE message_id IS NOT NULL$q$],
    ['recorded Telegram candidate card message ids',
     $q$SELECT count(*) FROM tg_affiliation_offers WHERE review_message_id IS NOT NULL$q$],
    ['recorded YouTube family card message ids',
     $q$SELECT count(*) FROM yt_affiliation_offers WHERE message_id IS NOT NULL$q$],
    ['recorded YouTube candidate card message ids',
     $q$SELECT count(*) FROM yt_affiliation_offers WHERE review_message_id IS NOT NULL$q$],
    ['recorded cross-platform family card message ids',
     $q$SELECT count(*) FROM affiliation_offers WHERE message_id IS NOT NULL$q$],
    ['recorded cross-platform Telegram candidate card message ids',
     $q$SELECT count(*) FROM affiliation_offers WHERE review_tg_message_id IS NOT NULL$q$],
    ['recorded cross-platform YouTube candidate card message ids',
     $q$SELECT count(*) FROM affiliation_offers WHERE review_yt_message_id IS NOT NULL$q$],
    ['unapplied Telegram family decisions',
     $q$SELECT count(*) FROM tg_affiliation_offers WHERE decided_at IS NOT NULL AND applied_at IS NULL$q$],
    ['unapplied Telegram candidate reviews',
     $q$SELECT count(*) FROM tg_affiliation_offers WHERE review_decided_at IS NOT NULL AND review_applied_at IS NULL$q$],
    ['unapplied YouTube family decisions',
     $q$SELECT count(*) FROM yt_affiliation_offers WHERE decided_at IS NOT NULL AND applied_at IS NULL$q$],
    ['unapplied YouTube candidate reviews',
     $q$SELECT count(*) FROM yt_affiliation_offers WHERE review_decided_at IS NOT NULL AND review_applied_at IS NULL$q$],
    ['unapplied cross-platform family decisions',
     $q$SELECT count(*) FROM affiliation_offers WHERE decided_at IS NOT NULL AND applied_at IS NULL$q$],
    ['unapplied cross-platform Telegram candidate reviews',
     $q$SELECT count(*) FROM affiliation_offers WHERE review_tg_decided_at IS NOT NULL AND review_tg_applied_at IS NULL$q$],
    ['unapplied cross-platform YouTube candidate reviews',
     $q$SELECT count(*) FROM affiliation_offers WHERE review_yt_decided_at IS NOT NULL AND review_yt_applied_at IS NULL$q$]
  ];
  -- What names a person, by type, in either kind of payload.
  people constant text[][] := ARRAY[
    ['users',
     $p$$.** ? (@."_" == "PeerUser" || @."_" == "InputPeerUser" || @."_" == "InputPeerUserFromMessage"
        || @."_" == "InputUser" || @."_" == "InputUserFromMessage" || @."_" == "UserEmpty"
        || (@."_" == "User" && !exists(@.bot ? (@ == true))))$p$],
    ['mentions by id',
     $p$$.** ? (@."_" == "MessageEntityMentionName" || @."_" == "InputMessageEntityMentionName")$p$],
    ['names',
     $p$$.** ? (@.post_author != null || @.from_name != null || @.saved_from_name != null)$p$],
    ['lists of user ids',
     $p$$.** ? ((@.winners.type() == "array" && exists(@.winners[0]))
        || (@.recent_requesters.type() == "array" && exists(@.recent_requesters[0])))$p$],
    ['YouTube comment authors',
     $p$$.** ? (@.authorDisplayName != null || @.authorProfileImageUrl != null
        || @.authorChannelUrl != null || @.authorChannelId != null)$p$]
  ];
  payloads constant text[][] := ARRAY[
    ['posts', 'tg_raw_messages'],
    ['comments', 'tg_raw_comments'],
    ['YouTube comment threads', 'yt_raw_comment_threads'],
    ['channel payloads', 'tg_raw_channels']
  ];
  counted bigint;
BEGIN
  FOR i IN 1 .. array_length(checks, 1) LOOP
    EXECUTE checks[i][2] INTO counted;
    IF counted > 0 THEN
      found := found || (checks[i][1] || ': ' || counted);
    END IF;
  END LOOP;

  -- One scan of a table per kind of person: jsonb_path_exists streams, one row at
  -- a time, which is what a 2 GiB database can afford.
  FOR t IN 1 .. array_length(payloads, 1) LOOP
    FOR i IN 1 .. array_length(people, 1) LOOP
      EXECUTE format('SELECT count(*) FROM %I WHERE jsonb_path_exists(payload, %L)', payloads[t][2], people[i][2])
        INTO counted;
      IF counted > 0 THEN
        found := found || (people[i][1] || ' in ' || payloads[t][1] || ': ' || counted);
      END IF;
    END LOOP;
  END LOOP;

  IF array_length(found, 1) > 0 THEN
    RAISE EXCEPTION 'a restored copy still holds %', array_to_string(found, '; ');
  END IF;
END
$readback$;
