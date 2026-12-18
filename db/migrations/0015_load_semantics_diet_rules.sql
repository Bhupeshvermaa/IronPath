-- One meaning for load_kg, loads a user can actually pick, the missing exercises, and diet rules
-- with a fixed shape.
--
-- load_kg is always the TOTAL external weight in kg: bar plus plates, both dumbbells together, or the
-- pinned stack. How many dumbbells an exercise uses is part of the exercise (exercises.implement_count),
-- never asked per set: the weight in each hand is load_kg / implement_count, so a 2-dumbbell step-up
-- with 7.5 kg in each hand is load_kg 15. A one-dumbbell version is its own exercise.
-- load_unit is how the equipment is marked; load_kg itself is never in pounds.
-- Some stacks show only slab numbers (1, 2, 3 ...). Their weight is unknown, so it is never guessed: the
-- set stores load_unit 'slab' and stack_slab, with load_kg empty.

ALTER TABLE exercises ADD COLUMN load_mode text
  CHECK (load_mode IN ('barbell','dumbbell','stack','pack'));
ALTER TABLE exercises ADD COLUMN implement_count smallint
  CHECK (implement_count IN (1,2));

UPDATE exercises SET load_mode = 'barbell'  WHERE name IN ('Barbell bench press','Barbell back squat','Romanian deadlift');
UPDATE exercises SET load_mode = 'stack'    WHERE name = 'Lat pulldown';
UPDATE exercises SET load_mode = 'pack'     WHERE name = 'Backpack row';
UPDATE exercises SET load_mode = 'dumbbell', implement_count = 2 WHERE name = 'Dumbbell bench press';
UPDATE exercises SET load_mode = 'dumbbell', implement_count = 1 WHERE name = 'Goblet squat';

ALTER TABLE exercises ADD CONSTRAINT exercises_load_mode_chk
  CHECK ((load_type = 'external') = (load_mode IS NOT NULL));
ALTER TABLE exercises ADD CONSTRAINT exercises_implement_count_chk
  CHECK ((load_mode IS NOT DISTINCT FROM 'dumbbell') = (implement_count IS NOT NULL));

-- Increments that exist on the equipment. Dumbbell increments are per dumbbell.
UPDATE exercises SET load_increment_kg = 2.5 WHERE load_mode = 'dumbbell';
UPDATE exercises SET load_increment_kg = 5.0 WHERE load_mode = 'stack';
COMMENT ON COLUMN exercises.load_increment_kg IS
  'kg added at a progression: per dumbbell for load_mode dumbbell, otherwise on the total. The engine then picks the nearest heavier load the equipment has.';

-- Exercises the logger screens use. Contraindication tags are a † item (physiotherapist sign-off).
INSERT INTO exercises (name, movement_pattern, load_type, load_mode, implement_count, primary_muscles, secondary_muscles, equipment, level, load_increment_kg, contraindication_tags, instructions) VALUES
  ('Leg curl',                     'isolation_lower', 'external',   'stack',    NULL, '{hamstrings}',   '{calves}', '{leg_curl_machine}',  'beginner', 5.0,  '{}', 'Line the knee up with the machine''s pivot; curl smoothly, lower slowly.'),
  ('Standing calf raise',          'isolation_lower', 'bodyweight', NULL,       NULL, '{calves}',       '{}',       '{none}',              'beginner', NULL, '{}', 'Hold a wall for balance; rise onto the toes, pause, lower slowly.'),
  ('Machine calf raise',           'isolation_lower', 'external',   'stack',    NULL, '{calves}',       '{}',       '{calf_raise_machine}','beginner', 5.0,  '{}', 'Balls of the feet on the plate; full rise, pause, lower slowly.'),
  ('Dumbbell step-up to low box',  'lunge',           'external',   'dumbbell', 2,    '{quads,glutes}', '{}',       '{dumbbells,box}',     'beginner', 2.5,  '{}', 'A dumbbell in each hand; whole foot on the box, drive through the heel. Count reps for each leg.');

UPDATE exercises SET progression_next_id = (SELECT id FROM exercises WHERE name = 'Machine calf raise')
 WHERE name = 'Standing calf raise';
UPDATE exercises SET progression_next_id = (SELECT id FROM exercises WHERE name = 'Dumbbell step-up to low box')
 WHERE name = 'Step-up to low box';

COMMENT ON COLUMN exercises.implement_count IS
  'Dumbbells held, for load_mode dumbbell. Do not change it once sets are logged (it would change what they mean): add a new exercise.';

ALTER TABLE exercise_sets  ADD COLUMN load_unit text NOT NULL DEFAULT 'kg' CHECK (load_unit IN ('kg','lb','slab'));
ALTER TABLE exercise_sets  ADD COLUMN stack_slab smallint CHECK (stack_slab BETWEEN 1 AND 50);
ALTER TABLE plan_exercises ADD COLUMN stack_slab smallint CHECK (stack_slab BETWEEN 1 AND 50);
ALTER TABLE exercise_sets  ADD CONSTRAINT exercise_sets_slab_chk
  CHECK ((load_unit = 'slab') = (stack_slab IS NOT NULL) AND (stack_slab IS NULL OR load_kg IS NULL));
ALTER TABLE plan_exercises ADD CONSTRAINT plan_exercises_slab_chk CHECK (stack_slab IS NULL OR load_kg IS NULL);
ALTER TABLE plan_exercises ADD CONSTRAINT plan_exercises_load_chk CHECK (load_kg > 0);
ALTER TABLE exercise_sets  ADD CONSTRAINT exercise_sets_load_chk  CHECK (load_kg > 0);

COMMENT ON COLUMN plan_exercises.load_kg IS 'Total external weight in kg (both dumbbells together). NULL = no load.';
COMMENT ON COLUMN exercise_sets.load_kg IS 'Total external weight in kg (both dumbbells together). NULL = no load, or unknown when load_unit is slab.';
COMMENT ON COLUMN exercise_sets.load_unit IS 'How the equipment is marked. load_kg is kg whatever this says; slab = numbers only, weight unknown.';
COMMENT ON COLUMN exercise_sets.stack_slab IS 'The slab the pin was in, counted from the top, when the stack shows numbers only.';

-- Only a machine with a stack has slabs.
CREATE FUNCTION check_stack_slab() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  v_mode text;
BEGIN
  IF TG_TABLE_NAME = 'exercise_sets' THEN
    SELECT e.load_mode INTO v_mode FROM public.session_exercises se
      JOIN public.exercises e ON e.id = se.exercise_id WHERE se.id = NEW.session_exercise_id;
  ELSE
    SELECT e.load_mode INTO v_mode FROM public.exercises e WHERE e.id = NEW.exercise_id;
  END IF;
  IF v_mode IS DISTINCT FROM 'stack' THEN
    RAISE EXCEPTION '%: stack_slab is only for a machine with a weight stack', TG_TABLE_NAME USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER exercise_sets_slab BEFORE INSERT ON exercise_sets
  FOR EACH ROW WHEN (NEW.stack_slab IS NOT NULL) EXECUTE FUNCTION check_stack_slab();
CREATE TRIGGER plan_exercises_slab BEFORE INSERT ON plan_exercises
  FOR EACH ROW WHEN (NEW.stack_slab IS NOT NULL) EXECUTE FUNCTION check_stack_slab();

-- Diet rules: always an object of a known shape. A bare string ("vegetarian") used to be stored as it
-- came and then broke every later turn when S4 read it. app/domain/diet.py writes these shapes.
-- coalesce: a missing key gives NULL, and a CHECK lets NULL pass.
ALTER TABLE diet_rules ADD CONSTRAINT diet_rules_value_chk CHECK (
  jsonb_typeof(value) = 'object' AND CASE
    WHEN rule_type IN ('pattern','weekday_pattern') THEN
      coalesce(value->>'pattern' IN ('vegetarian','eggetarian','vegan','jain','pescatarian','non_vegetarian'), false)
      AND (rule_type = 'pattern' OR (coalesce(jsonb_typeof(value->'weekdays') = 'array', false)
                                     AND value->'weekdays' <> '[]'::jsonb
                                     AND value->'weekdays' <@ '[1,2,3,4,5,6,7]'::jsonb))
    ELSE value ? 'food' OR value ? 'foods' END);

-- Onboarding stage 4: "Who cooks most of your meals?" Decides what meal advice is practical.
INSERT INTO profile_attributes (key, value_schema, sensitive) VALUES
  ('who_cooks', '{"enum":["self","family_or_cook","mess_or_tiffin","order_in"]}', false);
