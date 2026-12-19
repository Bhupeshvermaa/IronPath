-- 0021: the movements that bring a pain on, as the user said them (spec §1B: pain "reproduced by a movement stops that
-- movement"; scenario 4 "Sharp pain in my lower back when I bend": stop the hinge pattern). Decided 19 Dec 2026: a
-- movement only says which movement to swap; the pain still needs 4/10 or more, or sharp or joint, to flag.
-- Values are the exercise library's movement patterns (0004's exercises CHECK); S3 maps the user's words to them.
ALTER TABLE symptom_reports ADD COLUMN provoking_movements text[] NOT NULL DEFAULT '{}'
  CONSTRAINT symptom_movements_known CHECK (provoking_movements <@ ARRAY[
    'horizontal_push','vertical_push','horizontal_pull','vertical_pull','squat','hinge','lunge','carry','core',
    'isolation_upper','isolation_lower','conditioning']::text[]);
