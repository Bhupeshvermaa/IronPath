-- Auth hardening after review of 0011 (never edit 0011: it is applied).
--
--   1. One code request or check per email at a time (advisory lock), so concurrent requests
--      cannot get past the hourly limit or leave several codes open.
--   2. A cap on wrong guesses per email over a rolling 24 hours, across all codes.
--   3. Account hard-deletion works for users who signed up: sessions cascade, the invite keeps
--      no link to the user, and login codes for the email are removed. Login codes for any email
--      are kept 24 hours at most (the guess cap's window), then purged.
--   4. Signup can tell "no account" from "account being deleted" before it spends the code.
--   5. users.last_active_at follows real use (at most one write per day), not only logins.
--   6. Birth dates must be in the past and at most 100 years ago.
--   7. Every SECURITY DEFINER function searches pg_temp last.

-- ---------- 3. account deletion ----------
-- The deletion job runs as account_deletion with app.user_id set to the user (spec §2: DELETE
-- only by that role, row-level security as everywhere else). It deletes the user's rows and then
-- the users row. Foreign-key actions run as the table owner, so the auth tables need no grant.
ALTER TABLE auth_sessions DROP CONSTRAINT auth_sessions_user_id_fkey,
  ADD CONSTRAINT auth_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE;
ALTER TABLE pilot_invites DROP CONSTRAINT pilot_invites_used_by_fkey,
  ADD CONSTRAINT pilot_invites_used_by_fkey FOREIGN KEY (used_by) REFERENCES users(id) ON DELETE SET NULL;

-- The DELETE grant on auth_sessions from 0011 matched no rows (RLS on, no policy). Give the
-- deletion job the same per-user view it has of every other table.
CREATE POLICY account_deletion_own ON auth_sessions FOR ALL TO account_deletion
  USING (user_id = current_app_user());

-- One code request, check or deletion per email at a time: a transaction-scoped advisory lock
-- on the email (auth_store_code, auth_check_code and auth_forget_user take it first).
CREATE FUNCTION auth_lock_email(p_email citext) RETURNS void
  LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT pg_advisory_xact_lock(hashtextextended('ironpath.login:' || lower(p_email::text), 0))
$$;
REVOKE ALL ON FUNCTION auth_lock_email(citext) FROM PUBLIC;

-- login_codes holds the email in clear and the invite note may name the person. At deletion the
-- trigger removes the email's login_codes rows and the note. It takes the email lock first, so a
-- code request still running for the email finishes before the DELETE (and its row goes too).
-- /auth/code answers every email, so a request after deletion can store a new row for it: that
-- row, like every other, is purged 24 hours after it was made (auth_purge_login_codes below).
CREATE FUNCTION auth_forget_user() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  PERFORM auth_lock_email(OLD.email);
  DELETE FROM login_codes WHERE email = OLD.email;
  UPDATE pilot_invites SET note = NULL WHERE used_by = OLD.id;
  RETURN OLD;
END $$;
REVOKE ALL ON FUNCTION auth_forget_user() FROM PUBLIC;
CREATE TRIGGER users_forget_auth BEFORE DELETE ON users FOR EACH ROW EXECUTE FUNCTION auth_forget_user();

-- Retention: a login code is kept 24 hours, the window of the wrong-guess cap (no shorter, or
-- the cap would forget guesses). auth_store_code calls this on every stored code; a periodic job
-- may call it too (as the owner). SKIP LOCKED: it never waits on, or deadlocks with, a request.
CREATE FUNCTION auth_purge_login_codes() RETURNS int
  LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int;
BEGIN
  DELETE FROM login_codes WHERE id IN (
    SELECT id FROM login_codes WHERE created_at <= now() - interval '24 hours' FOR UPDATE SKIP LOCKED);
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;
REVOKE ALL ON FUNCTION auth_purge_login_codes() FROM PUBLIC;

-- ---------- 1 and 2. code requests and checks ----------
-- Both functions take the email lock first, so the count and the insert (or the check and the
-- burn) cannot interleave with another request for the email.

-- Wrong guesses for the email in the last 24 hours. A code is open for minutes, so counting by
-- the code's created_at is exact to within its lifetime.
CREATE FUNCTION auth_failed_guesses(p_email citext) RETURNS int
  LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT coalesce(sum(attempts), 0)::int FROM login_codes
   WHERE email = p_email AND created_at > now() - interval '24 hours'
$$;
REVOKE ALL ON FUNCTION auth_failed_guesses(citext) FROM PUBLIC;

-- Lockout trade-off: the cap (Settings.login_max_failed_per_day, 10) stops slow brute force
-- across many codes (without it, 5 codes x 5 guesses an hour is ~2% of the code space a month).
-- The price is that anyone who knows a tester's email can lock that tester out of login for up
-- to 24 hours by guessing wrong. That attack is noisy (every code request emails the victim)
-- and an operator can end it early by deleting the email's login_codes rows. A success does
-- not reset the count, so a victim's login gives the attacker no new guesses.
DROP FUNCTION auth_store_code(citext, bytea, interval, int);
CREATE FUNCTION auth_store_code(p_email citext, p_code_hash bytea, p_ttl interval, p_max_per_hour int,
                                p_max_failed int DEFAULT 10)
  RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  PERFORM auth_lock_email(p_email);
  IF auth_failed_guesses(p_email) >= p_max_failed THEN
    RAISE EXCEPTION 'too many wrong codes' USING ERRCODE = 'IP423';
  END IF;
  IF (SELECT count(*) FROM login_codes WHERE email = p_email AND created_at > now() - interval '1 hour')
     >= p_max_per_hour THEN
    RAISE EXCEPTION 'too many codes requested' USING ERRCODE = 'IP429';
  END IF;
  UPDATE login_codes SET used_at = now() WHERE email = p_email AND used_at IS NULL;   -- only the newest works
  INSERT INTO login_codes (email, code_hash, expires_at) VALUES (p_email, p_code_hash, now() + p_ttl);
  PERFORM auth_purge_login_codes();
END $$;

-- 'ok' consumes the code; 'invalid' (no open code, or a wrong one: it costs an attempt);
-- 'locked' when the email is past the 24-hour cap, which also burns every open code.
DROP FUNCTION auth_check_code(citext, bytea, int);
CREATE FUNCTION auth_check_code(p_email citext, p_code_hash bytea, p_max_attempts int, p_max_failed int DEFAULT 10)
  RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE c login_codes%ROWTYPE;
BEGIN
  PERFORM auth_lock_email(p_email);
  IF auth_failed_guesses(p_email) >= p_max_failed THEN
    UPDATE login_codes SET used_at = now() WHERE email = p_email AND used_at IS NULL;
    RETURN 'locked';
  END IF;
  SELECT * INTO c FROM login_codes
   WHERE email = p_email AND used_at IS NULL AND expires_at > now()
   ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
  IF NOT FOUND THEN RETURN 'invalid'; END IF;
  IF c.code_hash <> p_code_hash THEN
    UPDATE login_codes SET attempts = attempts + 1,
                           used_at = CASE WHEN attempts + 1 >= p_max_attempts THEN now() END
     WHERE id = c.id;
    IF auth_failed_guesses(p_email) >= p_max_failed THEN
      UPDATE login_codes SET used_at = now() WHERE email = p_email AND used_at IS NULL;
      RETURN 'locked';
    END IF;
    RETURN 'invalid';
  END IF;
  UPDATE login_codes SET used_at = now() WHERE id = c.id;
  RETURN 'ok';
END $$;

-- ---------- 4. one existence rule for signup ----------
-- 'none', 'active' or 'deleted' (soft-deleted, waiting for hard deletion). users.email is unique
-- whatever deleted_at says, so signup must refuse both of the latter.
CREATE FUNCTION auth_email_status(p_email citext)
  RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT coalesce((SELECT CASE WHEN deleted_at IS NULL THEN 'active' ELSE 'deleted' END
                     FROM users WHERE email = p_email), 'none')
$$;

-- ---------- 4 and 6. signup ----------
CREATE OR REPLACE FUNCTION auth_signup(p_email citext, p_invite_hash bytea, p_birth date, p_timezone text,
                                       p_policy_version text)
  RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v_user uuid;
        v_today date := (now() AT TIME ZONE p_timezone)::date;
BEGIN
  IF p_birth > v_today OR p_birth <= v_today - interval '101 years' THEN   -- age 0..100 only
    RAISE EXCEPTION 'birth date out of range' USING ERRCODE = 'IP422';
  END IF;
  IF p_birth > v_today - interval '18 years' THEN
    RAISE EXCEPTION 'adults only' USING ERRCODE = 'IP403';
  END IF;
  CASE auth_email_status(p_email)
    WHEN 'active'  THEN RAISE EXCEPTION 'account exists' USING ERRCODE = 'IP409';
    WHEN 'deleted' THEN RAISE EXCEPTION 'account is being deleted' USING ERRCODE = 'IP410';
    ELSE NULL;
  END CASE;
  INSERT INTO users (email, birth_date, timezone) VALUES (p_email, p_birth, p_timezone) RETURNING id INTO v_user;
  UPDATE pilot_invites SET used_at = now(), used_by = v_user
   WHERE code_hash = p_invite_hash AND used_at IS NULL AND expires_at > now();
  IF NOT FOUND THEN
    RAISE EXCEPTION 'invite is unknown, used or expired' USING ERRCODE = 'IP401';
  END IF;
  INSERT INTO user_consents (user_id, consent, granted, policy_version)
  VALUES (v_user, 'health_data', true, p_policy_version);
  RETURN v_user;
END $$;

-- ---------- 5. last_active_at ----------
CREATE OR REPLACE FUNCTION auth_session_user(p_token_hash bytea)
  RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE v_user uuid;
BEGIN
  UPDATE auth_sessions s SET last_seen_at = now()
    FROM users u
   WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
     AND u.id = s.user_id AND u.deleted_at IS NULL
  RETURNING s.user_id INTO v_user;
  IF v_user IS NOT NULL THEN       -- at most one write a day: an inactive-erasure job reads this
    UPDATE users SET last_active_at = now() WHERE id = v_user AND last_active_at < now() - interval '1 day';
  END IF;
  RETURN v_user;
END $$;

-- ---------- grants for the replaced and new functions ----------
DO $$
DECLARE f text;
BEGIN
  FOR f IN SELECT unnest(ARRAY[
      'auth_store_code(citext, bytea, interval, int, int)', 'auth_check_code(citext, bytea, int, int)',
      'auth_email_status(citext)'])
  LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO app_api', f);
  END LOOP;
END $$;

-- ---------- 7. pg_temp last on every SECURITY DEFINER function ----------
-- Without it Postgres searches pg_temp first, so a caller could shadow a table with a temp one.
-- As of this migration: sync_memory_index (0002), record_extracted_fact (0007), the auth_*
-- functions (0011) and auth_forget_user above. New ones must list pg_temp last themselves
-- (backend/tests/test_auth.py checks).
DO $$
DECLARE f regprocedure;
BEGIN
  FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
            WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
  LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = pg_catalog, public, pg_temp', f);
  END LOOP;
END $$;
