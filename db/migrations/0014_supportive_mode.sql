-- Supportive nutrition mode (spec §1B "Disordered-eating signals", scenario 14).
--
-- users.nutrition_mode ('standard' | 'supportive') exists since 0002 and app_api may update it
-- (0008). The pipeline runs as coach_engine, which has no UPDATE on users, and should not get one:
-- the engine may only move a user INTO supportive mode, never out of it. So:
--
--   1. enter_supportive_mode(p_user): the engine's one door, standard -> supportive only, for the
--      current user only. Entering is low-harm (it hides calorie targets and deficit language), so
--      a disordered-eating signal applies it at once; leaving is the user's own decision.
--   2. Leaving goes through a Confirm card like a safety hold: S9 stores an 'end_supportive_mode'
--      pending confirmation (coach_engine already has INSERT there, 0008) and apply_confirmation()
--      sets 'standard' with its own coaching_events audit row (SUPPORTIVE_MODE_ENDED_BY_USER).
--      When a card may be offered (an explicit ask, quiet days since the last signal) is decided in
--      app/domain/eating.py († RULES), not here.
--
-- No grant changes beyond EXECUTE: coach_engine can already SELECT coaching_events (0008), which
-- is how it finds the latest event whose domain_decisions carry DISORDERED_EATING_SIGNAL.

-- ---------- 1. entering ----------
-- SECURITY DEFINER because coach_engine has no UPDATE on users. It checks the caller's user itself
-- (the owner bypasses row-level security) and can only ever set 'supportive'.
-- Returns true when it changed the mode, false when the user was already supportive.
CREATE FUNCTION enter_supportive_mode(p_user uuid) RETURNS boolean
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF p_user IS NULL OR p_user IS DISTINCT FROM current_app_user() THEN
    RAISE EXCEPTION 'enter_supportive_mode: user mismatch' USING ERRCODE = 'insufficient_privilege';
  END IF;
  UPDATE users SET nutrition_mode = 'supportive' WHERE id = p_user AND nutrition_mode = 'standard';
  RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION enter_supportive_mode(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION enter_supportive_mode(uuid) TO coach_engine;

-- ---------- 2. leaving, by Confirm only ----------
ALTER TABLE pending_confirmations DROP CONSTRAINT pending_confirmations_kind_check,
  ADD CONSTRAINT pending_confirmations_kind_check CHECK (kind IN (
    'resolve_constraint','lift_hold','remove_diet_rule','change_goal','change_equipment','end_supportive_mode'));

-- apply_confirmation() from 0007 with one new branch. Still runs as the caller (app_api), so RLS
-- and app_api's UPDATE (nutrition_mode) grant apply. The audit row of the new kind is filed under
-- the nutrition domain; every earlier kind keeps 'training' as before.
-- A second card for a mode already ended raises (the route answers 409), like a second lift_hold;
-- so does a card offered before a newer disordered-eating signal.
CREATE OR REPLACE FUNCTION apply_confirmation(p_confirm_id uuid, p_engine_version text, p_rules_version text)
  RETURNS TABLE (kind text, event_id uuid)
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  pc        pending_confirmations%ROWTYPE;
  v_user    uuid := current_app_user();
  v_event   uuid;
  v_old     uuid;
  v_lineage uuid;
  v_reason  text;
  v_domain  text;
BEGIN
  UPDATE pending_confirmations p SET used_at = now()
   WHERE p.id = p_confirm_id AND p.user_id = v_user AND p.used_at IS NULL AND p.expires_at > now()
  RETURNING p.* INTO pc;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'confirmation % is unknown, used or expired', p_confirm_id USING ERRCODE = 'no_data_found';
  END IF;

  v_reason := CASE pc.kind
    WHEN 'resolve_constraint'  THEN 'CONSTRAINT_RESOLVED_BY_USER'
    WHEN 'lift_hold'           THEN 'HOLD_LIFTED_BY_USER'
    WHEN 'remove_diet_rule'    THEN 'DIET_RULE_REMOVED_BY_USER'
    WHEN 'change_goal'         THEN 'GOAL_CHANGED_BY_USER'
    WHEN 'change_equipment'    THEN 'EQUIPMENT_CHANGED_BY_USER'
    WHEN 'end_supportive_mode' THEN 'SUPPORTIVE_MODE_ENDED_BY_USER' END;
  v_domain := CASE WHEN pc.kind = 'end_supportive_mode' THEN 'nutrition' ELSE 'training' END;

  -- The audit row comes first so the restriction lift can point at it.
  INSERT INTO coaching_events (user_id, trigger_type, trigger_ref, safety_level, primary_decision,
                               domain_decisions, context_hash, prompt_version, engine_version, rules_version)
  VALUES (v_user, 'confirm', pc.id, 'none', 'modify',
          jsonb_build_array(jsonb_build_object('domain', v_domain, 'decision', 'modify',
                                               'reason_codes', jsonb_build_array(v_reason))),
          'confirm:' || pc.id, 'n/a', p_engine_version, p_rules_version)
  RETURNING id INTO v_event;

  IF pc.kind = 'resolve_constraint' THEN
    v_lineage := (pc.payload->>'constraint_lineage_id')::uuid;
    UPDATE health_constraints h SET voided_at = now()
     WHERE h.lineage_id = v_lineage AND h.voided_at IS NULL AND h.user_id = v_user
    RETURNING h.id INTO v_old;
    IF v_old IS NULL THEN RAISE EXCEPTION 'constraint % has no current version', v_lineage; END IF;
    INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc,
                                    provoking_movements, status, onset_date, capture_method, supersedes_id)
    SELECT user_id, constraint_type, body_region, description_enc, provoking_movements,
           'resolved', onset_date, 'form', id
      FROM health_constraints WHERE id = v_old;
    UPDATE movement_restrictions m SET status = 'expired', lifted_at = now(), lifted_by_event_id = v_event
     WHERE m.constraint_id = v_lineage AND m.status = 'active' AND m.user_id = v_user;

  ELSIF pc.kind = 'lift_hold' THEN
    UPDATE movement_restrictions m SET status = 'expired', lifted_at = now(), lifted_by_event_id = v_event
     WHERE m.id = (pc.payload->>'restriction_id')::uuid AND m.status = 'active' AND m.user_id = v_user;
    IF NOT FOUND THEN RAISE EXCEPTION 'restriction is not active'; END IF;

  ELSIF pc.kind = 'remove_diet_rule' THEN
    v_lineage := (pc.payload->>'rule_lineage_id')::uuid;
    UPDATE diet_rules d SET voided_at = now()
     WHERE d.lineage_id = v_lineage AND d.voided_at IS NULL AND d.user_id = v_user
    RETURNING d.id INTO v_old;
    IF v_old IS NULL THEN RAISE EXCEPTION 'diet rule % has no current version', v_lineage; END IF;
    INSERT INTO diet_rules (user_id, rule_type, value, strictness, active, capture_method, supersedes_id)
    SELECT user_id, rule_type, value, strictness, false, 'form', id FROM diet_rules WHERE id = v_old;

  ELSIF pc.kind = 'change_goal' THEN
    v_lineage := (pc.payload->>'replaces_goal_lineage_id')::uuid;   -- optional
    IF v_lineage IS NOT NULL THEN
      UPDATE goals g SET voided_at = now()
       WHERE g.lineage_id = v_lineage AND g.voided_at IS NULL AND g.user_id = v_user
      RETURNING g.id INTO v_old;
    END IF;
    IF v_old IS NOT NULL THEN
      INSERT INTO goals (user_id, goal_type, priority, target_metric, target_value, target_unit,
                         target_date, status, started_on, ended_on, capture_method, supersedes_id)
      SELECT user_id, goal_type, priority, target_metric, target_value, target_unit,
             target_date, 'abandoned', started_on, current_date, 'form', id FROM goals WHERE id = v_old;
    END IF;
    INSERT INTO goals (user_id, goal_type, capture_method)
    VALUES (v_user, pc.payload->>'goal_type', 'form');

  ELSIF pc.kind = 'change_equipment' THEN
    SELECT f.id INTO v_old FROM profile_facts f
     WHERE f.user_id = v_user AND f.attribute = 'equipment' AND f.voided_at IS NULL
     ORDER BY f.recorded_at DESC LIMIT 1;
    UPDATE profile_facts f SET voided_at = now()
     WHERE f.user_id = v_user AND f.attribute = 'equipment' AND f.voided_at IS NULL;
    INSERT INTO profile_facts (user_id, attribute, value, capture_method, supersedes_id)
    VALUES (v_user, 'equipment', pc.payload->'equipment', 'form', v_old);

  ELSIF pc.kind = 'end_supportive_mode' THEN
    -- The card's conditions (no recent signal) were checked when it was offered; a signal since then
    -- voids it. The engine cannot mark the card used, so the check is here. The RAISE rolls back
    -- used_at and the audit row (the route answers 409).
    IF EXISTS (SELECT 1 FROM coaching_events e
                WHERE e.user_id = v_user AND e.occurred_at >= pc.created_at
                  AND e.domain_decisions @> '[{"reason_codes": ["DISORDERED_EATING_SIGNAL"]}]'::jsonb) THEN
      RAISE EXCEPTION 'a disordered-eating signal arrived after this card was offered';
    END IF;
    UPDATE users u SET nutrition_mode = 'standard'
     WHERE u.id = v_user AND u.nutrition_mode = 'supportive';
    IF NOT FOUND THEN RAISE EXCEPTION 'supportive mode is not on'; END IF;
  END IF;

  RETURN QUERY SELECT pc.kind, v_event;
END $$;
