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
  remaining: Partial<Record<Nutrient, Left>> | null; // calories only under a medical constraint
  notes: string[];
};
export type Food = SupportiveFood | CountedFood;

export type Dashboard = { local_date: string; cards: { safety: Safety | null; today: Today; food: Food } };
