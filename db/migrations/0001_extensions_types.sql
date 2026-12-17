-- Iron Path v0.9 — spec v1.1 §2
-- Extensions and shared types. pgvector is not needed until v1.0 (conversation recall, §5).

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TYPE provenance     AS ENUM ('user_fact','recommendation','estimate');
CREATE TYPE capture_method AS ENUM ('form','chat_extraction','import','device','system');
CREATE TYPE weight_series  AS ENUM ('morning_fasted','post_workout','evening','unspecified');
CREATE TYPE rec_status     AS ENUM ('proposed','accepted','modified','active','rejected','expired','superseded');
CREATE TYPE coach_decision AS ENUM ('progress','maintain','modify','recover','escalate','none');
