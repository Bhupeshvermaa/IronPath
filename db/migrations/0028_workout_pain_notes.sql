-- 0028: the workout logger, slice 2 (decided 22 Dec 2026): pain on a set, swaps, and session notes.
--
-- Pain on a set is an ordinary pain report: symptom_reports gets a row in the same transaction as the set, linked by
-- source_set_id, so chat's pain rules (health.active_pain, swaps, referrals) read it like any other. The set keeps the
-- score, region and quality too, so a set sent again can be compared with what is stored.

ALTER TABLE exercise_sets ADD COLUMN pain_quality text CHECK (pain_quality IN ('sharp','joint','dull'));
ALTER TABLE exercise_sets ADD CONSTRAINT exercise_sets_pain_chk
  CHECK ((pain_score IS NULL) = (pain_region IS NULL) AND (pain_quality IS NULL OR pain_score IS NOT NULL));

ALTER TABLE symptom_reports ADD COLUMN source_set_id uuid REFERENCES exercise_sets(id);
CREATE UNIQUE INDEX one_report_per_set ON symptom_reports (source_set_id)
  WHERE source_set_id IS NOT NULL AND voided_at IS NULL;

-- Notes can hold health text, so they are stored only encrypted (Fernet, by the application, like description_enc).
ALTER TABLE workout_sessions ADD COLUMN notes_enc bytea;
ALTER TABLE workout_sessions ADD CONSTRAINT workout_sessions_plain_notes_chk CHECK (notes IS NULL);
GRANT UPDATE (notes_enc) ON workout_sessions TO app_api;

-- An open session may still change its notes_enc (0002 allowed status, ended_at, session_rpe and notes).
CREATE OR REPLACE FUNCTION enforce_fact_immutability() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  o       jsonb  := to_jsonb(OLD);
  n       jsonb  := to_jsonb(NEW);
  allowed text[] := '{}';
BEGIN
  IF TG_TABLE_NAME = 'workout_sessions' AND o->>'status' = 'in_progress' THEN
    allowed := ARRAY['status','ended_at','session_rpe','notes','notes_enc'];
  END IF;
  IF o->>'voided_at' IS NULL AND n->>'voided_at' IS NOT NULL THEN
    allowed := array_append(allowed, 'voided_at');
  END IF;
  IF (o - allowed) IS DISTINCT FROM (n - allowed) THEN
    RAISE EXCEPTION 'fact rows in % are immutable; void and insert a correction instead', TG_TABLE_NAME
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

-- The logger's one door to a safety hold and to supportive mode. app_api has no INSERT on movement_restrictions and
-- should not get one (it could write any restriction): this function can only ADD a safety hold, with the logger's
-- own reasons, and only enter supportive mode, each with its coaching_events audit row (trigger_type 'log').
--   p_ref:    the set (pain) or the session (notes) it came from, the user's own
--   p_hold:   SET_SEVERE_PAIN | SET_CHEST_PAIN | SET_HEAD_PAIN, or NOTE followed by S1_ codes and/or NOTE_SEVERE_PAIN
--   p_eating: ED_ codes of a strong eating cue in a note (never the words)
CREATE FUNCTION workout_safety_event(p_user uuid, p_ref uuid, p_hold text, p_eating text[], p_engine_version text,
                                     p_rules_version text) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v_event uuid; v_eating text[] := COALESCE(p_eating, '{}');
BEGIN
  IF p_user IS NULL OR p_user IS DISTINCT FROM current_app_user() THEN
    RAISE EXCEPTION 'workout_safety_event: user mismatch' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM exercise_sets WHERE id = p_ref AND user_id = p_user)
     AND NOT EXISTS (SELECT 1 FROM workout_sessions WHERE id = p_ref AND user_id = p_user) THEN
    RAISE EXCEPTION 'workout_safety_event: unknown set or session' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_hold IS NULL AND cardinality(v_eating) = 0 THEN
    RAISE EXCEPTION 'workout_safety_event: nothing to record' USING ERRCODE = 'check_violation';
  END IF;
  IF p_hold IS NOT NULL AND p_hold !~ '^(SET_(SEVERE|CHEST|HEAD)_PAIN|NOTE((,S1_[A-Z_]+)+(,NOTE_SEVERE_PAIN)?|,NOTE_SEVERE_PAIN))$' THEN
    RAISE EXCEPTION 'workout_safety_event: % is not a logger hold reason', p_hold USING ERRCODE = 'check_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM unnest(v_eating) c WHERE c !~ '^ED_[A-Z_]+$') THEN
    RAISE EXCEPTION 'workout_safety_event: eating codes must be ED_ codes' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO coaching_events (user_id, trigger_type, trigger_ref, safety_level, primary_decision, domain_decisions,
                               context_hash, prompt_version, engine_version, rules_version)
  VALUES (p_user, 'log', p_ref, CASE WHEN p_hold IS NULL THEN 'none' ELSE 'red' END,
          CASE WHEN p_hold IS NULL THEN 'modify' ELSE 'escalate' END::coach_decision,
          (CASE WHEN p_hold IS NULL THEN '[]'::jsonb ELSE jsonb_build_array(jsonb_build_object(
             'domain', 'safety', 'decision', 'escalate', 'reason_codes', to_jsonb(string_to_array(p_hold, ',')))) END)
          || (CASE WHEN cardinality(v_eating) = 0 THEN '[]'::jsonb ELSE jsonb_build_array(jsonb_build_object(
             'domain', 'nutrition', 'decision', 'modify',
             'reason_codes', to_jsonb(ARRAY['DISORDERED_EATING_SIGNAL'] || v_eating))) END),
          'log:' || p_ref, 'n/a', p_engine_version, p_rules_version)
  RETURNING id INTO v_event;
  IF p_hold IS NOT NULL THEN
    INSERT INTO movement_restrictions (user_id, pattern, restriction, reason_code, event_id, status)
    VALUES (p_user, NULL, 'safety_hold', p_hold, v_event, 'active');
  END IF;
  IF cardinality(v_eating) > 0 THEN
    PERFORM enter_supportive_mode(p_user);
  END IF;
  RETURN v_event;
END $$;
REVOKE ALL ON FUNCTION workout_safety_event(uuid, uuid, text, text[], text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION workout_safety_event(uuid, uuid, text, text[], text, text) TO app_api;
