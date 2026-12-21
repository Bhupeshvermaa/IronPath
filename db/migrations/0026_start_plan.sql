-- 0026: adjusting targets and starting the plan (onboarding stage 6, slice 4, decided 22 Dec 2026).
-- A plan or nutrition target has one recommendation, and the two always have the same status. Starting sets both
-- active in one transaction; adjusting marks the coach's recommendation `modified` and puts a new pair in its place.

-- 1. The day a plan or target starts: set once, by the app role, together with status = 'active'.
DROP TRIGGER workout_plans_status_only ON workout_plans;
CREATE TRIGGER workout_plans_status_only BEFORE UPDATE ON workout_plans
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status','valid_from','valid_to');
DROP TRIGGER nutrition_targets_status_only ON nutrition_targets;
CREATE TRIGGER nutrition_targets_status_only BEFORE UPDATE ON nutrition_targets
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status','valid_from','valid_to');

CREATE FUNCTION enforce_start_date() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.valid_from IS DISTINCT FROM OLD.valid_from
     AND NOT (OLD.valid_from IS NULL AND OLD.status = 'proposed' AND NEW.status = 'active') THEN
    RAISE EXCEPTION '%.valid_from is set once, when it starts', TG_TABLE_NAME USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER workout_plans_start_date BEFORE UPDATE ON workout_plans
  FOR EACH ROW EXECUTE FUNCTION enforce_start_date();
CREATE TRIGGER nutrition_targets_start_date BEFORE UPDATE ON nutrition_targets
  FOR EACH ROW EXECUTE FUNCTION enforce_start_date();
GRANT UPDATE (valid_from) ON workout_plans, nutrition_targets TO app_api;

-- 2. Adjusting writes the new target (the engine's) and the user's edit in one transaction.
GRANT UPDATE (responded_at, user_edit) ON recommendations TO coach_engine;

-- 3. Proposals made before they had a recommendation can never be started: they are worked out again.
UPDATE workout_plans SET status = 'expired' WHERE status = 'proposed' AND provenance = 'recommendation';
UPDATE nutrition_targets SET status = 'expired' WHERE status = 'proposed';

-- 4. One recommendation for each, and never a different status once the transaction ends, whatever wrote it.
CREATE UNIQUE INDEX one_rec_per_plan ON recommendations (plan_id) WHERE plan_id IS NOT NULL;
CREATE UNIQUE INDEX one_rec_per_target ON recommendations (nutrition_target_id) WHERE nutrition_target_id IS NOT NULL;
ALTER TABLE recommendations ADD CONSTRAINT recommendations_one_link CHECK (num_nonnulls(plan_id, nutrition_target_id) <= 1);

-- Deferred, so it reads the rows as they are at commit (NEW may be older). Runs as the caller, under its row security.
CREATE FUNCTION check_linked_status() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE bad uuid;
BEGIN
  SELECT r.id INTO bad
    FROM recommendations r
    LEFT JOIN workout_plans p ON p.id = r.plan_id
    LEFT JOIN nutrition_targets t ON t.id = r.nutrition_target_id
   WHERE NEW.id IN (r.id, r.plan_id, r.nutrition_target_id)
     AND (r.plan_id IS NOT NULL OR r.nutrition_target_id IS NOT NULL)
     AND NOT coalesce(r.user_id = coalesce(p.user_id, t.user_id)
                      AND (r.status = coalesce(p.status, t.status)
                           OR (r.status = 'modified' AND t.status = 'superseded')), false)
   LIMIT 1;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'recommendation % does not have the status of its plan or target', bad USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER recommendations_linked_status AFTER INSERT OR UPDATE ON recommendations
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_linked_status();
CREATE CONSTRAINT TRIGGER workout_plans_linked_status AFTER UPDATE ON workout_plans
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_linked_status();
CREATE CONSTRAINT TRIGGER nutrition_targets_linked_status AFTER UPDATE ON nutrition_targets
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_linked_status();
