-- What a restored copy must not hold, one transaction: which channels came from
-- the operator's own subscriptions, what the operator wrote about any channel,
-- and what would act on the restored data.
--
-- Not what in a payload names a person: the schema's own revision removes that
-- (`clear people from the raw layer`), and a restore runs the migrations before
-- this file. A copy that still names someone at this point holds what production
-- holds, and readback.sql fails it rather than hide that.
--
-- Every value this file removes has a check in readback.sql, and the test suite
-- removes each statement here in turn and expects that read-back to fail.
BEGIN;

DELETE FROM tg_channels WHERE discovered_via = 'own_subscriptions' AND status <> 'seed';
UPDATE tg_channels SET discovered_via = 'manual' WHERE discovered_via = 'own_subscriptions' AND status = 'seed';
UPDATE tg_channels SET kind_note = NULL WHERE kind_note IS NOT NULL;
UPDATE tg_channels SET reject_note = NULL WHERE reject_note IS NOT NULL;
UPDATE yt_channels SET kind_note = NULL WHERE kind_note IS NOT NULL;
UPDATE yt_channels SET reject_note = NULL WHERE reject_note IS NOT NULL;
UPDATE tg_affiliation_candidates SET decision_note = NULL WHERE decision_note IS NOT NULL;
UPDATE yt_affiliation_candidates SET decision_note = NULL WHERE decision_note IS NOT NULL;
UPDATE affiliation_candidates SET decision_note = NULL WHERE decision_note IS NOT NULL;

-- Handles, many of them people's. Only `resolve` reads them, and it cannot run here.
DELETE FROM tg_pending_mentions WHERE true;

-- Whatever was on its way out in production stays there.
UPDATE tg_alerts SET delivered_at = now(), delivery = 'digest' WHERE delivered_at IS NULL;
UPDATE yt_alerts SET delivered_at = now(), delivery = 'digest' WHERE delivered_at IS NULL;
UPDATE yt_weekly_lists SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE yt_weekly_entries SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE tg_weekly_lists SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE tg_weekly_entries SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE tg_weekly_revivals SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE yt_weekly_revivals SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE tg_rising_offers SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE yt_rising_offers SET delivered_at = now() WHERE delivered_at IS NULL;
-- The possible families' cards — a platform's pairs', and the pairs across
-- the platforms': a copy has no session to resolve a channel a pair's card
-- waits for, and a candidate's card goes only under a pair's that went.
UPDATE tg_affiliation_offers SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE tg_affiliation_offers SET review_delivered_at = now() WHERE review_channel_id IS NOT NULL AND review_delivered_at IS NULL;
UPDATE yt_affiliation_offers SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE yt_affiliation_offers SET review_delivered_at = now() WHERE review_channel_id IS NOT NULL AND review_delivered_at IS NULL;
UPDATE affiliation_offers SET delivered_at = now() WHERE delivered_at IS NULL;
UPDATE affiliation_offers SET review_tg_delivered_at = now() WHERE review_tg_channel_id IS NOT NULL AND review_tg_delivered_at IS NULL;
UPDATE affiliation_offers SET review_yt_delivered_at = now() WHERE review_yt_channel_id IS NOT NULL AND review_yt_delivered_at IS NULL;

-- A day summary the dump caught half-sent is finished in production, not
-- here: its marker closes, and no recap of that day goes out of the copy.
UPDATE bot_daily_summaries SET sent_at = now() WHERE sent_at IS NULL;

-- A radar alert of the dump is not sent from here, and a start given in
-- production is not a start in the copy: every waiting copy closes unsent,
-- and no subscriber remains. The copy's bot holds its own list.
UPDATE yt_radar_deliveries SET delivered_at = now(), outcome = 'closed' WHERE delivered_at IS NULL;
DELETE FROM bot_subscribers WHERE true;
-- A copy's trial counts and early-access markers belong to nobody here.
DELETE FROM bot_search_trials WHERE true;
-- Known private chats seen by the bot belong to production, not the copy.
DELETE FROM bot_known_chats WHERE true;
-- MCP Bearer token hashes and daily usage counters belong to production, not the copy.
DELETE FROM mcp_tokens WHERE true;
DELETE FROM mcp_usage_days WHERE true;

-- An id names a message of the chat it was sent to, and this copy's bot speaks
-- to another chat: cleared, so no alert of the dump is answered here with the
-- top comments of its post or video, and no family card of the dump — one that
-- lost its question is redrawn by its id — is edited here.
UPDATE tg_alerts SET message_id = NULL WHERE message_id IS NOT NULL;
UPDATE yt_alerts SET message_id = NULL WHERE message_id IS NOT NULL;
UPDATE yt_radar_deliveries SET message_id = NULL WHERE message_id IS NOT NULL;
UPDATE tg_affiliation_offers SET message_id = NULL WHERE message_id IS NOT NULL;
UPDATE tg_affiliation_offers SET review_message_id = NULL WHERE review_message_id IS NOT NULL;
UPDATE yt_affiliation_offers SET message_id = NULL WHERE message_id IS NOT NULL;
UPDATE yt_affiliation_offers SET review_message_id = NULL WHERE review_message_id IS NOT NULL;
UPDATE affiliation_offers SET message_id = NULL WHERE message_id IS NOT NULL;
UPDATE affiliation_offers SET review_tg_message_id = NULL WHERE review_tg_message_id IS NOT NULL;
UPDATE affiliation_offers SET review_yt_message_id = NULL WHERE review_yt_message_id IS NOT NULL;

-- A decision pressed in production lands in production, not in the copy.
UPDATE tg_rising_offers SET applied_at = now(), applied = false WHERE decided_at IS NOT NULL AND applied_at IS NULL;
UPDATE yt_rising_offers SET applied_at = now(), applied = false WHERE decided_at IS NOT NULL AND applied_at IS NULL;
UPDATE tg_affiliation_offers SET applied_at = now(), applied = false WHERE decided_at IS NOT NULL AND applied_at IS NULL;
UPDATE tg_affiliation_offers SET review_applied_at = now(), review_applied = false WHERE review_decided_at IS NOT NULL AND review_applied_at IS NULL;
UPDATE yt_affiliation_offers SET applied_at = now(), applied = false WHERE decided_at IS NOT NULL AND applied_at IS NULL;
UPDATE yt_affiliation_offers SET review_applied_at = now(), review_applied = false WHERE review_decided_at IS NOT NULL AND review_applied_at IS NULL;
UPDATE affiliation_offers SET applied_at = now(), applied = false WHERE decided_at IS NOT NULL AND applied_at IS NULL;
UPDATE affiliation_offers SET review_tg_applied_at = now(), review_tg_applied = false WHERE review_tg_decided_at IS NOT NULL AND review_tg_applied_at IS NULL;
UPDATE affiliation_offers SET review_yt_applied_at = now(), review_yt_applied = false WHERE review_yt_decided_at IS NOT NULL AND review_yt_applied_at IS NULL;

COMMIT;
