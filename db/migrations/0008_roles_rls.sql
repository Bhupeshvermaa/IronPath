-- Roles, grants and row-level security (spec §2 Enforcement).
--   app_api          API routes: forms, corrections, Confirm, plan acceptance
--   coach_engine     the pipeline: recommendations, estimates, events; no INSERT on fact tables
--   account_deletion the only role allowed to DELETE
-- All three are NOLOGIN. The service logs in as its own user and runs SET ROLE per pool.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_api')          THEN CREATE ROLE app_api NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coach_engine')     THEN CREATE ROLE coach_engine NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'account_deletion') THEN CREATE ROLE account_deletion NOLOGIN; END IF;
END $$;

GRANT USAGE ON SCHEMA public TO app_api, coach_engine, account_deletion;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO app_api, coach_engine;

-- Fact tables: app_api inserts and voids. coach_engine gets nothing here; it uses
-- record_extracted_fact(), which runs as the owner.
DO $$
DECLARE t text;
BEGIN
  FOR t IN
    SELECT c.table_name FROM information_schema.columns c
     WHERE c.table_schema = 'public' AND c.column_name = 'lineage_id'
  LOOP
    EXECUTE format('GRANT INSERT ON %I TO app_api', t);
    EXECUTE format('GRANT UPDATE (voided_at) ON %I TO app_api', t);
  END LOOP;
END $$;
GRANT UPDATE (status, ended_at, session_rpe, notes) ON workout_sessions TO app_api;

-- Identity and privacy (signup, consents, requests) and Confirm.
GRANT INSERT ON users, user_consents, privacy_requests TO app_api;
GRANT UPDATE (last_active_at, onboarding_stage, nutrition_mode) ON users TO app_api;
GRANT INSERT ON coaching_events TO app_api;                      -- confirm audit rows
GRANT UPDATE (used_at) ON pending_confirmations TO app_api;
GRANT UPDATE (status, responded_at, user_edit) ON recommendations TO app_api;
GRANT UPDATE (status, valid_to) ON workout_plans, nutrition_targets TO app_api;
GRANT UPDATE (status, lifted_at, lifted_by_event_id) ON movement_restrictions TO app_api;
GRANT INSERT ON workout_plans, plan_sessions, plan_exercises TO app_api;  -- user-authored plans

-- Pipeline writes.
GRANT INSERT ON coaching_conversations, coaching_messages, coaching_events, estimates, recommendations,
                nutrition_targets, workout_plans, plan_sessions, plan_exercises, movement_restrictions,
                recommendation_outcomes, weekly_reviews, pending_confirmations
  TO coach_engine;
GRANT UPDATE (superseded_by) ON estimates TO coach_engine;
GRANT UPDATE (status, valid_until) ON recommendations TO coach_engine;
GRANT UPDATE (status, valid_to) ON workout_plans, nutrition_targets TO coach_engine;
GRANT UPDATE (status, lifted_at, lifted_by_event_id) ON movement_restrictions TO coach_engine;
GRANT UPDATE (status) ON weekly_reviews TO coach_engine;

REVOKE ALL ON FUNCTION record_extracted_fact(uuid, text, jsonb, uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION record_extracted_fact(uuid, text, jsonb, uuid, text) TO coach_engine;
REVOKE ALL ON FUNCTION apply_confirmation(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION apply_confirmation(uuid, text, text) TO app_api;
REVOKE ALL ON FUNCTION sync_memory_index() FROM PUBLIC;

-- Deletion: only the deletion job.
GRANT SELECT, DELETE ON ALL TABLES IN SCHEMA public TO account_deletion;

-- Row-level security on every table that carries user_id, plus users itself.
DO $$
DECLARE t text;
BEGIN
  FOR t IN
    SELECT c.table_name FROM information_schema.columns c
      JOIN information_schema.tables tb ON tb.table_name = c.table_name AND tb.table_schema = c.table_schema
     WHERE c.table_schema = 'public' AND c.column_name = 'user_id' AND tb.table_type = 'BASE TABLE'
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY user_isolation ON %I USING (user_id = current_app_user()) WITH CHECK (user_id = current_app_user())', t);
  END LOOP;
END $$;
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY user_isolation ON users USING (id = current_app_user()) WITH CHECK (id = current_app_user());
