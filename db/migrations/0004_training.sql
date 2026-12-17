-- Exercise library, plans (recommendation or user-authored), sessions and sets (user_fact).

CREATE TABLE exercises (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name                  text UNIQUE NOT NULL,
  movement_pattern      text NOT NULL CHECK (movement_pattern IN ('horizontal_push','vertical_push','horizontal_pull','vertical_pull','squat','hinge','lunge','carry','core','isolation_upper','isolation_lower','conditioning')),
  load_type             text NOT NULL CHECK (load_type IN ('external','bodyweight','timed','band')),
  primary_muscles       text[] NOT NULL,
  secondary_muscles     text[] NOT NULL DEFAULT '{}',
  equipment             text[] NOT NULL,
  level                 text NOT NULL CHECK (level IN ('beginner','intermediate','advanced')),
  load_increment_kg     numeric(4,2),
  progression_next_id   uuid REFERENCES exercises(id),
  contraindication_tags text[] NOT NULL DEFAULT '{}',
  instructions          text NOT NULL,
  cues                  text[] NOT NULL DEFAULT '{}'
);

CREATE TABLE workout_plans (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id),
  version       integer NOT NULL,
  goal_id       uuid REFERENCES goals(id),          -- holds the goal's lineage_id
  split_type    text NOT NULL,
  status        rec_status NOT NULL,
  valid_from    date, valid_to date,
  rationale     text NOT NULL,
  supersedes_id uuid REFERENCES workout_plans(id),
  event_id      uuid REFERENCES coaching_events(id),
  provenance    provenance NOT NULL CHECK (provenance IN ('recommendation','user_fact')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, version)
);
CREATE UNIQUE INDEX one_active_plan ON workout_plans (user_id) WHERE status = 'active';
CREATE TRIGGER workout_plans_status_only BEFORE UPDATE ON workout_plans
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status','valid_to');
CREATE TRIGGER workout_plans_memory_index AFTER INSERT ON workout_plans
  FOR EACH ROW EXECUTE FUNCTION sync_memory_index();

CREATE TABLE plan_sessions (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id),
  plan_id     uuid NOT NULL REFERENCES workout_plans(id),
  day_of_week smallint CHECK (day_of_week BETWEEN 1 AND 7),
  name        text NOT NULL,
  position    smallint NOT NULL,
  est_minutes smallint
);
CREATE TRIGGER plan_sessions_owner BEFORE INSERT ON plan_sessions
  FOR EACH ROW EXECUTE FUNCTION check_child_user('workout_plans','plan_id');
CREATE TRIGGER plan_sessions_immutable BEFORE UPDATE ON plan_sessions
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates();

CREATE TABLE plan_exercises (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(id),
  plan_session_id uuid NOT NULL REFERENCES plan_sessions(id),
  exercise_id     uuid NOT NULL REFERENCES exercises(id),
  position        smallint NOT NULL,
  sets            smallint NOT NULL,
  rep_low         smallint,
  rep_high        smallint CHECK (rep_high >= rep_low),
  target_seconds  smallint,
  target_rir      smallint NOT NULL DEFAULT 2,
  rest_seconds    smallint NOT NULL,
  load_kg         numeric(6,2),
  substitute_ids  uuid[] NOT NULL DEFAULT '{}',
  notes           text,
  CHECK ((rep_low IS NOT NULL AND rep_high IS NOT NULL) OR target_seconds IS NOT NULL)
);
CREATE TRIGGER plan_exercises_owner BEFORE INSERT ON plan_exercises
  FOR EACH ROW EXECUTE FUNCTION check_child_user('plan_sessions','plan_session_id');
CREATE TRIGGER plan_exercises_immutable BEFORE UPDATE ON plan_exercises
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates();

CREATE TABLE workout_sessions (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- client UUIDv7 when offline
  user_id            uuid NOT NULL REFERENCES users(id),
  plan_session_id    uuid REFERENCES plan_sessions(id),
  modified_by_rec_id uuid,                     -- FK added in 0006
  readiness_est_id   uuid,                     -- FK added in 0006
  started_at         timestamptz NOT NULL,
  ended_at           timestamptz,
  status             text NOT NULL CHECK (status IN ('in_progress','completed','abandoned')),
  session_rpe        smallint CHECK (session_rpe BETWEEN 1 AND 10),
  location           text,
  notes              text,
  idempotency_key    text,
  UNIQUE (user_id, idempotency_key)
);
SELECT add_fact_envelope('workout_sessions');

CREATE TABLE session_exercises (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id),
  session_id          uuid NOT NULL REFERENCES workout_sessions(id),
  exercise_id         uuid NOT NULL REFERENCES exercises(id),
  plan_exercise_id    uuid REFERENCES plan_exercises(id),
  substituted_for_id  uuid REFERENCES exercises(id),
  substitution_reason text CHECK (substitution_reason IN ('pain','equipment','preference','coach')),
  position            smallint NOT NULL
);
SELECT add_fact_envelope('session_exercises');
CREATE TRIGGER session_exercises_owner BEFORE INSERT ON session_exercises
  FOR EACH ROW EXECUTE FUNCTION check_child_user('workout_sessions','session_id');

CREATE TABLE exercise_sets (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),   -- client UUIDv7 when offline
  user_id             uuid NOT NULL REFERENCES users(id),
  session_exercise_id uuid NOT NULL REFERENCES session_exercises(id),
  set_index           smallint NOT NULL,
  is_warmup           boolean NOT NULL DEFAULT false,
  load_kg             numeric(6,2),
  reps                smallint,
  duration_seconds    smallint,
  rir                 smallint CHECK (rir BETWEEN 0 AND 5),
  completed           boolean NOT NULL DEFAULT true,
  pain_score          smallint CHECK (pain_score BETWEEN 0 AND 10),
  pain_region         text,
  idempotency_key     text,
  UNIQUE (user_id, idempotency_key)
);
SELECT add_fact_envelope('exercise_sets');
CREATE TRIGGER exercise_sets_owner BEFORE INSERT ON exercise_sets
  FOR EACH ROW EXECUTE FUNCTION check_child_user('session_exercises','session_exercise_id');

CREATE TABLE cardio_sessions (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id),
  workout_session_id uuid REFERENCES workout_sessions(id),
  modality           text NOT NULL CHECK (modality IN ('walk','incline_walk','run','cycle','swim','cross_trainer','stair','other')),
  started_at         timestamptz NOT NULL,
  duration_min       numeric(5,1) NOT NULL,
  distance_km        numeric(6,2),
  incline_pct        numeric(4,1),
  speed_kmh          numeric(4,1),
  intensity          text CHECK (intensity IN ('easy','moderate','hard'))
);
SELECT add_fact_envelope('cardio_sessions');
