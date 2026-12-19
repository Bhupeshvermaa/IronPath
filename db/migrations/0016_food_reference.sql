-- What the coach needs to know about a food besides its numbers: whether a diet pattern rules it out,
-- what an allergy rule could match, and whether the weight is cooked or dry. Rows are loaded by
-- db/load_foods.py; no nutrition numbers are typed in here.

ALTER TABLE foods
  ADD COLUMN category    text,
  ADD COLUMN kind        text NOT NULL DEFAULT 'ingredient' CHECK (kind IN ('ingredient','dish')),
  ADD COLUMN state       text,                             -- 'cooked', 'dry', 'raw', 'as sold': what the weight refers to
  ADD COLUMN food_groups text[] NOT NULL DEFAULT '{}'      -- same names as GROUP_WORDS in app/domain/diet.py
    CHECK (food_groups <@ '{meat,fish,egg,dairy,root}'::text[]),
  ADD COLUMN contains    text[] NOT NULL DEFAULT '{}',     -- allergen and ingredient words, English and Hinglish
  ADD COLUMN note        text;

COMMENT ON COLUMN foods.kind IS 'dish = a mixed recipe whose full ingredients are not known; never offered to a user with an allergy or intolerance.';

-- db/load_foods.py updates a row in place, so food_log_items.food_id stays valid.
CREATE UNIQUE INDEX foods_source_ref_key ON foods (source, source_ref) WHERE source_ref IS NOT NULL;
