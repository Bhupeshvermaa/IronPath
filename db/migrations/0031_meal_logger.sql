-- 0031: the meal logger, slice 1 (decided 22 Dec 2026): meals logged on the phone.
--
-- A phone meal is a food_logs row with its foods in food_log_items, saved in one transaction. The phone makes the id and
-- the idempotency key (offline, as for sets and cardio). A meal is never changed in place: an edit is a new row with
-- supersedes_id. Chat's meals stay as they are: raw_text, no foods, no key. A note, and a custom food name that the
-- safety or eating checks flag, are stored only encrypted (by the application).

ALTER TABLE food_logs ADD COLUMN idempotency_key text, ADD COLUMN notes_enc bytea;
ALTER TABLE food_logs ADD CONSTRAINT food_logs_key_unique UNIQUE (user_id, idempotency_key);
ALTER TABLE saved_meals ADD COLUMN idempotency_key text;                       -- for the saved meals of slice 3
ALTER TABLE saved_meals ADD CONSTRAINT saved_meals_key_unique UNIQUE (user_id, idempotency_key);

-- grams: the weight the amount stood for when it was logged, null when it is unknown. It is not an estimate of energy.
ALTER TABLE food_log_items ADD COLUMN position smallint, ADD COLUMN grams numeric(8,2), ADD COLUMN food_name_enc bytea,
  ALTER COLUMN food_name DROP NOT NULL;
ALTER TABLE food_log_items ADD CONSTRAINT food_log_items_name_chk CHECK (
  num_nonnulls(food_name, food_name_enc) = 1 AND (food_name_enc IS NULL OR food_id IS NULL));
ALTER TABLE food_log_items ADD CONSTRAINT food_log_items_amount_chk CHECK (
  (quantity IS NULL OR (quantity > 0 AND quantity <= 5000)) AND (grams IS NULL OR (grams > 0 AND grams <= 10000))
  AND (quantity IS NULL) = (unit IS NULL) AND (quantity IS NOT NULL OR quantity_provenance = 'estimate')
  AND (position IS NULL OR position BETWEEN 1 AND 100));

-- A copied meal or a saved meal must be the user's own. Row-level security hides another user's row, so it reads as none.
CREATE FUNCTION check_meal_links() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF (NEW.copied_from_log_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM public.food_logs WHERE id = NEW.copied_from_log_id AND user_id = NEW.user_id))
     OR (NEW.saved_meal_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM public.saved_meals WHERE id = NEW.saved_meal_id AND user_id = NEW.user_id)) THEN
    RAISE EXCEPTION 'food_logs: the copied or saved meal is not this user''s' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER food_logs_links BEFORE INSERT ON food_logs FOR EACH ROW EXECUTE FUNCTION check_meal_links();

-- Foods go only into a current meal, and into a phone meal only while it is being saved (recorded_at is the
-- transaction's time), so a saved meal never gains a food its id did not carry.
CREATE FUNCTION check_meal_item() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE m record;
BEGIN
  SELECT voided_at, idempotency_key, recorded_at INTO m FROM public.food_logs WHERE id = NEW.food_log_id;
  IF m.voided_at IS NOT NULL OR (m.idempotency_key IS NOT NULL AND m.recorded_at IS DISTINCT FROM now()) THEN
    RAISE EXCEPTION 'food_log_items: the meal is closed' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER food_log_items_open BEFORE INSERT ON food_log_items FOR EACH ROW EXECUTE FUNCTION check_meal_item();

-- Whatever voids a meal voids its foods with it, so none is left pointing at a removed meal.
CREATE FUNCTION void_meal_items() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  UPDATE public.food_log_items SET voided_at = NEW.voided_at WHERE food_log_id = NEW.id AND voided_at IS NULL;
  RETURN NULL;
END $$;
CREATE TRIGGER food_logs_void_items AFTER UPDATE OF voided_at ON food_logs
  FOR EACH ROW WHEN (OLD.voided_at IS NULL AND NEW.voided_at IS NOT NULL) EXECUTE FUNCTION void_meal_items();

-- workout_safety_event() (0028, 0030) also takes a meal as its reference, with the MEAL reasons.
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
     AND NOT EXISTS (SELECT 1 FROM cardio_sessions WHERE id = p_ref AND user_id = p_user)
     AND NOT EXISTS (SELECT 1 FROM food_logs WHERE id = p_ref AND user_id = p_user) THEN
    RAISE EXCEPTION 'workout_safety_event: unknown set, session, cardio entry or meal' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_hold IS NULL AND cardinality(v_eating) = 0 THEN
    RAISE EXCEPTION 'workout_safety_event: nothing to record' USING ERRCODE = 'check_violation';
  END IF;
  IF p_hold IS NOT NULL AND p_hold !~ ('^((SET|CARDIO)_(SEVERE|CHEST|HEAD)_PAIN|NOTE((,S1_[A-Z_]+)+(,NOTE_SEVERE_PAIN)?|,NOTE_SEVERE_PAIN)'
     || '|MEAL((,S1_[A-Z_]+)+(,MEAL_SEVERE_PAIN)?|,MEAL_SEVERE_PAIN))$') THEN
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
