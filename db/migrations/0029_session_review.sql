-- Workout logger slice 3 (decided 22 Dec 2026): the coach's review of a finished session.
-- The logger works out the review with fixed rules (no model) when a session is finished and stores it as one active
-- recommendation linked to the session. app_api has no INSERT on recommendations, so the only way in is
-- workout_review(), which writes the review of the user's own completed session, once, with a 'log' coaching event.
-- It never expires or replaces another recommendation.

ALTER TABLE recommendations ADD COLUMN session_id uuid REFERENCES workout_sessions(id);
ALTER TABLE recommendations ADD CONSTRAINT recommendations_session_review_chk
  CHECK ((session_id IS NOT NULL) = (rec_type = 'session_review'));
ALTER TABLE recommendations DROP CONSTRAINT recommendations_one_link;
ALTER TABLE recommendations ADD CONSTRAINT recommendations_one_link
  CHECK (num_nonnulls(plan_id, nutrition_target_id, session_id) <= 1);
CREATE UNIQUE INDEX one_review_per_session ON recommendations (session_id) WHERE session_id IS NOT NULL;

CREATE FUNCTION workout_review(p_user uuid, p_session uuid, p_payload jsonb, p_based_on uuid[], p_engine_version text,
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
  -- what it rests on: this session's own sets, and nothing else
  IF COALESCE(cardinality(p_based_on), 0) = 0 OR EXISTS (
       SELECT 1 FROM unnest(p_based_on) b WHERE NOT EXISTS (
         SELECT 1 FROM exercise_sets s JOIN session_exercises se ON se.id = s.session_exercise_id
         WHERE s.id = b AND s.user_id = p_user AND se.session_id = p_session)) THEN
    RAISE EXCEPTION 'workout_review: based_on must be sets of this session' USING ERRCODE = 'check_violation';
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
REVOKE ALL ON FUNCTION workout_review(uuid, uuid, jsonb, uuid[], text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION workout_review(uuid, uuid, jsonb, uuid[], text, text) TO app_api;
