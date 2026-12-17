-- Profile, goals, diet rules, constraints, symptoms, measurements (all user_fact).

CREATE TABLE profile_attributes (
  key          text PRIMARY KEY,
  value_schema jsonb NOT NULL,       -- JSON Schema; validated by the API and the extractor
  sensitive    boolean NOT NULL DEFAULT false
);

CREATE TABLE profile_facts (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        uuid NOT NULL REFERENCES users(id),
  attribute      text NOT NULL REFERENCES profile_attributes(key),
  value          jsonb NOT NULL,
  effective_from date NOT NULL DEFAULT current_date
);
SELECT add_fact_envelope('profile_facts');

CREATE TABLE goals (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       uuid NOT NULL REFERENCES users(id),
  goal_type     text NOT NULL CHECK (goal_type IN ('fat_loss','recomposition','muscle_gain','strength','endurance','general_fitness')),
  priority      smallint NOT NULL DEFAULT 1,
  target_metric text, target_value numeric, target_unit text, target_date date,
  status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','achieved','abandoned')),
  started_on    date NOT NULL DEFAULT current_date,
  ended_on      date
);
SELECT add_fact_envelope('goals');

CREATE TABLE diet_rules (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id),
  rule_type  text NOT NULL CHECK (rule_type IN ('pattern','weekday_pattern','exclude_food','allergy','intolerance','like','dislike')),
  value      jsonb NOT NULL,
  strictness text NOT NULL CHECK (strictness IN ('medical','strict','preference')),
  active     boolean NOT NULL DEFAULT true
);
SELECT add_fact_envelope('diet_rules');

CREATE TABLE health_constraints (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id),
  constraint_type     text NOT NULL CHECK (constraint_type IN ('injury','pain','condition','pregnancy','medication_flag','parq_positive')),
  body_region         text,
  description_enc     bytea NOT NULL,           -- encrypted by the application
  provoking_movements text[] NOT NULL DEFAULT '{}',
  status              text NOT NULL CHECK (status IN ('active','improving','resolved')),
  onset_date          date
);
SELECT add_fact_envelope('health_constraints');

CREATE TABLE symptom_reports (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         uuid NOT NULL REFERENCES users(id),
  constraint_id   uuid REFERENCES health_constraints(id),   -- holds the constraint's lineage_id
  reported_at     timestamptz NOT NULL,
  body_region     text NOT NULL,
  kind            text NOT NULL CHECK (kind IN ('doms','pain','stiffness','systemic')),
  intensity       smallint CHECK (intensity BETWEEN 0 AND 10),
  description_enc bytea,
  red_flag_codes  text[] NOT NULL DEFAULT '{}'
);
SELECT add_fact_envelope('symptom_reports');

CREATE TABLE measurements (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL REFERENCES users(id),
  metric      text NOT NULL CHECK (metric IN ('body_weight','waist','hip','chest','arm','thigh','neck','steps','resting_hr')),
  value       numeric(8,2) NOT NULL,
  unit        text NOT NULL CHECK (unit IN ('kg','cm','count','bpm')),
  measured_at timestamptz NOT NULL,
  local_date  date NOT NULL,
  series      weight_series,
  conditions  jsonb NOT NULL DEFAULT '{}',
  CHECK (metric <> 'body_weight' OR series IS NOT NULL)
);
SELECT add_fact_envelope('measurements');
CREATE INDEX measurements_series_idx
  ON measurements (user_id, metric, series, measured_at DESC) WHERE voided_at IS NULL;

-- Current-version views: the non-voided row of each lineage. security_invoker keeps RLS
-- in force (a plain view runs as its owner and would bypass row-level security).
CREATE VIEW profile_current WITH (security_invoker = true) AS
  SELECT DISTINCT ON (user_id, attribute) *
  FROM profile_facts WHERE voided_at IS NULL
  ORDER BY user_id, attribute, effective_from DESC, recorded_at DESC;
