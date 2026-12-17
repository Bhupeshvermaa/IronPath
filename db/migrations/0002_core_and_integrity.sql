-- Identity, consent, conversation, decision log, memory index, and the integrity
-- machinery every class table uses (spec v1.1 §0 invariants, §2 Enforcement).

-- ========== Identity, consent, privacy ==========
CREATE TABLE users (
  id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email                  citext UNIQUE NOT NULL,
  birth_date             date NOT NULL,          -- 18+ enforced at signup (API)
  timezone               text NOT NULL,
  unit_pref              text NOT NULL DEFAULT 'metric' CHECK (unit_pref IN ('metric','imperial')),
  nutrition_mode         text NOT NULL DEFAULT 'standard' CHECK (nutrition_mode IN ('standard','supportive')),
  onboarding_stage       smallint NOT NULL DEFAULT 0,
  last_active_at         timestamptz NOT NULL DEFAULT now(),
  erasure_notice_sent_at timestamptz,
  created_at             timestamptz NOT NULL DEFAULT now(),
  deleted_at             timestamptz
);

CREATE TABLE user_consents (                     -- append-only; latest row per consent wins
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        uuid NOT NULL REFERENCES users(id),
  consent        text NOT NULL CHECK (consent IN ('health_data','progress_photos','ai_processing','product_analytics')),
  granted        boolean NOT NULL,              -- false = withdrawn
  policy_version text NOT NULL,
  recorded_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE privacy_requests (
  id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id   uuid NOT NULL REFERENCES users(id),
  kind      text NOT NULL CHECK (kind IN ('export','correction','erasure','grievance')),
  status    text NOT NULL DEFAULT 'open' CHECK (status IN ('open','in_progress','done','rejected')),
  detail    text,
  opened_at timestamptz NOT NULL DEFAULT now(),
  due_at    timestamptz NOT NULL,
  closed_at timestamptz
);

-- ========== Conversation ==========
CREATE TABLE coaching_conversations (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES users(id),
  started_at timestamptz NOT NULL DEFAULT now(),
  summary    text
);

CREATE TABLE coaching_messages (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id uuid NOT NULL REFERENCES coaching_conversations(id),
  user_id         uuid NOT NULL REFERENCES users(id),
  role            text NOT NULL CHECK (role IN ('user','assistant','template')),
  content         text NOT NULL,
  structured      jsonb,
  idempotency_key text,
  created_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, idempotency_key)
);

-- ========== Decision log ==========
CREATE TABLE coaching_events (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id            uuid NOT NULL REFERENCES users(id),
  occurred_at        timestamptz NOT NULL DEFAULT now(),
  trigger_type       text NOT NULL CHECK (trigger_type IN ('chat','log','schedule','plan_request','confirm')),
  trigger_ref        uuid,
  intents            text[] NOT NULL DEFAULT '{}',
  safety_level       text NOT NULL CHECK (safety_level IN ('none','caution','red')),
  safety_fail_closed boolean NOT NULL DEFAULT false,
  primary_decision   coach_decision NOT NULL,
  domain_decisions   jsonb NOT NULL DEFAULT '[]',
  context_item_ids   uuid[] NOT NULL DEFAULT '{}',
  context_hash       text NOT NULL,
  model_id           text,
  prompt_version     text NOT NULL,
  engine_version     text NOT NULL,
  rules_version      text NOT NULL,
  validator_result   jsonb NOT NULL DEFAULT '{}',
  fallback_used      boolean NOT NULL DEFAULT false,
  latency_ms         integer
);
CREATE INDEX coaching_events_user_idx ON coaching_events (user_id, occurred_at DESC);

-- ========== Memory index ==========
CREATE TABLE memory_index (
  id          uuid PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id),
  kind        text NOT NULL CHECK (kind IN ('FACT','REC','EST')),
  src_table   text NOT NULL,
  recorded_at timestamptz NOT NULL,
  voided_at   timestamptz
);
CREATE INDEX memory_index_user_active_idx ON memory_index (user_id, id) WHERE voided_at IS NULL;

-- One shared trigger for every FACT, REC and EST table. The kind comes from the trigger
-- argument when given, else from the row's own provenance column (workout_plans can be either).
CREATE FUNCTION sync_memory_index() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  r    jsonb := to_jsonb(NEW);
  kind text  := COALESCE(TG_ARGV[0],
                  CASE r->>'provenance'
                    WHEN 'user_fact' THEN 'FACT'
                    WHEN 'recommendation' THEN 'REC'
                    WHEN 'estimate' THEN 'EST' END);
BEGIN
  INSERT INTO memory_index (id, user_id, kind, src_table, recorded_at, voided_at)
  VALUES (NEW.id, NEW.user_id, kind, TG_TABLE_NAME,
          COALESCE((r->>'recorded_at')::timestamptz, now()),
          (r->>'voided_at')::timestamptz)
  ON CONFLICT (id) DO UPDATE SET voided_at = EXCLUDED.voided_at;
  RETURN NULL;
END $$;

-- Lineage: a root row anchors itself; a correction inherits its predecessor's lineage.
CREATE FUNCTION fill_lineage() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prev_lineage uuid;
BEGIN
  IF NEW.supersedes_id IS NULL THEN
    NEW.lineage_id := COALESCE(NEW.lineage_id, NEW.id);
  ELSE
    EXECUTE format('SELECT lineage_id FROM %I WHERE id = $1', TG_TABLE_NAME)
      INTO prev_lineage USING NEW.supersedes_id;
    IF prev_lineage IS NULL THEN
      RAISE EXCEPTION '%: superseded row % not found', TG_TABLE_NAME, NEW.supersedes_id;
    END IF;
    IF NEW.lineage_id IS NOT NULL AND NEW.lineage_id <> prev_lineage THEN
      RAISE EXCEPTION '%: lineage_id must match the superseded row', TG_TABLE_NAME;
    END IF;
    NEW.lineage_id := prev_lineage;
  END IF;
  RETURN NEW;
END $$;

-- Facts are never edited in place. The only allowed update sets voided_at once.
-- Exception: an open workout session may set status/ended_at/session_rpe/notes up to and
-- including its move out of in_progress, then freezes.
CREATE FUNCTION enforce_fact_immutability() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  o       jsonb  := to_jsonb(OLD);
  n       jsonb  := to_jsonb(NEW);
  allowed text[] := '{}';
BEGIN
  IF TG_TABLE_NAME = 'workout_sessions' AND o->>'status' = 'in_progress' THEN
    allowed := ARRAY['status','ended_at','session_rpe','notes'];
  END IF;
  IF o->>'voided_at' IS NULL AND n->>'voided_at' IS NOT NULL THEN
    allowed := array_append(allowed, 'voided_at');
  END IF;
  IF (o - allowed) IS DISTINCT FROM (n - allowed) THEN
    RAISE EXCEPTION 'fact rows in % are immutable; void and insert a correction instead', TG_TABLE_NAME
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

-- Recommendation, estimate and log tables: only the columns named in the trigger
-- arguments may change (status lifecycles). Everything else is immutable.
CREATE FUNCTION enforce_allowed_updates() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE allowed text[] := COALESCE(TG_ARGV::text[], '{}');
BEGIN
  IF (to_jsonb(OLD) - allowed) IS DISTINCT FROM (to_jsonb(NEW) - allowed) THEN
    RAISE EXCEPTION 'only % may change on %', allowed, TG_TABLE_NAME
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

-- Child rows must belong to the same user as their parent. Args: parent table, fk column.
CREATE FUNCTION check_child_user() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent_user uuid;
BEGIN
  EXECUTE format('SELECT user_id FROM %I WHERE id = $1', TG_ARGV[0])
    INTO parent_user USING (to_jsonb(NEW)->>TG_ARGV[1])::uuid;
  IF parent_user IS DISTINCT FROM NEW.user_id THEN
    RAISE EXCEPTION '%.user_id does not match its parent in %', TG_TABLE_NAME, TG_ARGV[0];
  END IF;
  RETURN NEW;
END $$;

-- Adds the fact envelope (spec §2), lineage guards and triggers to a user_fact table.
CREATE FUNCTION add_fact_envelope(t text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE format($f$
    ALTER TABLE %1$I
      ADD COLUMN provenance        provenance NOT NULL DEFAULT 'user_fact' CHECK (provenance = 'user_fact'),
      ADD COLUMN capture_method    capture_method NOT NULL,
      ADD COLUMN source_message_id uuid REFERENCES coaching_messages(id),
      ADD COLUMN source_span       text,
      ADD COLUMN lineage_id        uuid NOT NULL,
      ADD COLUMN supersedes_id     uuid REFERENCES %1$I(id),
      ADD COLUMN voided_at         timestamptz,
      ADD COLUMN recorded_at       timestamptz NOT NULL DEFAULT now(),
      ADD CONSTRAINT %1$s_chat_span_chk
        CHECK (capture_method <> 'chat_extraction'
               OR (source_message_id IS NOT NULL AND source_span IS NOT NULL)),
      ADD CONSTRAINT %1$s_lineage_root_chk CHECK (supersedes_id IS NOT NULL OR lineage_id = id)
  $f$, t);
  EXECUTE format('CREATE UNIQUE INDEX %1$s_lineage_current ON %1$I (lineage_id) WHERE voided_at IS NULL', t);
  EXECUTE format('CREATE INDEX %1$s_user_active ON %1$I (user_id) WHERE voided_at IS NULL', t);
  EXECUTE format('CREATE TRIGGER %1$s_fill_lineage BEFORE INSERT ON %1$I FOR EACH ROW EXECUTE FUNCTION fill_lineage()', t);
  EXECUTE format('CREATE TRIGGER %1$s_immutable BEFORE UPDATE ON %1$I FOR EACH ROW EXECUTE FUNCTION enforce_fact_immutability()', t);
  EXECUTE format('CREATE TRIGGER %1$s_memory_index AFTER INSERT OR UPDATE OF voided_at ON %1$I FOR EACH ROW EXECUTE FUNCTION sync_memory_index(''FACT'')', t);
END $$;

-- Logs and decisions are immutable after insert.
CREATE TRIGGER coaching_events_immutable BEFORE UPDATE ON coaching_events
  FOR EACH ROW EXECUTE FUNCTION enforce_allowed_updates();
