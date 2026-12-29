// What GET /api/v1/dashboard sends for the cards this app shows. The API publishes no response types, so these are
// written by hand from backend/app/api/routes.py (dashboard), workout_routes.today_card and nutrition_routes.food_card.
// A state the server adds later still arrives as a plain string: the cards check it before they show anything.

export type Hold = { value: { pattern: string | null; reason_code: string | null }; ref: string };
export type Safety = { holds: Hold[]; emergency_number: string };

export type Today = {
  state: string;
  blocked: string | null;
  notes: string[];
  planned: { ref: string; name: string; est_minutes: number | null; exercise_count: number } | null;
  open_session: { ref: string; started_at: string } | null;
};

export type Range = { value: number; low: number; high: number };
export type Left = { target: number; text: string };
export const NUTRIENTS = ["kcal", "protein_g", "carbs_g", "fat_g"] as const;
export type Nutrient = (typeof NUTRIENTS)[number];

export type SupportiveFood = { state: "supportive"; meals_logged: number };
export type CountedFood = {
  state: string;
  meals_logged: number;
  estimated: ({ partial: boolean } & Record<Nutrient, Range>) | null;
  uncounted_count: number;
  target_state: string;
  remaining: (Partial<Record<Nutrient, Left>> & { set_by?: string }) | null; // calories only under a medical constraint; set_by: "coach", or "user" for figures of their own
  notes: string[];
};
export type Food = SupportiveFood | CountedFood;

// readings and days_covered are for the one series the coach follows, in the last three weeks. withheld: supportive mode.
export type Progress = {
  weight: {
    state: string;
    series: string | null;
    trend: { value: number; unit: string; as_of: string } | null;
    readings: number | null;
    readings_needed: number | null;
    days_covered: number | null;
    days_needed: number | null;
    latest?: { value: number; unit: string; series: string; as_of: string } | null;
  };
  waist: { value: number; unit: string; as_of: string } | null;
};

// Worked out when asked, from today's facts alone. told_only: facts and no verdict. lighter_session: today's targets are lighter for it.
type Told<T> = { value: T; ref: string } | null;
export type Readiness = {
  state: string;
  told: { sleep_hours: Told<number>; sleep_quality: Told<number>; sleep_fragmented: Told<boolean>; energy: Told<number>; stress: Told<number>; max_soreness: Told<number> };
  estimate: { value: { level: string; reasons: string[] } } | null;
  lighter_session: boolean;
};

/** Every line is the server's own finished sentence. next: the last finished session only; empty while training is blocked or on a tired day. */
export type CoachNote = { type: string; lines: string[]; next?: { name: string; line: string }[] };
export type Coach = { state: string; note: CoachNote | null };

export type Dashboard = {
  local_date: string;
  setup_done?: boolean; // only false holds anything back
  cards: { safety: Safety | null; readiness?: Readiness; today: Today; coach_note?: Coach; food: Food; progress?: Progress };
};

// ---------- today's workout (backend/app/api/workout_routes.py) ----------
/** The coach's next target. text, words and effort are finished sentences; decision "swap" has words only.
 *  load_kg: the total in kg, also when it is marked in lb. set_loads: when the sets don't all have the same weight. */
export type Next = { decision: string; text: string; words: string[]; effort: string | null; load_kg?: number | null; load_unit?: string | null; set_loads?: number[] | null };
type Last = { text: string | null } | null;
/** How an exercise is counted. implement_count: the dumbbells held. */
export type Lift = { name: string; load_type: string; load_mode: string | null; implement_count: number | null; per_side: boolean };
export type PlannedExercise = Lift & { plan_exercise_id: string; rest_seconds: number; next: Next | null; last_time: LastTime };
/** load is as marked, in load_unit; load_kg is null for a slab, whose weight is unknown. */
export type LoggedSet = {
  id: string; set_index: number; is_warmup: boolean; load: number | null; load_unit: string | null; stack_slab: number | null; load_kg: number | null;
  reps: number | null; duration_seconds: number | null; rir: number | null;
  pain?: { score: number; region: string; quality: string | null } | null; // region as words, such as "left knee"
};
type LastTime = { text: string | null; sets?: Pick<LoggedSet, "load_unit">[] } | null;
export type OpenExercise = {
  id: string; plan_exercise_id?: string; exercise: Lift & { id?: string }; substituted_for_id?: string | null; target: { rest_seconds: number } | null; next: Next | null; sets: LoggedSet[]; last_time: LastTime;
};
/** Every number, region and safety sentence for pain on a set is the server's: this app keeps none of its own. */
export type PainRules = {
  flag_from: number; flag_qualities: string[]; severe_from: number; red_regions: string[]; regions: string[]; sided: string[];
  stop_text: string; relief_text: string; emergency_number: string;
};
export type SwapOption = { exercise_id: string; name: string };
export type OpenSession = { id: string; started_at: string; exercises: OpenExercise[]; cardio?: LoggedCardio[]; notes?: string | null };
/** Cardio. workout_session_id: the workout it is part of. capture_method: "form" here, something else when it was told in chat. */
export type LoggedCardio = {
  id: string; modality: string; started_at: string; duration_min: number; distance_km: number | null; incline_pct: number | null; speed_kmh: number | null;
  intensity: string | null; notes: string | null; pain: LoggedSet["pain"]; workout_session_id?: string | null; capture_method?: string;
};
export type Workout = {
  local_date: string; state: string; blocked: string | null; notes: string[];
  planned: { plan_session_id: string; name: string; est_minutes: number | null; exercises: PlannedExercise[] } | null;
  open_session: OpenSession | null;
  today_sessions: { id: string; status: string }[];
  pain_rules: PainRules;
};
/** A finished session. review: the coach's, stored when it was finished; its targets are null while training is blocked. */
export type Finished = {
  id: string; status: string; exercises: { id: string; exercise: { name: string }; sets: LoggedSet[] }[];
  session_rpe?: number | null; cardio?: LoggedCardio[];
  review: { value: {
    sets: number; volume_kg: number; cardio_minutes: number; words: string[];
    exercises: { name: string; sets_done: number; sets_planned: number | null; slab_sets: number; next: Next | null }[];
  } } | null;
};

// ---------- sleep and weight (backend/app/api/body_routes.py) ----------
/** told_with: what was told in the same entry, which goes with it when it is removed. */
export type Night = { id: string; hours: number; date: string; told_with: string[] };
/** No kg in supportive mode. */
export type Weight = { id: string; kg?: number; measured_at: string; date: string; series: string };
export type BodyDay = {
  date: string; today: string; timezone: string; limits: { kg: [number, number]; sleep_hours: [number, number] }; sleep: Night[]; weights: Weight[]; feeling: Feeling;
};
/** The day's newest answers. Energy and stress: 1 is very low, 5 is very high. */
export type Answers = { energy: number; stress: number; sleep_fragmented: boolean };
export type Feeling = { [K in keyof Answers]: { value: Answers[K]; id: string } | null };
export type BodyRequest = { id: string } & (
  | { what: "sleep"; body: { hours: number; date: string; replaces_id?: string } }
  | { what: "weight"; body: { kg: number; measured_at: string; series: string; replaces_id?: string } }
  | { what: "feeling"; body: { date: string } & Partial<Answers> }
);
/** The entry a refused one would stand beside. */
export type Existing = { id: string; kg?: number; hours?: number; measured_at?: string };

// ---------- the meal logger (backend/app/api/nutrition_routes.py) ----------
export type Portion = { label: string; grams: number };
export type DayFood = {
  ref: string;
  name: string;
  quantity: number | null;
  unit: string | null;
  portion: Portion | null;
  quantity_provenance: string | null; // user_fact, estimate, or null when no amount was given
};
export type DayMeal = { ref: string; eaten_at: string; meal_slot: string | null; text: string | null; foods: DayFood[] };
/** type: "meal" for one told in chat, "food" for a typed one. */
export type Uncounted = { type: string; ref: string; name: string | null; meal_ref: string; meal_slot: string | null; why: string };
export type SupportiveDay = { date: string; meals: DayMeal[] };
export type CountedDay = SupportiveDay & Pick<CountedFood, "estimated" | "target_state" | "remaining" | "notes"> & { uncounted: Uncounted[] };
export type Day = SupportiveDay | CountedDay;

export type LogItem = {
  id: string;
  food_id: string | null;
  name: string | null;
  quantity: number | null;
  unit: string | null;
  amount_is: string | null; // yours, assumed, or null
  custom: boolean;
};
export type DietNote = { kind: string; food: string; text: string };
export type LogMeal = {
  id: string;
  eaten_at: string;
  meal_slot: string | null;
  items: LogItem[];
  saved_meal_id: string | null;
  notes: string | null;
  diet_notes: DietNote[];
};

export type FoundFood = {
  id: string;
  name: string;
  weight_is: string;
  portion: Portion | null;
  start_with: { quantity: number; unit: string };
};
export type Limits = { max_grams: number; max_portions: number; max_count: number; max_items: number };
export type FoodSearch = { foods: FoundFood[]; several?: boolean; custom_units: string[]; limits: Limits };

export type MealItem = { food_id?: string; name?: string; quantity?: number; unit?: string; assumed?: boolean };
export type MealBody = {
  idempotency_key: string;
  eaten_at: string;
  meal_slot: string;
  items: MealItem[];
  replaces_id?: string;
  saved_meal_id?: string;
  notes?: string;
};
export type MealRequest = { id: string; body: MealBody };
export type NoteEffect = { level: string; text: string | null; support: string | null; hint: string | null };
export type SavedAnswer = { note_effect: NoteEffect | null };

export type CopyRequest = { id: string; idempotency_key: string; eaten_at: string; meal_slot: string };
/** The new meal, the day it came from, and that day's meals told only in chat, which have no foods to copy. */
export type CopiedMeal = LogMeal & SavedAnswer & { copied_from_date: string; not_copied: { ref: string; text: string | null }[] };

// ---------- saved meals (backend/app/api/saved_meal_routes.py) ----------
export type SavedItem = Omit<LogItem, "id"> & { portion: Portion | null };
/** last_used_at comes with the list only. */
export type SavedMeal = { id: string; name: string; items: SavedItem[]; last_used_at?: string | null };
export type SavedRequest = { id: string; body: { idempotency_key: string; name: string; items: MealItem[]; replaces_id?: string } };

// ---------- the coach ----------
/** A change the coach offers. summary: the server's words for it; null when they are lost. */
export type Card = { confirm_id: string; kind: string; summary: string | null };
/** The coach's reply. degraded: the message couldn't be read, and nothing of it was saved. */
export type Reply = {
  message_markdown: string; safety_level: string; receipts: { summary: string }[]; confirmations: Card[]; question?: string | null;
  support?: { text: string } | null; relief?: { text: string } | null; degraded?: string; event_id?: string;
};
/** A message from before, as the server lets it be read today. hidden: text is null then. key: the one the user's message was sent under. */
export type OldMessage = { id: string; created_at: string; hidden: boolean; text: string | null } & ({ from: "user"; key: string | null }
  | { from: "coach"; event_id: string | null; question: string | null; receipts: { summary: string }[]; support: { text: string } | null; relief: { text: string } | null });
