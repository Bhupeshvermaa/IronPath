-- 0019: when a pain began, as the user stated it (spec §1B "pain lasting > 7 days ... triggers a referral").
-- Decided 19 Dec 2026: a stated duration ("it has hurt for three weeks") counts toward the 7 days, not only the time
-- since the user first told the coach. Chat: S2 gives duration_days and S3 stores onset_date = the user's local date
-- minus it (S2 never writes a date itself). Form: stage 5's injury list takes an optional onset date, stored here and
-- on the constraint. NULL when the user did not say.
ALTER TABLE symptom_reports ADD COLUMN onset_date date
  CONSTRAINT symptom_onset_plausible CHECK (
    onset_date IS NULL OR onset_date BETWEEN date '1900-01-01' AND (reported_at AT TIME ZONE 'UTC')::date + 1);
