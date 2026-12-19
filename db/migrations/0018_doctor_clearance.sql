-- The doctor-clearance step (spec §3 stage 5: "Any PAR-Q+ yes adds a doctor-clearance step before the first
-- plan"). Decided 19 Dec 2026: the user confirms a card. Chat offers one 'confirm_clearance' card per pending
-- parq_positive when the user says a doctor has checked or cleared them (stages.clearance_cards, the same
-- † policy as lift_hold: safety.may_offer_lift). Only confirming it resolves the parq_positive.
--
-- 1. the new card kind, and a card is used once only, before it expires; 2. resolve_parq_clearance(), the one
-- door that clears a PAR-Q+ yes; 3. apply_confirmation() from 0014 with one new branch that calls it; 4. a guard so
-- that nothing else can void or relax a pending parq_positive: not resolve_constraint, not a direct UPDATE or
-- INSERT by app_api.

ALTER TABLE pending_confirmations DROP CONSTRAINT pending_confirmations_kind_check,
  ADD CONSTRAINT pending_confirmations_kind_check CHECK (kind IN (
    'resolve_constraint','lift_hold','remove_diet_rule','change_goal','change_equipment','end_supportive_mode',
    'confirm_clearance'));

-- enforce_allowed_updates('used_at') (0006) lets used_at change at any time; app_api may update it (0008). A card
-- is spent once: used_at goes from NULL to now(), and only before the card expires.
CREATE FUNCTION enforce_card_used_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.used_at IS NOT NULL OR NEW.used_at IS DISTINCT FROM now() OR OLD.expires_at <= now() THEN
    RAISE EXCEPTION 'confirmation % is used or expired', OLD.id USING ERRCODE = 'no_data_found';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER pending_confirmations_spent_once BEFORE UPDATE OF used_at ON pending_confirmations
  FOR EACH ROW EXECUTE FUNCTION enforce_card_used_once();

-- ---------- 2. the one door ----------
-- SECURITY DEFINER, so the guard below (which accepts only the table owner) lets it through. It checks the caller's
-- user itself (the owner bypasses row-level security) and acts only in the transaction that spent a
-- confirm_clearance card for this lineage (apply_confirmation just did).
CREATE FUNCTION resolve_parq_clearance(p_lineage uuid) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  v_user uuid := current_app_user();
  v_old  uuid;
BEGIN
  IF v_user IS NULL OR NOT EXISTS (
       SELECT 1 FROM pending_confirmations p
        WHERE p.user_id = v_user AND p.kind = 'confirm_clearance' AND p.used_at = now()
          AND p.payload->>'constraint_lineage_id' = p_lineage::text) THEN
    RAISE EXCEPTION 'a PAR-Q+ yes is cleared only by a confirmed clearance card' USING ERRCODE = 'insufficient_privilege';
  END IF;
  UPDATE health_constraints h SET voided_at = now()
   WHERE h.lineage_id = p_lineage AND h.voided_at IS NULL AND h.user_id = v_user
     AND h.constraint_type = 'parq_positive' AND h.status <> 'resolved'
  RETURNING h.id INTO v_old;
  IF v_old IS NULL THEN RAISE EXCEPTION 'no clearance is pending for %', p_lineage; END IF;
  INSERT INTO health_constraints (user_id, constraint_type, body_region, description_enc,
                                  provoking_movements, status, onset_date, capture_method, supersedes_id)
  SELECT user_id, constraint_type, body_region, description_enc, provoking_movements,
         'resolved', onset_date, 'form', id
    FROM health_constraints WHERE id = v_old;
END $$;
REVOKE ALL ON FUNCTION resolve_parq_clearance(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION resolve_parq_clearance(uuid) TO app_api;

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
    v_lineage := (pc.payload->>'constraint_lineage_id')::uuid;
    -- status <> 'resolved': a second card for one already resolved raises (409) instead of resolving it again
    -- with a new time, which would end pain the user reported since (health.active_pain).
    UPDATE health_constraints h SET voided_at = now()
     WHERE h.lineage_id = v_lineage AND h.voided_at IS NULL AND h.user_id = v_user AND h.status <> 'resolved'
    RETURNING h.id INTO v_old;
    IF v_old IS NULL THEN RAISE EXCEPTION 'constraint % has no unresolved version', v_lineage; END IF;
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

  ELSIF pc.kind = 'confirm_clearance' THEN
    -- The user confirms that a doctor has cleared them after a PAR-Q+ yes: the parq_positive lineage the card
    -- names is resolved (void + insert). A card for one already resolved raises (409).
    PERFORM resolve_parq_clearance((pc.payload->>'constraint_lineage_id')::uuid);
  END IF;

  RETURN QUERY SELECT pc.kind, v_event;
END $$;

-- ---------- 4. the guard ----------
-- A pending parq_positive may be voided, or a non-active version of it inserted, only by the table owner: in
-- practice resolve_parq_clearance() (SECURITY DEFINER), or a migration. app_api and coach_engine are refused.
CREATE FUNCTION guard_parq_clearance() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF current_user <> (SELECT pg_get_userbyid(c.relowner) FROM pg_class c WHERE c.oid = 'public.health_constraints'::regclass) THEN
    RAISE EXCEPTION 'a PAR-Q+ yes is cleared only by a confirmed clearance card'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER parq_clearance_guard_void BEFORE UPDATE OF voided_at ON health_constraints
  FOR EACH ROW WHEN (OLD.constraint_type = 'parq_positive' AND OLD.status <> 'resolved'
                     AND OLD.voided_at IS NULL AND NEW.voided_at IS NOT NULL)
  EXECUTE FUNCTION guard_parq_clearance();
CREATE TRIGGER parq_clearance_guard_relax BEFORE INSERT ON health_constraints
  FOR EACH ROW WHEN (NEW.constraint_type = 'parq_positive' AND NEW.status <> 'active' AND NEW.supersedes_id IS NOT NULL)
  EXECUTE FUNCTION guard_parq_clearance();
