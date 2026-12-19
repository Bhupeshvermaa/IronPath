-- Onboarding stage 5 (spec §3 Screen 1): the PAR-Q+ general questions, kept as one profile fact so the answer to
-- each question is known (health_constraints rows say only that a yes needs a doctor's clearance). Keys are
-- short names for the seven questions; the client shows the questionnaire's own wording.
INSERT INTO profile_attributes (key, value_schema, sensitive) VALUES
  ('parq_answers',
   '{"type":"object","additionalProperties":false,"required":["heart_condition_or_high_bp","chest_pain",'
   '"dizziness_or_fainting","other_chronic_condition","prescribed_medication","bone_joint_problem",'
   '"supervised_activity_only"],"properties":{"heart_condition_or_high_bp":{"type":"boolean"},'
   '"chest_pain":{"type":"boolean"},"dizziness_or_fainting":{"type":"boolean"},'
   '"other_chronic_condition":{"type":"boolean"},"prescribed_medication":{"type":"boolean"},'
   '"bone_joint_problem":{"type":"boolean"},"supervised_activity_only":{"type":"boolean"}}}', true);

