-- Estimates, recommendations, restrictions, outcomes, weekly reviews, pending confirmations.

CREATE TABLE estimates (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        uuid NOT NULL REFERENCES users(id),
  estimate_type  text NOT NULL CHECK (estimate_type IN ('bmr','tdee_formula','tdee_adaptive','meal_nutrition','exercise_kcal','e1rm','readiness','projection')),
  subject_ref    uuid,
  value          numeric, low numeric, high numeric, unit text,
  value_json     jsonb,
  method         text NOT NULL,
  method_version text NOT NULL,
  inputs         jsonb NOT NULL,
  computed_at    timestamptz NOT NULL DEFAULT now(),
  valid_until    timestamptz,
  superseded_by  uuid REFERENCES estimates(id),
  event_id       uuid REFERENCES coaching_events(id),
  provenance     provenance NOT NULL DEFAULT 'estimate' CHECK (provenance = 'estimate'),
  CHECK ((value IS NOT NULL AND low IS NOT NULL AND high IS NOT NULL AND low <= value AND value <= high)
         OR value_json IS NOT NULL)
);
CREATE INDEX estimates_user_type_idx ON estimates (user_id, estimate_type, computed_at DESC)
  WHERE superseded_by IS NULL;
CREATE TRIGGER estimates_only_supersede BEFORE UPDATE ON estimates
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('superseded_by');
CREATE TRIGGER estimates_memory_index AFTER INSERT ON estimates
  FOR EACH ROW EXECUTE FUNCTION sync_memory_index('EST');

CREATE TABLE recommendations (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id),
  event_id            uuid NOT NULL REFERENCES coaching_events(id),
  domain              text NOT NULL CHECK (domain IN ('training','nutrition','cardio','recovery','tracking','referral','safety')),
  rec_type            text NOT NULL,
  payload             jsonb NOT NULL,
  rationale           text NOT NULL,
  based_on            uuid[] NOT NULL CHECK (cardinality(based_on) > 0),
  status              rec_status NOT NULL,
  valid_from          timestamptz NOT NULL DEFAULT now(),
  valid_until         timestamptz,
  supersedes_id       uuid REFERENCES recommendations(id),
  plan_id             uuid REFERENCES workout_plans(id),
  nutrition_target_id uuid REFERENCES nutrition_targets(id),
  responded_at        timestamptz,
  user_edit           jsonb,
  provenance          provenance NOT NULL DEFAULT 'recommendation' CHECK (provenance = 'recommendation')
);
CREATE INDEX recs_open_idx ON recommendations (user_id, domain) WHERE status IN ('proposed','active');
CREATE TRIGGER recommendations_status_only BEFORE UPDATE ON recommendations
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status','responded_at','user_edit','valid_until');
CREATE TRIGGER recommendations_memory_index AFTER INSERT ON recommendations
  FOR EACH ROW EXECUTE FUNCTION sync_memory_index('REC');

CREATE TABLE movement_restrictions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id),
  constraint_id uuid REFERENCES health_constraints(id),   -- the constraint's lineage_id
  pattern       text,                                     -- NULL = all training
  restriction   text NOT NULL CHECK (restriction IN ('safety_hold','avoid','pain_free_range_only','reduced_load')),
  reason_code   text NOT NULL,
  event_id      uuid NOT NULL REFERENCES coaching_events(id),
  status        rec_status NOT NULL,
  lifted_at     timestamptz,
  lifted_by_event_id uuid REFERENCES coaching_events(id),
  provenance    provenance NOT NULL DEFAULT 'recommendation' CHECK (provenance = 'recommendation')
);
CREATE INDEX restrictions_active_idx ON movement_restrictions (user_id) WHERE status = 'active';
CREATE TRIGGER restrictions_status_only BEFORE UPDATE ON movement_restrictions
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status','lifted_at','lifted_by_event_id');
CREATE TRIGGER restrictions_memory_index AFTER INSERT ON movement_restrictions
  FOR EACH ROW EXECUTE FUNCTION sync_memory_index('REC');

CREATE TABLE recommendation_outcomes (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id           uuid NOT NULL REFERENCES users(id),
  recommendation_id uuid NOT NULL REFERENCES recommendations(id),
  evaluated_at      timestamptz NOT NULL DEFAULT now(),
  adherence         text NOT NULL CHECK (adherence IN ('followed','partial','not_followed','unknown')),
  outcome           jsonb NOT NULL,
  evidence_ids      uuid[] NOT NULL,
  rules_version     text NOT NULL
);
CREATE TRIGGER outcomes_owner BEFORE INSERT ON recommendation_outcomes
  FOR EACH ROW EXECUTE FUNCTION check_child_user('recommendations','recommendation_id');
CREATE TRIGGER outcomes_immutable BEFORE UPDATE ON recommendation_outcomes
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates();

CREATE TABLE weekly_reviews (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id),
  week_start         date NOT NULL,
  snapshot           jsonb NOT NULL,
  summary_md         text NOT NULL,
  event_id           uuid NOT NULL REFERENCES coaching_events(id),
  recommendation_ids uuid[] NOT NULL DEFAULT '{}',
  status             text NOT NULL CHECK (status IN ('draft','delivered','acknowledged')),
  UNIQUE (user_id, week_start)
);
CREATE TRIGGER weekly_reviews_status_only BEFORE UPDATE ON weekly_reviews
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status');

-- Server-side store for Confirm cards (spec §0, "Saving facts from chat").
CREATE TABLE pending_confirmations (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- confirm_id
  user_id    uuid NOT NULL REFERENCES users(id),
  event_id   uuid NOT NULL REFERENCES coaching_events(id),
  kind       text NOT NULL CHECK (kind IN ('resolve_constraint','lift_hold','remove_diet_rule','change_goal','change_equipment')),
  payload    jsonb NOT NULL,
  expires_at timestamptz NOT NULL DEFAULT now() + interval '24 hours',
  used_at    timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX pending_confirmations_open_idx ON pending_confirmations (user_id) WHERE used_at IS NULL;
CREATE TRIGGER pending_confirmations_use_once BEFORE UPDATE ON pending_confirmations
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('used_at');

-- Late foreign keys
ALTER TABLE workout_sessions
  ADD CONSTRAINT ws_modified_by_rec_fk FOREIGN KEY (modified_by_rec_id) REFERENCES recommendations(id),
  ADD CONSTRAINT ws_readiness_est_fk   FOREIGN KEY (readiness_est_id)   REFERENCES estimates(id);
