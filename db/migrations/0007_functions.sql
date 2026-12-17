-- record_extracted_fact(): the only door for facts extracted from chat (spec §2 Enforcement).
-- apply_confirmation():   commits a stored Confirm-card payload (spec §0, "Saving facts from chat").

CREATE FUNCTION current_app_user() RETURNS uuid LANGUAGE sql STABLE AS $$
  SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
$$;

CREATE FUNCTION record_extracted_fact(
  p_user_id uuid, p_table text, p_payload jsonb, p_message_id uuid, p_span text
) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  -- Daily logs and new restrictions only. Relaxations and resets go through Confirm.
  allowlist constant text[] := ARRAY['measurements','recovery_logs','symptom_reports','cardio_sessions',
                                     'food_logs','profile_facts','diet_rules','health_constraints','supplements'];
  forced    constant text[] := ARRAY['id','user_id','provenance','capture_method','source_message_id',
                                     'source_span','lineage_id','supersedes_id','voided_at','recorded_at'];
  v_content text;
  v_payload jsonb;
  v_cols    text;
  v_unknown text;
  v_id      uuid;
BEGIN
  IF p_user_id IS DISTINCT FROM current_app_user() THEN
    RAISE EXCEPTION 'record_extracted_fact: user mismatch' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT p_table = ANY (allowlist) THEN
    RAISE EXCEPTION 'record_extracted_fact: table % not allowed', p_table USING ERRCODE = 'insufficient_privilege';
  END IF;

  SELECT content INTO v_content FROM coaching_messages
   WHERE id = p_message_id AND user_id = p_user_id AND role = 'user';
  IF v_content IS NULL THEN
    RAISE EXCEPTION 'record_extracted_fact: source message not found';
  END IF;
  IF p_span IS NULL OR length(p_span) = 0 OR strpos(lower(v_content), lower(p_span)) = 0 THEN
    RAISE EXCEPTION 'record_extracted_fact: span is not in the source message' USING ERRCODE = 'check_violation';
  END IF;

  -- Plausible ranges (spec §1A S3). The API validates profile values against JSON Schema first.
  IF p_table = 'measurements' THEN
    IF (p_payload->>'metric') = 'body_weight' AND NOT ((p_payload->>'value')::numeric BETWEEN 25 AND 350) THEN
      RAISE EXCEPTION 'implausible body weight' USING ERRCODE = 'check_violation';
    ELSIF (p_payload->>'metric') = 'waist' AND NOT ((p_payload->>'value')::numeric BETWEEN 40 AND 250) THEN
      RAISE EXCEPTION 'implausible waist' USING ERRCODE = 'check_violation';
    END IF;
  ELSIF p_table = 'recovery_logs' AND (p_payload ? 'sleep_hours')
        AND NOT ((p_payload->>'sleep_hours')::numeric BETWEEN 0 AND 16) THEN
    RAISE EXCEPTION 'implausible sleep hours' USING ERRCODE = 'check_violation';
  ELSIF p_table IN ('health_constraints','diet_rules') AND (p_payload ? 'status' OR p_payload ? 'active') THEN
    -- Extraction may only add restrictions, never relax one.
    IF coalesce(p_payload->>'status', 'active') = 'resolved' OR coalesce(p_payload->>'active', 'true') = 'false' THEN
      RAISE EXCEPTION 'relaxing a restriction needs Confirm' USING ERRCODE = 'insufficient_privilege';
    END IF;
  END IF;

  v_payload := (p_payload - forced) || jsonb_build_object(
    'user_id', p_user_id, 'capture_method', 'chat_extraction',
    'source_message_id', p_message_id, 'source_span', p_span);

  -- A profile attribute keeps one current lineage: a new value supersedes the old one.
  -- Equipment and training location are plan resets, so they need Confirm.
  IF p_table = 'profile_facts' THEN
    IF p_payload->>'attribute' IN ('equipment','training_location') THEN
      RAISE EXCEPTION 'changing % needs Confirm', p_payload->>'attribute' USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT f.id INTO v_id FROM public.profile_facts f
     WHERE f.user_id = p_user_id AND f.attribute = p_payload->>'attribute' AND f.voided_at IS NULL
     ORDER BY f.recorded_at DESC LIMIT 1;
    IF v_id IS NOT NULL THEN
      UPDATE public.profile_facts SET voided_at = now() WHERE id = v_id;
      v_payload := v_payload || jsonb_build_object('supersedes_id', v_id);
    END IF;
    v_id := NULL;
  END IF;

  SELECT string_agg(k, ', ') INTO v_unknown
    FROM jsonb_object_keys(v_payload) k
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a
                      WHERE a.attrelid = format('public.%I', p_table)::regclass
                        AND a.attname = k AND a.attnum > 0 AND NOT a.attisdropped);
  IF v_unknown IS NOT NULL THEN
    RAISE EXCEPTION 'record_extracted_fact: unknown columns for %: %', p_table, v_unknown;
  END IF;

  SELECT string_agg(quote_ident(k), ', ') INTO v_cols FROM jsonb_object_keys(v_payload) k;
  EXECUTE format('INSERT INTO public.%I (%s) SELECT %s FROM jsonb_populate_record(NULL::public.%I, $1) RETURNING id',
                 p_table, v_cols, v_cols, p_table)
    INTO v_id USING v_payload;
  RETURN v_id;
END $$;

-- Runs as the caller (app_api), so RLS and grants apply. Commits the stored payload only.
CREATE FUNCTION apply_confirmation(p_confirm_id uuid, p_engine_version text, p_rules_version text)
  RETURNS TABLE (kind text, event_id uuid)
  LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
DECLARE
  pc        pending_confirmations%ROWTYPE;
  v_user    uuid := current_app_user();
  v_event   uuid;
  v_old     uuid;
  v_lineage uuid;
  v_reason  text;
BEGIN
  UPDATE pending_confirmations p SET used_at = now()
   WHERE p.id = p_confirm_id AND p.user_id = v_user AND p.used_at IS NULL AND p.expires_at > now()
  RETURNING p.* INTO pc;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'confirmation % is unknown, used or expired', p_confirm_id USING ERRCODE = 'no_data_found';
  END IF;

  v_reason := CASE pc.kind
    WHEN 'resolve_constraint' THEN 'CONSTRAINT_RESOLVED_BY_USER'
    WHEN 'lift_hold'          THEN 'HOLD_LIFTED_BY_USER'
    WHEN 'remove_diet_rule'   THEN 'DIET_RULE_REMOVED_BY_USER'
    WHEN 'change_goal'        THEN 'GOAL_CHANGED_BY_USER'
    WHEN 'change_equipment'   THEN 'EQUIPMENT_CHANGED_BY_USER' END;

  -- The audit row comes first so the restriction lift can point at it.
  INSERT INTO coaching_events (user_id, trigger_type, trigger_ref, safety_level, primary_decision,
                               domain_decisions, context_hash, prompt_version, engine_version, rules_version)
  VALUES (v_user, 'confirm', pc.id, 'none', 'modify',
          jsonb_build_array(jsonb_build_object('domain', 'training', 'decision', 'modify',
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
  END IF;

  RETURN QUERY SELECT pc.kind, v_event;
END $$;
