-- Reference data. Foods are loaded separately (db/load_foods.py) from USDA FoodData Central
-- exports and reviewed cooked-staples recipes; no nutrition numbers are typed in here.

INSERT INTO profile_attributes (key, value_schema, sensitive) VALUES
  ('sex_for_energy',      '{"enum":["female","male","undisclosed"]}', true),
  ('height_cm',           '{"type":"number","minimum":120,"maximum":230}', false),
  ('experience_level',    '{"enum":["beginner","intermediate","advanced"]}', false),
  ('success_definition',  '{"type":"array","items":{"type":"string"}}', false),
  ('training_days',       '{"type":"integer","minimum":1,"maximum":7}', false),
  ('session_minutes',     '{"type":"integer","minimum":10,"maximum":180}', false),
  ('training_location',   '{"enum":["gym","home","both"]}', false),
  ('equipment',           '{"type":"array","items":{"type":"string"}}', false),
  ('occupation_activity', '{"enum":["sedentary","light","moderate","heavy"]}', false),
  ('avg_steps',           '{"type":"integer","minimum":0,"maximum":60000}', false),
  ('meal_frequency',      '{"type":"integer","minimum":1,"maximum":8}', false),
  ('food_budget',         '{"enum":["low","medium","high"]}', false),
  ('sleep_typical_hours', '{"type":"number","minimum":2,"maximum":14}', false),
  ('stress_typical',      '{"type":"integer","minimum":1,"maximum":5}', false),
  ('current_routine',     '{"type":"string","maxLength":2000}', false);

-- A starter library. Increments follow spec §1B (upper compound 2.5 kg, lower compound 5 kg).
INSERT INTO exercises (name, movement_pattern, load_type, primary_muscles, secondary_muscles, equipment, level, load_increment_kg, contraindication_tags, instructions) VALUES
  ('Barbell bench press',    'horizontal_push', 'external',   '{chest}',            '{triceps,front_delts}', '{barbell,bench}',  'intermediate', 2.5, '{shoulder_pain}', 'Lower the bar to mid-chest with control, press to lockout.'),
  ('Dumbbell bench press',   'horizontal_push', 'external',   '{chest}',            '{triceps,front_delts}', '{dumbbells,bench}','beginner',     2.0, '{shoulder_pain}', 'Lower the dumbbells to chest level, press up.'),
  ('Push-up',                'horizontal_push', 'bodyweight', '{chest}',            '{triceps,core}',        '{none}',           'beginner',     NULL, '{wrist_pain}',   'Body in a straight line; chest to just above the floor.'),
  ('Lat pulldown',           'vertical_pull',   'external',   '{lats}',             '{biceps}',              '{cable_machine}',  'beginner',     2.5, '{}',              'Pull the bar to the upper chest; control the return.'),
  ('Backpack row',           'horizontal_pull', 'external',   '{upper_back,lats}',  '{biceps}',              '{backpack}',       'beginner',     1.0, '{low_back_pain}', 'Hinge at the hips, flat back, row the pack to the ribs.'),
  ('Goblet squat',           'squat',           'external',   '{quads,glutes}',     '{core}',                '{dumbbell}',       'beginner',     2.0, '{knee_pain}',     'Hold the weight at the chest; sit between the heels.'),
  ('Bodyweight squat',       'squat',           'bodyweight', '{quads,glutes}',     '{}',                    '{none}',           'beginner',     NULL, '{knee_pain}',     'Sit back and down; knees track over toes.'),
  ('Barbell back squat',     'squat',           'external',   '{quads,glutes}',     '{hamstrings,core}',     '{barbell,rack}',   'intermediate', 5.0, '{knee_pain,low_back_pain}', 'Brace, descend to depth you control, drive up.'),
  ('Romanian deadlift',      'hinge',           'external',   '{hamstrings,glutes}',  '{low_back}',          '{barbell}',        'intermediate', 5.0, '{low_back_pain}', 'Push the hips back with a flat back; bar close to legs.'),
  ('Glute bridge',           'hinge',           'bodyweight', '{glutes}',           '{hamstrings}',          '{none}',           'beginner',     NULL, '{}',              'Drive through the heels; squeeze the glutes at the top.'),
  ('Reverse lunge',          'lunge',           'bodyweight', '{quads,glutes}',     '{}',                    '{none}',           'beginner',     NULL, '{knee_pain}',     'Step back, lower under control, return.'),
  ('Step-up to low box',     'lunge',           'bodyweight', '{quads,glutes}',     '{}',                    '{box}',            'beginner',     NULL, '{}',              'Whole foot on the box; drive through the heel.'),
  ('Plank',                  'core',            'timed',      '{core}',             '{}',                    '{none}',           'beginner',     NULL, '{}',              'Elbows under shoulders, straight line, breathe.');

UPDATE exercises SET progression_next_id = (SELECT id FROM exercises WHERE name = 'Goblet squat')
 WHERE name = 'Bodyweight squat';
