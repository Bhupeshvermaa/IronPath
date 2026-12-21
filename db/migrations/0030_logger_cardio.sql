-- 0030: the workout logger, slice 4 (decided 22 Dec 2026): cardio.
--
-- Cardio logged on the phone goes into cardio_sessions, the table chat already writes (capture_method 'form' here,
-- 'chat_extraction' there), so every reader sees both. The phone makes the id and an idempotency key (offline, like
-- sets). An entry is a fact and is never changed in place: an edit is a new row with supersedes_id. A note is stored
-- only encrypted (notes_enc, by the application). Pain on an entry is a pain report linked by source_cardio_id.

ALTER TABLE cardio_sessions ADD COLUMN idempotency_key text, ADD COLUMN notes_enc bytea;
ALTER TABLE cardio_sessions ADD CONSTRAINT cardio_sessions_key_unique UNIQUE (user_id, idempotency_key);
-- 1440: the most chat stores (domain/cardio.DAY_MINUTES); the logger itself takes † 600 at most.
ALTER TABLE cardio_sessions ADD CONSTRAINT cardio_sessions_ranges_chk CHECK (
  duration_min > 0 AND duration_min <= 1440
  AND (distance_km IS NULL OR (distance_km > 0 AND distance_km <= 300))
  AND (incline_pct IS NULL OR (incline_pct >= 0 AND incline_pct <= 40))
  AND (speed_kmh IS NULL OR (speed_kmh > 0 AND speed_kmh <= 60)));

-- Cardio added inside a workout goes only into the user's own open session. A correction (supersedes_id, the /facts
-- route) may still reach a finished one, as with sets (0027).
CREATE FUNCTION check_cardio_session() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE ws record;
BEGIN
  IF NEW.workout_session_id IS NULL THEN
    RETURN NEW;
  END IF;
  SELECT user_id, status, voided_at INTO ws FROM public.workout_sessions WHERE id = NEW.workout_session_id;
  IF ws.user_id IS DISTINCT FROM NEW.user_id THEN
    RAISE EXCEPTION 'cardio_sessions.user_id does not match its workout session' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.supersedes_id IS NULL AND (ws.status <> 'in_progress' OR ws.voided_at IS NOT NULL) THEN
    RAISE EXCEPTION 'cardio_sessions: the session is not open' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER cardio_sessions_session_open BEFORE INSERT ON cardio_sessions
  FOR EACH ROW EXECUTE FUNCTION check_cardio_session();

ALTER TABLE symptom_reports ADD COLUMN source_cardio_id uuid REFERENCES cardio_sessions(id);
CREATE UNIQUE INDEX one_report_per_cardio ON symptom_reports (source_cardio_id)
  WHERE source_cardio_id IS NOT NULL AND voided_at IS NULL;

-- workout_safety_event() (0028) also takes a cardio entry as its reference, with the CARDIO_ pain reasons.
CREATE OR REPLACE FUNCTION workout_safety_event(p_user uuid, p_ref uuid, p_hold text, p_eating text[], p_engine_version text,
                                                p_rules_version text) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v_event uuid; v_eating text[] := COALESCE(p_eating, '{}');
BEGIN
  IF p_user IS NULL OR p_user IS DISTINCT FROM current_app_user() THEN
    RAISE EXCEPTION 'workout_safety_event: user mismatch' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM exercise_sets WHERE id = p_ref AND user_id = p_user)
     AND NOT EXISTS (SELECT 1 FROM workout_sessions WHERE id = p_ref AND user_id = p_user)
     AND NOT EXISTS (SELECT 1 FROM cardio_sessions WHERE id = p_ref AND user_id = p_user) THEN
    RAISE EXCEPTION 'workout_safety_event: unknown set, session or cardio entry' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_hold IS NULL AND cardinality(v_eating) = 0 THEN
    RAISE EXCEPTION 'workout_safety_event: nothing to record' USING ERRCODE = 'check_violation';
  END IF;
  IF p_hold IS NOT NULL AND p_hold !~ '^((SET|CARDIO)_(SEVERE|CHEST|HEAD)_PAIN|NOTE((,S1_[A-Z_]+)+(,NOTE_SEVERE_PAIN)?|,NOTE_SEVERE_PAIN))$' THEN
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

-- workout_review() (0029) may rest on the session's cardio entries too, so a session with only cardio has a review.
CREATE OR REPLACE FUNCTION workout_review(p_user uuid, p_session uuid, p_payload jsonb, p_based_on uuid[], p_engine_version text,
                                          p_rules_version text) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v_event uuid; v_rec uuid;
BEGIN
  IF p_user IS NULL OR p_user IS DISTINCT FROM current_app_user() THEN
    RAISE EXCEPTION 'workout_review: user mismatch' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM workout_sessions WHERE id = p_session AND user_id = p_user AND status = 'completed'
                 AND voided_at IS NULL) THEN
    RAISE EXCEPTION 'workout_review: not a completed session of this user' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF jsonb_typeof(p_payload) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'workout_review: the payload must be an object' USING ERRCODE = 'check_violation';
  END IF;
  -- what it rests on: this session's own sets and cardio entries, and nothing else
  IF COALESCE(cardinality(p_based_on), 0) = 0 OR EXISTS (
       SELECT 1 FROM unnest(p_based_on) b WHERE NOT EXISTS (
         SELECT 1 FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id
         WHERE s.id = b AND s.user_id = p_user AND se.session_id = p_session)
       AND NOT EXISTS (SELECT 1 FROM cardio_sessions c WHERE c.id = b AND c.user_id = p_user
                       AND c.workout_session_id = p_session)) THEN
    RAISE EXCEPTION 'workout_review: based_on must be sets or cardio of this session' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO coaching_events (user_id, trigger_type, trigger_ref, safety_level, primary_decision, domain_decisions,
                               context_hash, prompt_version, engine_version, rules_version)
  VALUES (p_user, 'log', p_session, 'none', 'none',
          jsonb_build_array(jsonb_build_object('domain', 'training', 'decision', 'none',
                                               'reason_codes', jsonb_build_array('SESSION_REVIEW'))),
          'review:' || p_session, 'n/a', p_engine_version, p_rules_version)
  RETURNING id INTO v_event;
  INSERT INTO recommendations (user_id, event_id, domain, rec_type, payload, rationale, based_on, status, session_id)
  VALUES (p_user, v_event, 'training', 'session_review', p_payload, 'SESSION_REVIEW', p_based_on, 'active', p_session)
  RETURNING id INTO v_rec;
  RETURN v_rec;
END $$;
