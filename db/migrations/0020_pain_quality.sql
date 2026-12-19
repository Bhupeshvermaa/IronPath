-- 0020: how a pain feels, as the user said it (spec §1B: pain "described as sharp, in a joint ... stops that movement";
-- the pain toggle's "sharp or joint" vs "dull muscle ache"). Decided 19 Dec 2026: sharp or joint pain flags whatever
-- its score; a later report that does not say keeps it, until 0/10, "dull" or a resolve. NULL when the user did not say.
-- A pain report may now come without a score ("sharp pain in my knee"): the coach asks for one.
ALTER TABLE symptom_reports ADD COLUMN quality text
  CONSTRAINT symptom_quality_known CHECK (quality IS NULL OR quality IN ('sharp', 'joint', 'dull'));
