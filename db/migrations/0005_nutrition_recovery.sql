-- Foods, saved meals, food logs (user_fact), nutrition targets (recommendation),
-- supplements and recovery logs (user_fact).

CREATE TABLE foods (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name            text NOT NULL,
  aliases         text[] NOT NULL DEFAULT '{}',
  source          text NOT NULL CHECK (source IN ('cooked_staples','ifct_2017','usda_fdc','label','custom')),
  source_ref      text,                     -- e.g. FDC id or label reference
  per_100g        jsonb NOT NULL,           -- {"kcal":..,"protein_g":..,"carbs_g":..,"fat_g":..,"fibre_g":..}
  household_units jsonb NOT NULL DEFAULT '{}',
  recipe_basis    jsonb                     -- cooked staples: oil/ghee per serving, water ratio
);
-- v0.9 rule (spec §4): no row with source = 'ifct_2017' until ICMR-NIN permission is in writing.
CREATE INDEX foods_name_idx ON foods (lower(name));

CREATE TABLE saved_meals (
  id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id),
  name    text NOT NULL,
  items   jsonb NOT NULL            -- [{"food_id":..,"food_name":..,"quantity":..,"unit":..}]
  -- last used = latest food_logs.eaten_at with this saved_meal_id
);
SELECT add_fact_envelope('saved_meals');

CREATE TABLE food_logs (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id),
  eaten_at           timestamptz NOT NULL,
  local_date         date NOT NULL,
  meal_slot          text CHECK (meal_slot IN ('breakfast','lunch','dinner','snack','pre_workout','post_workout')),
  raw_text           text,
  saved_meal_id      uuid REFERENCES saved_meals(id),
  copied_from_log_id uuid REFERENCES food_logs(id)
);
SELECT add_fact_envelope('food_logs');
CREATE INDEX food_logs_day_idx ON food_logs (user_id, local_date) WHERE voided_at IS NULL;

CREATE TABLE food_log_items (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             uuid NOT NULL REFERENCES users(id),
  food_log_id         uuid NOT NULL REFERENCES food_logs(id),
  food_id             uuid REFERENCES foods(id),
  food_name           text NOT NULL,
  quantity            numeric(7,2),
  unit                text,
  quantity_provenance provenance NOT NULL CHECK (quantity_provenance IN ('user_fact','estimate')),
  preparation         text
);
SELECT add_fact_envelope('food_log_items');
CREATE TRIGGER food_log_items_owner BEFORE INSERT ON food_log_items
  FOR EACH ROW EXECUTE FUNCTION check_child_user('food_logs','food_log_id');

CREATE TABLE nutrition_targets (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id),
  kcal               integer NOT NULL,
  protein_g          integer NOT NULL,
  fat_g              integer NOT NULL,
  carbs_g            integer NOT NULL,
  fibre_g            integer,
  steps_per_day      integer,
  floor_applied      boolean NOT NULL,
  basis_estimate_ids uuid[] NOT NULL,
  rationale          text NOT NULL,
  status             rec_status NOT NULL,
  valid_from         date, valid_to date,
  supersedes_id      uuid REFERENCES nutrition_targets(id),
  event_id           uuid REFERENCES coaching_events(id),
  provenance         provenance NOT NULL DEFAULT 'recommendation' CHECK (provenance = 'recommendation')
);
CREATE UNIQUE INDEX one_active_target ON nutrition_targets (user_id) WHERE status = 'active';
CREATE TRIGGER nutrition_targets_status_only BEFORE UPDATE ON nutrition_targets
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates('status','valid_to');
CREATE TRIGGER nutrition_targets_memory_index AFTER INSERT ON nutrition_targets
  FOR EACH ROW EXECUTE FUNCTION sync_memory_index('REC');

CREATE TABLE supplements (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id),
  product_name     text NOT NULL,
  compound         text NOT NULL,
  dose_amount      numeric, dose_unit text,
  elemental_amount numeric, elemental_unit text,
  timing           text,
  status           text NOT NULL CHECK (status IN ('taking','stopped','declined','considering')),
  label_verified   boolean NOT NULL DEFAULT false
);
SELECT add_fact_envelope('supplements');

CREATE TABLE recovery_logs (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id),
  local_date       date NOT NULL,
  sleep_hours      numeric(3,1) CHECK (sleep_hours BETWEEN 0 AND 24),
  sleep_quality    smallint CHECK (sleep_quality BETWEEN 1 AND 5),
  sleep_fragmented boolean,
  bed_time time, wake_time time,
  energy           smallint CHECK (energy BETWEEN 1 AND 5),
  stress           smallint CHECK (stress BETWEEN 1 AND 5),
  notes            text
);
SELECT add_fact_envelope('recovery_logs');
