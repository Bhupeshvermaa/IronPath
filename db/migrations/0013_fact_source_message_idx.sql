-- Index every fact table on source_message_id. S3 looks up the facts already recorded from a
-- chat message before recording any, so a retried turn (same idempotency key, after a failed or
-- killed run) never records the same fact twice (spec §1A S0: a duplicate key returns the stored
-- result; S3 commits before S9, so a retry can find facts with no coaching_events row yet).
DO $$
DECLARE t text;
BEGIN
  FOR t IN
    SELECT c.table_name FROM information_schema.columns c
      JOIN information_schema.tables tb ON tb.table_name = c.table_name AND tb.table_schema = c.table_schema
     WHERE c.table_schema = 'public' AND c.column_name = 'source_message_id' AND tb.table_type = 'BASE TABLE'
  LOOP
    EXECUTE format('CREATE INDEX IF NOT EXISTS %1$s_source_message ON %1$I (source_message_id) '
                   'WHERE source_message_id IS NOT NULL', t);
  END LOOP;
END $$;
