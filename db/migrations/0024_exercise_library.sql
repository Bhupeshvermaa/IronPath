-- 0024: the exercise library, from 17 to 48 exercises (onboarding stage 6, decided 22 Dec 2026).
-- Names and library_key come from data/seed/v2 where it has the exercise; the rest are home exercises it lacks. The
-- instructions, equipment words and pain tags are our own (v2 has no bands and no hip, ankle or neck flags).
-- † Pain tags: tagged when in doubt, so pain in a region takes out every exercise that may load it. A physiotherapist
-- reviews them before the pilot. Leg press is the weight-stack machine only: a sled's own weight is unknown.
-- Existing rows keep their ids, names, equipment and increments: logged sets and plans point at them.

ALTER TABLE exercises ADD COLUMN library_key text;
COMMENT ON COLUMN exercises.library_key IS 'Stable name for code and clients (the v2 dataset''s id where it has the exercise).';
COMMENT ON COLUMN exercises.contraindication_tags IS
  'body region + _pain: never offered while that region has pain. Tagged when in doubt; physiotherapist sign-off pending.';

UPDATE exercises e SET library_key = v.key, contraindication_tags = v.tags::text[]
  FROM (VALUES
    ('Barbell bench press', 'barbell_bench_press', '{shoulder_pain,elbow_pain,wrist_pain,hand_pain}'),
    ('Dumbbell bench press', 'dumbbell_bench_press', '{shoulder_pain,elbow_pain,wrist_pain,hand_pain}'),
    ('Push-up', 'push_up', '{shoulder_pain,elbow_pain,wrist_pain,hand_pain}'),
    ('Lat pulldown', 'wide_grip_lat_pulldown', '{neck_pain,shoulder_pain,elbow_pain,hand_pain,upper_back_pain}'),
    ('Backpack row', 'backpack_row', '{elbow_pain,hand_pain,upper_back_pain,low_back_pain}'),
    ('Goblet squat', 'goblet_squat', '{hand_pain,hip_pain,knee_pain,ankle_pain}'),
    ('Bodyweight squat', 'bodyweight_squat', '{hip_pain,knee_pain,ankle_pain}'),
    ('Barbell back squat', 'barbell_back_squat', '{neck_pain,shoulder_pain,upper_back_pain,low_back_pain,hip_pain,knee_pain,ankle_pain}'),
    ('Romanian deadlift', 'romanian_deadlift_barbell', '{hand_pain,upper_back_pain,low_back_pain,hip_pain}'),
    ('Glute bridge', 'glute_bridge', '{hip_pain}'),
    ('Reverse lunge', 'reverse_lunge', '{hip_pain,knee_pain,ankle_pain,foot_pain}'),
    ('Step-up to low box', 'step_up_low_box', '{hip_pain,knee_pain,ankle_pain,foot_pain}'),
    ('Plank', 'plank', '{shoulder_pain,elbow_pain,low_back_pain}'),
    ('Leg curl', 'seated_leg_curl', '{knee_pain}'),
    ('Standing calf raise', 'standing_calf_raise', '{ankle_pain,foot_pain}'),
    ('Machine calf raise', 'standing_calf_raise_machine', '{ankle_pain,foot_pain}'),
    ('Dumbbell step-up to low box', 'step_up_db', '{hand_pain,hip_pain,knee_pain,ankle_pain,foot_pain}')
  ) AS v(name, key, tags) WHERE e.name = v.name;

-- A carry is held for time with a weight: a timed exercise may have a load_mode too.
ALTER TABLE exercises DROP CONSTRAINT exercises_load_mode_chk,
  ADD CONSTRAINT exercises_load_mode_chk CHECK (CASE load_type
    WHEN 'external' THEN load_mode IS NOT NULL
    WHEN 'timed'    THEN true
    ELSE load_mode IS NULL END);

INSERT INTO exercises (library_key, name, movement_pattern, load_type, load_mode, implement_count, primary_muscles,
                       secondary_muscles, equipment, level, load_increment_kg, contraindication_tags, instructions) VALUES
  ('seated_db_shoulder_press', 'Seated dumbbell shoulder press', 'vertical_push', 'external', 'dumbbell', 2, '{front_delts}', '{triceps,side_delts}', '{dumbbells,bench}', 'beginner', 2.5, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain}',
   'Back against an upright bench; press from ear height to just short of locked elbows.'),
  ('machine_shoulder_press', 'Machine shoulder press', 'vertical_push', 'external', 'stack', NULL, '{front_delts}', '{triceps,side_delts}', '{shoulder_press_machine}', 'beginner', 5, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain}',
   'Set the seat so the handles start at shoulder height; press up, lower slowly.'),
  ('backpack_overhead_press', 'Backpack overhead press', 'vertical_push', 'external', 'pack', NULL, '{front_delts}', '{triceps,core}', '{backpack}', 'beginner', 1, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain,low_back_pain}',
   'Stand tall and hold the pack at the chest; press it overhead without leaning back.'),
  ('pike_push_up', 'Pike push-up', 'vertical_push', 'bodyweight', NULL, NULL, '{front_delts}', '{triceps}', '{none}', 'intermediate', NULL, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain}',
   'Hips high in an upside-down V; lower the top of the head towards the floor, press back up.'),
  ('incline_push_up', 'Incline push-up', 'horizontal_push', 'bodyweight', NULL, NULL, '{chest}', '{triceps,core}', '{none}', 'beginner', NULL, '{shoulder_pain,elbow_pain,wrist_pain,hand_pain}',
   'Hands on a sturdy table or counter that cannot slide; body straight, chest to the edge.'),
  ('db_floor_press', 'Dumbbell floor press', 'horizontal_push', 'external', 'dumbbell', 2, '{chest}', '{triceps,front_delts}', '{dumbbells}', 'beginner', 2.5, '{shoulder_pain,elbow_pain,wrist_pain,hand_pain}',
   'Lie on the floor with knees bent; lower until the upper arms touch the floor, press up.'),
  ('machine_chest_press', 'Machine chest press', 'horizontal_push', 'external', 'stack', NULL, '{chest}', '{triceps,front_delts}', '{chest_press_machine}', 'beginner', 5, '{shoulder_pain,elbow_pain,wrist_pain,hand_pain}',
   'Set the handles at mid-chest height; press forward, return slowly without the stack touching down.'),
  ('dumbbell_row', 'One-arm dumbbell row', 'horizontal_pull', 'external', 'dumbbell', 1, '{lats,upper_back}', '{biceps}', '{dumbbell,bench}', 'beginner', 2.5, '{elbow_pain,hand_pain,upper_back_pain,low_back_pain}',
   'One hand and knee on the bench, back flat; pull the dumbbell to the hip. Count reps for each arm.'),
  ('chest_supported_db_row', 'Chest-supported dumbbell row', 'horizontal_pull', 'external', 'dumbbell', 2, '{upper_back}', '{lats,biceps,rear_delts}', '{dumbbells,bench}', 'beginner', 2.5, '{elbow_pain,hand_pain,upper_back_pain}',
   'Lie chest-down on a low incline bench; pull both dumbbells towards the ribs.'),
  ('db_bent_over_row', 'Dumbbell bent-over row', 'horizontal_pull', 'external', 'dumbbell', 2, '{upper_back,lats}', '{biceps,low_back}', '{dumbbells}', 'beginner', 2.5, '{elbow_pain,hand_pain,upper_back_pain,low_back_pain}',
   'Bend at the hips with a flat back; pull both dumbbells to the ribs, lower slowly.'),
  ('seated_cable_row', 'Seated cable row', 'horizontal_pull', 'external', 'stack', NULL, '{upper_back,lats}', '{biceps}', '{cable_machine}', 'beginner', 5, '{elbow_pain,hand_pain,upper_back_pain,low_back_pain}',
   'Sit tall with soft knees; pull the handle to the stomach without rocking back.'),
  ('chest_supported_machine_row', 'Chest-supported machine row', 'horizontal_pull', 'external', 'stack', NULL, '{upper_back}', '{lats,biceps,rear_delts}', '{row_machine}', 'beginner', 5, '{elbow_pain,hand_pain,upper_back_pain}',
   'Chest against the pad; pull the handles back, pause, return slowly.'),
  ('band_row', 'Band row', 'horizontal_pull', 'band', NULL, NULL, '{upper_back}', '{lats,biceps}', '{band}', 'beginner', NULL, '{elbow_pain,hand_pain,upper_back_pain}',
   'Loop the band round something solid at waist height; pull to the ribs, return slowly.'),
  ('lying_w_raise', 'Lying W raise', 'horizontal_pull', 'bodyweight', NULL, NULL, '{upper_back}', '{rear_delts}', '{none}', 'beginner', NULL, '{neck_pain,shoulder_pain,upper_back_pain,low_back_pain}',
   'Lie face down with elbows bent in a W; lift the arms, squeeze the shoulder blades, lower.'),
  ('band_pulldown', 'Band pulldown', 'vertical_pull', 'band', NULL, NULL, '{lats}', '{biceps}', '{band}', 'beginner', NULL, '{neck_pain,shoulder_pain,elbow_pain,hand_pain,upper_back_pain}',
   'Fix the band above head height to something solid; kneel or sit and pull it to the upper chest.'),
  ('pull_up', 'Pull-up', 'vertical_pull', 'bodyweight', NULL, NULL, '{lats}', '{biceps,upper_back}', '{pull_up_bar}', 'intermediate', NULL, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain,upper_back_pain}',
   'Start from a full hang; pull until the chin passes the bar, lower under control.'),
  ('leg_press', 'Leg press (weight stack)', 'squat', 'external', 'stack', NULL, '{quads,glutes}', '{hamstrings}', '{leg_press_machine}', 'beginner', 5, '{low_back_pain,hip_pain,knee_pain,ankle_pain,foot_pain}',
   'Feet shoulder-width on the plate; bend only as far as the lower back stays on the pad, press.'),
  ('sit_to_stand', 'Sit-to-stand from a chair', 'squat', 'bodyweight', NULL, NULL, '{quads,glutes}', '{}', '{none}', 'beginner', NULL, '{hip_pain,knee_pain,ankle_pain}',
   'Use a chair that cannot slide; stand up without your hands, sit back down slowly.'),
  ('romanian_deadlift_db', 'Dumbbell Romanian deadlift', 'hinge', 'external', 'dumbbell', 2, '{hamstrings,glutes}', '{low_back}', '{dumbbells}', 'beginner', 2.5, '{hand_pain,upper_back_pain,low_back_pain,hip_pain}',
   'Soft knees, flat back; push the hips back with the dumbbells close to the legs, then stand.'),
  ('db_hip_thrust', 'Dumbbell hip thrust', 'hinge', 'external', 'dumbbell', 1, '{glutes}', '{hamstrings}', '{dumbbell,bench}', 'beginner', 2.5, '{upper_back_pain,low_back_pain,hip_pain}',
   'Upper back on the bench, one dumbbell across the hips; lift until the body is level, pause.'),
  ('reverse_lunge_db', 'Dumbbell reverse lunge', 'lunge', 'external', 'dumbbell', 2, '{quads,glutes}', '{hamstrings}', '{dumbbells}', 'beginner', 2.5, '{hand_pain,hip_pain,knee_pain,ankle_pain,foot_pain}',
   'A dumbbell in each hand; step back, lower under control, return. Count reps for each leg.'),
  ('farmers_carry', 'Farmer''s carry', 'carry', 'timed', 'dumbbell', 2, '{forearms,core}', '{upper_back,glutes}', '{dumbbells}', 'beginner', NULL, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain,upper_back_pain,low_back_pain,hip_pain,knee_pain,ankle_pain,foot_pain}',
   'A dumbbell in each hand; stand tall and walk with short, steady steps.'),
  ('backpack_carry', 'Backpack carry', 'carry', 'timed', 'pack', NULL, '{core}', '{upper_back,glutes,forearms}', '{backpack}', 'beginner', NULL, '{neck_pain,shoulder_pain,elbow_pain,wrist_pain,hand_pain,upper_back_pain,low_back_pain,hip_pain,knee_pain,ankle_pain,foot_pain}',
   'Hold the loaded pack against the chest; stand tall and walk with short, steady steps.'),
  ('dead_bug', 'Dead bug', 'core', 'bodyweight', NULL, NULL, '{core}', '{}', '{none}', 'beginner', NULL, '{hip_pain}',
   'On your back, arms up and knees bent; lower the opposite arm and leg while the back stays on the floor.'),
  ('side_plank', 'Side plank', 'core', 'timed', NULL, NULL, '{core}', '{glutes}', '{none}', 'beginner', NULL, '{neck_pain,shoulder_pain,elbow_pain}',
   'Elbow under the shoulder, body in one line; breathe. Hold for the time on each side.'),
  ('dumbbell_lateral_raise', 'Dumbbell lateral raise', 'isolation_upper', 'external', 'dumbbell', 2, '{side_delts}', '{}', '{dumbbells}', 'beginner', 2.5, '{neck_pain,shoulder_pain,elbow_pain,hand_pain}',
   'Slight bend in the elbows; raise to shoulder height, lower slowly without swinging.'),
  ('dumbbell_curl', 'Dumbbell curl', 'isolation_upper', 'external', 'dumbbell', 2, '{biceps}', '{forearms}', '{dumbbells}', 'beginner', 2.5, '{elbow_pain,wrist_pain,hand_pain}',
   'Elbows still at the sides; curl up, lower slowly to straight arms.'),
  ('triceps_pushdown_rope', 'Triceps pushdown', 'isolation_upper', 'external', 'stack', NULL, '{triceps}', '{}', '{cable_machine}', 'beginner', 5, '{elbow_pain,wrist_pain,hand_pain}',
   'Elbows still at the sides; push down until the arms are straight, return slowly.'),
  ('face_pull', 'Face pull', 'isolation_upper', 'external', 'stack', NULL, '{rear_delts}', '{upper_back}', '{cable_machine}', 'beginner', 5, '{neck_pain,shoulder_pain,elbow_pain,hand_pain,upper_back_pain}',
   'Cable at face height; pull the rope towards the eyes with the elbows high, return slowly.'),
  ('band_pull_apart', 'Band pull-apart', 'isolation_upper', 'band', NULL, NULL, '{rear_delts}', '{upper_back}', '{band}', 'beginner', NULL, '{shoulder_pain,hand_pain,upper_back_pain}',
   'Hold the band at chest height with straight arms; pull it apart, return slowly.'),
  ('side_lying_leg_raise', 'Side-lying leg raise', 'isolation_lower', 'bodyweight', NULL, NULL, '{glutes}', '{}', '{none}', 'beginner', NULL, '{hip_pain}',
   'Lie on one side with the legs straight; lift the top leg, lower slowly. Count reps for each side.');

UPDATE exercises e SET progression_next_id = n.id
  FROM (VALUES
    ('incline_push_up', 'push_up'), ('sit_to_stand', 'bodyweight_squat'), ('glute_bridge', 'db_hip_thrust'),
    ('reverse_lunge', 'reverse_lunge_db')) AS v(key, next_key)
  JOIN exercises n ON n.library_key = v.next_key
 WHERE e.library_key = v.key;

-- One list of words each, the same as app/domain/library.py (EQUIPMENT, PAIN_TAGS).
ALTER TABLE exercises
  ALTER COLUMN library_key SET NOT NULL,
  ADD CONSTRAINT exercises_library_key_key UNIQUE (library_key),
  ADD CONSTRAINT exercises_library_key_chk CHECK (library_key ~ '^[a-z][a-z0-9_]*$'),
  ADD CONSTRAINT exercises_equipment_chk CHECK (
    cardinality(equipment) > 0 AND (NOT 'none' = ANY (equipment) OR cardinality(equipment) = 1)
    AND equipment <@ ARRAY[
      'none', 'dumbbell', 'dumbbells', 'bench', 'barbell', 'rack',
      'box', 'backpack', 'band', 'pull_up_bar', 'cable_machine', 'leg_curl_machine',
      'calf_raise_machine', 'leg_press_machine', 'chest_press_machine', 'shoulder_press_machine', 'row_machine']::text[]),
  ADD CONSTRAINT exercises_pain_tags_chk CHECK (contraindication_tags <@ ARRAY[
      'neck_pain', 'shoulder_pain', 'elbow_pain', 'wrist_pain', 'hand_pain', 'upper_back_pain',
      'low_back_pain', 'hip_pain', 'knee_pain', 'ankle_pain', 'foot_pain']::text[]);
