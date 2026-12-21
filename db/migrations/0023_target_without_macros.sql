-- 0023: a nutrition target may hold calories only (onboarding stage 6, decided 22 Dec 2026).
-- While a condition, pregnancy or medication_flag constraint is active, the coach gives no protein amount (prompt rule
-- 17), so the targets proposed for that user must not hold one either. All three macros, or none.
ALTER TABLE nutrition_targets
  ALTER COLUMN protein_g DROP NOT NULL,
  ALTER COLUMN fat_g     DROP NOT NULL,
  ALTER COLUMN carbs_g   DROP NOT NULL,
  ADD CONSTRAINT nutrition_targets_macros_together CHECK (num_nulls(protein_g, fat_g, carbs_g) IN (0, 3));
