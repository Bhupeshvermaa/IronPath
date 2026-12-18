-- Pilot authentication: invite-only signup, email one-time codes, revocable sessions.
--
-- Nothing here is readable by the app roles. Login has to find a user by email before the
-- request knows who the user is, which row-level security forbids, so every step runs through a
-- SECURITY DEFINER function that does one narrow thing. Only hashes are stored: one-time codes
-- as HMAC-SHA256 with a server pepper (6 digits are too few for a plain hash), invite codes and
-- session tokens as SHA-256 (they are long random strings).

CREATE TABLE pilot_invites (
  code_hash  bytea PRIMARY KEY,
  note       text,                               -- who it is for; never shown to users
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  used_at    timestamptz,
  used_by    uuid REFERENCES users(id)
);

CREATE TABLE login_codes (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email      citext NOT NULL,
  code_hash  bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  attempts   smallint NOT NULL DEFAULT 0,
  used_at    timestamptz
);
CREATE INDEX login_codes_email_idx ON login_codes (email, created_at DESC);

CREATE TABLE auth_sessions (
  token_hash   bytea PRIMARY KEY,
  user_id      uuid NOT NULL REFERENCES users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  revoked_at   timestamptz
);
CREATE INDEX auth_sessions_user_idx ON auth_sessions (user_id) WHERE revoked_at IS NULL;

ALTER TABLE pilot_invites ENABLE ROW LEVEL SECURITY;      -- no policies: owner-only
ALTER TABLE login_codes   ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_sessions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON pilot_invites, login_codes, auth_sessions FROM app_api, coach_engine;
GRANT SELECT, DELETE ON auth_sessions TO account_deletion;

-- Store a new code. Raises when the email already asked for too many codes this hour.
CREATE FUNCTION auth_store_code(p_email citext, p_code_hash bytea, p_ttl interval, p_max_per_hour int)
  RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  IF (SELECT count(*) FROM login_codes WHERE email = p_email AND created_at > now() - interval '1 hour')
     >= p_max_per_hour THEN
    RAISE EXCEPTION 'too many codes requested' USING ERRCODE = 'IP429';
  END IF;
  UPDATE login_codes SET used_at = now() WHERE email = p_email AND used_at IS NULL;   -- only the newest works
  INSERT INTO login_codes (email, code_hash, expires_at) VALUES (p_email, p_code_hash, now() + p_ttl);
END $$;

-- Check the newest open code for the email. 'ok' consumes it; a wrong code costs an attempt.
CREATE FUNCTION auth_check_code(p_email citext, p_code_hash bytea, p_max_attempts int)
  RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE c login_codes%ROWTYPE;
BEGIN
  SELECT * INTO c FROM login_codes
   WHERE email = p_email AND used_at IS NULL AND expires_at > now()
   ORDER BY created_at DESC LIMIT 1 FOR UPDATE;
  IF NOT FOUND THEN RETURN 'invalid'; END IF;
  IF c.code_hash <> p_code_hash THEN
    UPDATE login_codes SET attempts = attempts + 1,
                           used_at = CASE WHEN attempts + 1 >= p_max_attempts THEN now() END
     WHERE id = c.id;
    RETURN 'invalid';
  END IF;
  UPDATE login_codes SET used_at = now() WHERE id = c.id;
  RETURN 'ok';
END $$;

-- The account for an email, or NULL. Only called after the caller proved it owns the email.
CREATE FUNCTION auth_user_for_email(p_email citext)
  RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT id FROM users WHERE email = p_email AND deleted_at IS NULL
$$;

CREATE FUNCTION auth_start_session(p_user uuid, p_token_hash bytea, p_ttl interval)
  RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE v_expires timestamptz := now() + p_ttl;
BEGIN
  INSERT INTO auth_sessions (token_hash, user_id, expires_at) VALUES (p_token_hash, p_user, v_expires);
  UPDATE users SET last_active_at = now() WHERE id = p_user;
  RETURN v_expires;
END $$;

-- The user behind a live session token, or NULL.
CREATE FUNCTION auth_session_user(p_token_hash bytea)
  RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE v_user uuid;
BEGIN
  UPDATE auth_sessions s SET last_seen_at = now()
    FROM users u
   WHERE s.token_hash = p_token_hash AND s.revoked_at IS NULL AND s.expires_at > now()
     AND u.id = s.user_id AND u.deleted_at IS NULL
  RETURNING s.user_id INTO v_user;
  RETURN v_user;
END $$;

CREATE FUNCTION auth_end_session(p_token_hash bytea)
  RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  UPDATE auth_sessions SET revoked_at = now() WHERE token_hash = p_token_hash AND revoked_at IS NULL
$$;

-- Signup: spend an invite, create the user and the health-data consent, all or nothing.
-- The API checks the code, the age and the timezone first; the age is checked here again.
CREATE FUNCTION auth_signup(p_email citext, p_invite_hash bytea, p_birth date, p_timezone text,
                            p_policy_version text)
  RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE v_user uuid;
BEGIN
  IF p_birth > (now() AT TIME ZONE p_timezone)::date - interval '18 years' THEN
    RAISE EXCEPTION 'adults only' USING ERRCODE = 'IP403';
  END IF;
  IF EXISTS (SELECT 1 FROM users WHERE email = p_email) THEN
    RAISE EXCEPTION 'account exists' USING ERRCODE = 'IP409';
  END IF;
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

-- Is this invite still usable? Lets the API reject a mistyped invite before it spends the code.
CREATE FUNCTION auth_invite_open(p_code_hash bytea)
  RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT EXISTS (SELECT 1 FROM pilot_invites WHERE code_hash = p_code_hash AND used_at IS NULL AND expires_at > now())
$$;

-- Invites are made by an operator (backend/scripts/create_invite.py), never by the app.
CREATE FUNCTION auth_create_invite(p_code_hash bytea, p_ttl interval, p_note text)
  RETURNS timestamptz LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  INSERT INTO pilot_invites (code_hash, note, expires_at) VALUES (p_code_hash, p_note, now() + p_ttl)
  RETURNING expires_at
$$;

DO $$
DECLARE f text;
BEGIN
  FOR f IN SELECT unnest(ARRAY[
      'auth_store_code(citext, bytea, interval, int)', 'auth_check_code(citext, bytea, int)',
      'auth_user_for_email(citext)', 'auth_start_session(uuid, bytea, interval)',
      'auth_session_user(bytea)', 'auth_end_session(bytea)',
      'auth_signup(citext, bytea, date, text, text)', 'auth_invite_open(bytea)', 'auth_create_invite(bytea, interval, text)'])
  LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    IF f NOT LIKE 'auth_create_invite%' THEN
      EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO app_api', f);
    END IF;
  END LOOP;
END $$;
