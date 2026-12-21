-- Model attempt stats from coaching_events.validator_result.attempts (per-turn list written by S9).
-- Run as the table owner or with RLS bypassed, e.g. from backend/ with the container's psql:
--   docker compose exec -T postgres psql -U postgres -d ironpath < scripts/attempt_stats.sql
-- Change the interval to widen or narrow the window.

-- 1. Per stage: turns, how many needed a retry or a fallback, and how many failed outright.
WITH a AS (
  SELECT e.id, x.stage, x.model, x.try, x.outcome, x.s
  FROM coaching_events e,
       jsonb_to_recordset(e.validator_result->'attempts')
         AS x(stage text, model text, try int, outcome text, s numeric)
  WHERE e.occurred_at > now() - interval '7 days'
), per_turn AS (
  SELECT id, stage,
         count(*)                                     AS attempts,
         bool_or(outcome = 'ok')                      AS answered,
         bool_or(try > 1)                             AS retried,
         count(DISTINCT model) > 1                    AS fell_back,
         sum(s)                                       AS total_s
  FROM a GROUP BY id, stage
)
SELECT stage,
       count(*)                                          AS turns,
       count(*) FILTER (WHERE attempts = 1 AND answered) AS first_try_ok,
       count(*) FILTER (WHERE retried)                   AS retried,
       count(*) FILTER (WHERE fell_back)                 AS fell_back,
       count(*) FILTER (WHERE NOT answered)              AS failed,
       round(percentile_cont(0.5)  WITHIN GROUP (ORDER BY total_s)::numeric, 2) AS p50_s,
       round(percentile_cont(0.95) WITHIN GROUP (ORDER BY total_s)::numeric, 2) AS p95_s
FROM per_turn GROUP BY stage ORDER BY stage;

-- 2. Per model and outcome: which models fail, how, and how long each outcome takes.
SELECT x.stage, x.model, x.outcome, count(*) AS n,
       round(avg(x.s), 2) AS avg_s, round(max(x.s), 2) AS max_s
FROM coaching_events e,
     jsonb_to_recordset(e.validator_result->'attempts') AS x(stage text, model text, outcome text, s numeric)
WHERE e.occurred_at > now() - interval '7 days'
GROUP BY 1, 2, 3 ORDER BY 1, 2, n DESC;

-- 3. Which S8 checks reject drafts: one row per violation code, counted per draft
--    (validator_result.attempt_violations; draft 0 is the first reply, draft 1 the repair).
SELECT d.ord - 1 AS draft, split_part(v.code, ':', 1) AS violation, count(*) AS n
FROM coaching_events e,
     jsonb_array_elements(e.validator_result->'attempt_violations') WITH ORDINALITY AS d(viols, ord),
     jsonb_array_elements_text(d.viols) AS v(code)
WHERE e.occurred_at > now() - interval '7 days'
GROUP BY 1, 2 ORDER BY 1, n DESC;
