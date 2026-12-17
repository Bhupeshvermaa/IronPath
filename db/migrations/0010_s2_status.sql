-- Marks turns whose extraction (S2) failed, so nothing from the message was saved.
-- A re-extraction job can find them by this index once the model is available again.

ALTER TABLE coaching_events
  ADD COLUMN s2_status text NOT NULL DEFAULT 'ok' CHECK (s2_status IN ('ok','failed'));

CREATE INDEX coaching_events_s2_failed_idx ON coaching_events (user_id, occurred_at) WHERE s2_status = 'failed';
