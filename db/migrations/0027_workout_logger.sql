-- 0027: the workout logger, slice 1 (decided 22 Dec 2026). The phone makes the ids and keys, so a set made offline is
-- sent again until it is answered: these rules hold for every writer, whatever the API checked.

-- One session open at a time.
CREATE UNIQUE INDEX one_open_workout ON workout_sessions (user_id) WHERE status = 'in_progress' AND voided_at IS NULL;

-- A set number belongs to one current set of an exercise; a replaced set is voided in the same transaction.
CREATE UNIQUE INDEX one_current_set_number ON exercise_sets (session_exercise_id, set_index) WHERE voided_at IS NULL;

-- What a set can say (†: the ranges). A set has reps or a time, never neither.
ALTER TABLE exercise_sets
  ADD CONSTRAINT exercise_sets_index_chk CHECK (set_index BETWEEN 1 AND 50),
  ADD CONSTRAINT exercise_sets_reps_chk CHECK (reps BETWEEN 0 AND 100),
  ADD CONSTRAINT exercise_sets_duration_chk CHECK (duration_seconds BETWEEN 1 AND 600),
  ADD CONSTRAINT exercise_sets_load_max_chk CHECK (load_kg <= 500),
  ADD CONSTRAINT exercise_sets_counted_chk CHECK (reps IS NOT NULL OR duration_seconds IS NOT NULL),
  ADD CONSTRAINT exercise_sets_unit_chk CHECK (load_unit = 'slab' OR load_kg IS NOT NULL OR load_unit = 'kg');
ALTER TABLE workout_sessions
  ADD CONSTRAINT workout_sessions_end_chk CHECK (ended_at IS NULL OR ended_at >= started_at),
  ADD CONSTRAINT workout_sessions_ended_chk CHECK ((status = 'in_progress') = (ended_at IS NULL));

-- A new set or exercise goes only into an open session. A correction of one already there (supersedes_id, the
-- /corrections route) may still reach a finished session. Named to fire after the owner check (triggers run by name).
CREATE FUNCTION check_open_session() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE open boolean;
BEGIN
  IF NEW.supersedes_id IS NOT NULL THEN
    RETURN NEW;
  END IF;
  IF TG_TABLE_NAME = 'exercise_sets' THEN
    SELECT ws.status = 'in_progress' AND ws.voided_at IS NULL AND se.voided_at IS NULL INTO open
      FROM public.session_exercises se JOIN public.workout_sessions ws ON ws.id = se.session_id
     WHERE se.id = NEW.session_exercise_id;
  ELSE
    SELECT status = 'in_progress' AND voided_at IS NULL INTO open FROM public.workout_sessions WHERE id = NEW.session_id;
  END IF;
  IF open IS NOT TRUE THEN
    RAISE EXCEPTION '%: the session is not open', TG_TABLE_NAME USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER exercise_sets_session_open BEFORE INSERT ON exercise_sets
  FOR EACH ROW EXECUTE FUNCTION check_open_session();
CREATE TRIGGER session_exercises_session_open BEFORE INSERT ON session_exercises
  FOR EACH ROW EXECUTE FUNCTION check_open_session();
