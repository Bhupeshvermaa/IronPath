-- 0025: a Confirm card can change where the user trains, apart from their home equipment. Decided 22 Dec 2026: the card
-- for "I train at the gym now" stored the place as the equipment and never changed training_location.
-- apply_confirmation() is 0022's with a new change_equipment branch and its reason code; nothing else changes.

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
  v_resolved int := 0;
  v_attr    text;
  v_value   jsonb;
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
    WHEN 'change_equipment'    THEN CASE WHEN pc.payload ? 'training_location' THEN 'LOCATION_CHANGED_BY_USER'
                                         ELSE 'EQUIPMENT_CHANGED_BY_USER' END
    WHEN 'end_supportive_mode' THEN 'SUPPORTIVE_MODE_ENDED_BY_USER'
    WHEN 'confirm_clearance'   THEN 'CLEARANCE_CONFIRMED_BY_USER' END;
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
    -- Every constraint the card lists (a card from before 0022 names one). status <> 'resolved': one already
    -- resolved is skipped, never resolved again with a new time, which would end pain the user reported since
    -- (health.active_pain); with none left to resolve the card raises (409).
    FOR v_lineage IN
      SELECT DISTINCT e.value::uuid FROM jsonb_array_elements_text(
        coalesce(pc.payload->'constraint_lineage_ids', jsonb_build_array(pc.payload->'constraint_lineage_id'))) e
       ORDER BY 1
    LOOP
      UPDATE health_constraints h SET voided_at = now()
       WHERE h.lineage_id = v_lineage AND h.voided_at IS NULL AND h.user_id = v_user AND h.status <> 'resolved'
      RETURNING h.id INTO v_old;
      CONTINUE WHEN v_old IS NULL;
      v_resolved := v_resolved + 1;
      INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc,
                                      provoking_movements, status, onset_date, capture_method, supersedes_id)
      SELECT user_id, constraint_type, body_region, description_enc, provoking_movements,
             'resolved', onset_date, 'form', id
        FROM health_constraints WHERE id = v_old;
      UPDATE movement_restrictions m SET status = 'expired', lifted_at = now(), lifted_by_event_id = v_event
       WHERE m.constraint_id = v_lineage AND m.status = 'active' AND m.user_id = v_user;
    END LOOP;
    IF v_resolved = 0 THEN RAISE EXCEPTION 'the card names no unresolved constraint'; END IF;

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
    -- One field per card: where the user trains, or the equipment they have at home. Anything else (a card from before
    -- 0025 holds {"equipment": "gym"}) raises, so nothing is saved and the card stays unused (409).
    v_attr  := CASE WHEN pc.payload ? 'training_location' THEN 'training_location' ELSE 'equipment' END;
    v_value := pc.payload->v_attr;
    IF (SELECT count(*) FROM jsonb_object_keys(pc.payload)) <> 1 OR NOT coalesce(CASE
         WHEN v_attr = 'training_location' THEN v_value IN ('"gym"', '"home"', '"both"')
         WHEN jsonb_typeof(v_value) = 'array' THEN jsonb_array_length(v_value) > 0
              AND NOT v_value ?| ARRAY['gym', 'home', 'both']
              AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(v_value) e
                               WHERE jsonb_typeof(e.value) <> 'string' OR btrim(e.value #>> '{}') = '')
       END, false) THEN
      RAISE EXCEPTION 'the card holds no readable training place or equipment';
    END IF;
    SELECT f.id INTO v_old FROM profile_facts f
     WHERE f.user_id = v_user AND f.attribute = v_attr AND f.voided_at IS NULL
     ORDER BY f.recorded_at DESC LIMIT 1;
    UPDATE profile_facts f SET voided_at = now()
     WHERE f.user_id = v_user AND f.attribute = v_attr AND f.voided_at IS NULL;
    INSERT INTO profile_facts (user_id, attribute, value, capture_method, supersedes_id)
    VALUES (v_user, v_attr, v_value, 'form', v_old);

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

  ELSIF pc.kind = 'confirm_clearance' THEN
    -- The user confirms that a doctor has cleared them after a PAR-Q+ yes: the parq_positive lineage the card
    -- names is resolved (void + insert). A card for one already resolved raises (409).
    PERFORM resolve_parq_clearance((pc.payload->>'constraint_lineage_id')::uuid);
  END IF;

  RETURN QUERY SELECT pc.kind, v_event;
END $$;
