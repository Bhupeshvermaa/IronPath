"""Build db/foods/indian_protein_foods.json from USDA FoodData Central downloads.

The numbers are copied by this script from the USDA files; nobody types them. What is written by hand
is SPEC: which USDA record stands for which Indian food, its names, and what it contains.

Usage (only needed to change the list; the JSON is committed):
  python db/build_foods.py DIR
DIR holds the unpacked CSV folders of these downloads from https://fdc.nal.usda.gov/download-datasets
  SR Legacy 2018-04, FNDDS survey foods 2024-10-31, and for package labels branded foods 2026-10-29.

Left out on purpose:
  - IFCT 2017 values: not until ICMR-NIN permission is in writing (spec §4).
  - USDA's own "paneer" (it keeps the whey: 22 g carbs per 100 g), "idli" (made with split peas) and
    "palak paneer" (made with cottage cheese). Paneer and soya chunks use medians of package labels.
  - Ragi, bajra, sattu, hilsa, pomfret: USDA has no matching record, so they have no numbers here.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from statistics import median

OUT = Path(__file__).parent / "foods" / "indian_protein_foods.json"
NUTRIENTS = {"1008": "kcal", "1003": "protein_g", "1005": "carbs_g", "1004": "fat_g", "1079": "fibre_g",
             "208": "kcal", "203": "protein_g", "205": "carbs_g", "204": "fat_g", "291": "fibre_g"}
ML_PER_CUP = 236.588
KATORI_ML, GLASS_ML = 150, 250        # † household sizes, to be confirmed by the dietitian

THICK = "Boiled and drained, no oil. A thin, watery dal has less per katori."
PULSE = ["dal", "pulse", "legume"]
MILK = ["milk", "dairy", "lactose", "doodh"]
FISH = ["fish", "seafood", "machli"]

# (name, dataset, fdc id(s), category, state, food_groups, contains, aliases, portion, note)
# portion: ("katori" | "glass", grams in one US cup) or (label, grams), grams from the USDA portion table.
SPEC = [
    ("Masoor dal, boiled", "sr", 172421, "pulse", "cooked", [], PULSE + ["lentil"], ["masoor", "masur", "red lentil", "lentils"], ("katori", 198), THICK),
    ("Moong dal, boiled", "sr", 174257, "pulse", "cooked", [], PULSE + ["mung"], ["moong", "mung", "green gram"], ("katori", 202), THICK),
    ("Toor (arhar) dal, boiled", "sr", 172437, "pulse", "cooked", [], PULSE + ["pigeon pea"], ["toor", "tur", "tuvar", "arhar", "pigeon peas"], ("katori", 168), THICK),
    ("Urad dal, boiled", "sr", 172427, "pulse", "cooked", [], PULSE, ["urad", "black gram"], ("katori", 180), THICK),
    ("Chickpeas (chole, chana), boiled", "sr", 173757, "pulse", "cooked", [], PULSE + ["chickpea", "gram"], ["chana", "chole", "chhole", "kabuli chana", "kala chana", "chickpeas", "chickpea"], ("katori", 164), THICK),
    ("Rajma, boiled", "sr", 173740, "pulse", "cooked", [], PULSE + ["kidney bean", "beans"], ["rajma", "kidney beans"], ("katori", 177), THICK),
    ("Lobia (chawli), boiled", "sr", 173759, "pulse", "cooked", [], PULSE + ["cowpea", "beans"], ["lobia", "chawli", "black eyed peas", "cowpeas"], ("katori", 171), THICK),
    ("Matki (moth beans), boiled", "sr", 172426, "pulse", "cooked", [], PULSE + ["beans"], ["matki", "moth", "moth beans"], ("katori", 177), THICK),
    ("Matar dal (split peas), boiled", "sr", 172429, "pulse", "cooked", [], PULSE + ["pea", "peas"], ["matar dal", "split peas"], ("katori", 196), THICK),
    ("Val (hyacinth beans), boiled", "sr", 175211, "pulse", "cooked", [], PULSE + ["beans"], ["val", "vaal", "hyacinth beans"], ("katori", 194), THICK),
    ("Moong sprouts, boiled", "sr", 169137, "vegetable", "cooked", [], PULSE + ["mung", "sprouts"], ["moong sprouts", "sprouts", "ankurit moong"], ("katori", 124), None),
    ("Dal with ghee", "fndds", 2707427, "pulse", "cooked", ["dairy"], PULSE + MILK + ["lentil", "ghee", "butter"], ["dal", "daal", "dhal", "dal tadka", "dal fry"], ("katori", 240), "USDA recipe: lentils, ghee and salt. Home recipes vary."),
    ("Chole cooked in oil", "fndds", 2707415, "pulse", "cooked", [], PULSE + ["chickpea", "gram"], ["chole masala", "chana masala"], ("katori", 185), "USDA recipe: chickpeas, oil and salt, no gravy. Home recipes vary."),
    ("Masoor dal, dry", "sr", 172420, "pulse", "dry", [], PULSE + ["lentil"], ["dry masoor"], None, None),
    ("Moong dal, dry", "sr", 174256, "pulse", "dry", [], PULSE + ["mung"], ["dry moong"], None, None),
    ("Toor (arhar) dal, dry", "sr", 172436, "pulse", "dry", [], PULSE + ["pigeon pea"], ["dry toor"], None, None),
    ("Chickpeas (chole, chana), dry", "sr", 173756, "pulse", "dry", [], PULSE + ["chickpea", "gram"], ["dry chana"], None, None),
    ("Besan", "sr", 174288, "pulse", "dry", [], PULSE + ["chickpea", "gram"], ["besan", "gram flour", "chickpea flour"], None, "Dry flour, before cooking."),
    ("Soya chunks, dry", "label", [2679315, 2105791, 2671857], "soy", "dry", [], ["soy", "soya", "soybean", "legume"], ["soya chunks", "soy chunks", "soya chunk", "nutrela", "meal maker", "soya badi"], None, "Weigh before soaking: soaked chunks are mostly water."),
    ("Soybeans, boiled", "sr", 174271, "soy", "cooked", [], ["soy", "soya", "legume", "beans"], ["soybean", "soybeans", "soyabean", "bhatmas"], ("katori", 172), THICK),
    ("Tofu, firm", "sr", 172448, "soy", "as sold", [], ["soy", "soya", "legume"], ["tofu", "soya paneer", "soy paneer"], None, "Brands vary; check the pack."),
    ("Tempeh, cooked", "sr", 172467, "soy", "cooked", [], ["soy", "soya", "legume"], ["tempeh"], None, None),
    ("Soy milk, unsweetened", "fndds", 2705405, "soy", "as sold", [], ["soy", "soya", "legume"], ["soy milk", "soya milk"], ("glass", 244), "Brands vary; check the pack."),
    ("Paneer", "label", [2053888, 1958246, 2429587, 2597884, 2317191], "dairy", "as sold", ["dairy"], MILK + ["cheese", "cottage cheese"], ["paneer", "cottage cheese"], None, "Brands vary, and low-fat paneer has fewer calories; check the pack."),
    ("Curd (dahi), whole milk", "sr", 171284, "dairy", "as sold", ["dairy"], MILK + ["yogurt", "curd"], ["curd", "dahi", "yogurt", "yoghurt"], ("katori", 245), None),
    ("Curd (dahi), low fat", "sr", 170886, "dairy", "as sold", ["dairy"], MILK + ["yogurt", "curd"], ["low fat curd", "low fat dahi"], ("katori", 245), None),
    ("Greek yogurt, plain, nonfat", "sr", 170894, "dairy", "as sold", ["dairy"], MILK + ["yogurt", "curd"], ["greek yogurt", "greek yoghurt", "greek curd"], None, "Brands vary; check the pack."),
    ("Milk, whole", "sr", 171265, "dairy", "as sold", ["dairy"], MILK, ["milk", "doodh", "cow milk"], ("glass", 244), None),
    ("Buffalo milk", "sr", 171280, "dairy", "as sold", ["dairy"], MILK, ["buffalo milk"], ("glass", 244), None),
    ("Egg, whole, boiled", "sr", 173424, "egg", "cooked", ["egg"], ["egg", "eggs", "anda"], ["egg", "eggs", "anda", "ande", "boiled egg", "boiled eggs"], ("1 large egg", 50), None),
    ("Egg white", "sr", 172183, "egg", "raw", ["egg"], ["egg", "eggs", "anda"], ["egg white", "egg whites"], ("1 large egg white", 33), "Weighed raw; cook before eating."),
    ("Chicken breast, skinless, roasted", "sr", 171477, "poultry", "cooked", ["meat"], ["chicken", "poultry", "meat"], ["chicken", "chicken breast", "murgh"], None, "Plain, without gravy or added oil."),
    ("Goat meat (mutton), roasted", "sr", 175304, "meat", "cooked", ["meat"], ["mutton", "goat", "meat", "red meat"], ["mutton", "goat", "gosht"], None, "Plain, without bone, gravy or added oil."),
    ("Carp (rohu and catla are carps), cooked", "sr", 174185, "fish", "cooked", ["fish"], FISH, ["rohu", "catla", "katla", "carp"], None, "USDA common carp, plain. Rohu and catla are related fish; their own values may differ."),
    ("Mackerel (bangda), cooked", "sr", 171994, "fish", "cooked", ["fish"], FISH, ["mackerel", "bangda", "ayala"], None, "USDA Pacific mackerel, plain. Indian mackerel may differ."),
    ("Salmon, cooked", "sr", 175168, "fish", "cooked", ["fish"], FISH, ["salmon"], None, "Plain, farmed Atlantic salmon."),
    ("Tuna, canned in water", "sr", 171986, "fish", "as sold", ["fish"], FISH, ["tuna"], None, "Drained weight."),
    ("Prawns, cooked", "sr", 171971, "fish", "cooked", ["fish"], FISH + ["prawn", "shrimp", "shellfish", "crustacean", "jhinga"], ["prawn", "prawns", "shrimp", "jhinga"], None, "Plain, without gravy or added oil."),
    ("Roti (chapati), whole wheat", "fndds", 2707713, "grain", "cooked", [], ["wheat", "gluten", "atta", "gehu"], ["roti", "chapati", "chapathi", "phulka"], ("1 medium roti, 7 inch", 40), "Made with some oil. A dry phulka has fewer calories."),
    ("Rice, white, cooked", "sr", 169757, "grain", "cooked", [], ["rice", "chawal"], ["rice", "chawal", "white rice"], ("katori", 158), None),
    ("Rice, brown, cooked", "sr", 169704, "grain", "cooked", [], ["rice", "chawal"], ["brown rice"], ("katori", 202), None),
    ("Oats, dry", "sr", 169705, "grain", "dry", [], ["oats", "gluten"], ["oats"], None, None),
    ("Jowar flour", "sr", 168943, "grain", "dry", [], ["jowar", "sorghum"], ["jowar", "jowar atta", "sorghum"], None, "Dry flour, before cooking."),
    ("Rajgira (amaranth), cooked", "sr", 170683, "grain", "cooked", [], ["amaranth"], ["rajgira", "ramdana", "amaranth"], ("katori", 246), None),
    ("Quinoa, cooked", "sr", 168917, "grain", "cooked", [], ["quinoa"], ["quinoa"], ("katori", 185), None),
    ("Green peas, boiled", "sr", 170420, "vegetable", "cooked", [], ["pea", "peas", "matar", "legume"], ["green peas", "matar", "peas"], ("katori", 160), None),
    ("Palak (spinach), boiled", "sr", 168463, "vegetable", "cooked", [], ["spinach"], ["palak", "spinach"], ("katori", 180), None),
    ("Peanuts, roasted", "sr", 173806, "nut_seed", "as sold", [], ["peanut", "groundnut", "moongphali", "nut", "nuts", "legume"], ["peanut", "peanuts", "moongphali", "groundnut", "groundnuts"], ("1 small handful", 28.35), None),
    ("Almonds", "sr", 170567, "nut_seed", "raw", [], ["almond", "badam", "nut", "nuts", "tree nut"], ["almond", "almonds", "badam"], ("1 small handful", 28.35), None),
    ("Chia seeds", "sr", 170554, "nut_seed", "dry", [], ["chia", "seed", "seeds"], ["chia"], None, None),
    ("Flaxseed (alsi)", "sr", 169414, "nut_seed", "dry", [], ["flax", "alsi", "seed", "seeds"], ["flax", "flaxseed", "flaxseeds", "alsi"], ("1 tablespoon, ground", 7), None),
    ("Sesame seeds (til)", "sr", 170150, "nut_seed", "dry", [], ["sesame", "til", "seed", "seeds"], ["sesame", "til"], ("1 tablespoon", 9), None),
    ("Guava", "sr", 173044, "fruit", "raw", [], ["guava", "amrud"], ["guava", "amrud"], ("1 small guava", 55), None),
    ("Papaya", "sr", 169926, "fruit", "raw", [], ["papaya", "papita"], ["papaya", "papita"], None, None),
]

DISHES = {"Dal with ghee", "Chole cooked in oil"}


def _read(root: Path, part: str, wanted: set[str]) -> tuple[dict[str, str], dict[str, dict[str, float]]]:
    found = [p.parent for p in root.glob("*/**/food.csv") if part in str(p)]
    if len(found) != 1:
        sys.exit(f"expected one unpacked '{part}' folder under {root}, found {len(found)}")
    with open(found[0] / "food.csv", encoding="utf-8", newline="") as f:
        names = {r["fdc_id"]: r["description"] for r in csv.DictReader(f) if r["fdc_id"] in wanted}
    values: dict[str, dict[str, float]] = {}
    with open(found[0] / "food_nutrient.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["fdc_id"] in wanted and r["nutrient_id"] in NUTRIENTS:
                values.setdefault(r["fdc_id"], {})[NUTRIENTS[r["nutrient_id"]]] = float(r["amount"])
    return names, values


def build(root: Path) -> list[dict]:
    parts = {"sr": "sr_legacy", "fndds": "survey_food", "label": "branded_food"}
    data = {}
    for ds, part in parts.items():
        ids = {str(i) for s in SPEC if s[1] == ds for i in (s[2] if isinstance(s[2], list) else [s[2]])}
        data[ds] = _read(root, part, ids)
    rows = []
    for name, ds, ref, category, state, groups, contains, aliases, portion, note in SPEC:
        ids = [str(i) for i in (ref if isinstance(ref, list) else [ref])]
        names, values = data[ds]
        missing = [i for i in ids if i not in names or "protein_g" not in values.get(i, {}) or "kcal" not in values[i]]
        if missing:
            sys.exit(f"{name}: no USDA values for {missing}")
        per_100g = {}
        for key in ("kcal", "protein_g", "carbs_g", "fat_g", "fibre_g"):
            got = [values[i][key] for i in ids if key in values[i]]
            if got:                                     # USDA has no fibre figure for a few foods: left out, never 0
                per_100g[key] = round(median(got), 1)
        units = {}
        if portion:
            label, grams = portion
            if label in ("katori", "glass"):
                ml = KATORI_ML if label == "katori" else GLASS_ML
                label, grams = f"1 {label} ({ml} ml)", grams * ml / ML_PER_CUP
            units = {"label": label, "grams": round(grams)}
        basis = {"usda_descriptions": [names[i] for i in ids]}
        if len(ids) > 1:
            p = [values[i]["protein_g"] for i in ids]
            basis.update(method="median of package labels", protein_g_range=[round(min(p), 1), round(max(p), 1)])
        rows.append({
            "name": name, "aliases": aliases, "source": "label" if ds == "label" else "usda_fdc",
            "source_ref": "FDC " + ", ".join(ids), "category": category,
            "kind": "dish" if name in DISHES else "ingredient",
            "state": state, "food_groups": groups, "contains": contains, "per_100g": per_100g,
            "household_units": units, "recipe_basis": basis, "note": note})
    return rows


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    foods = build(Path(sys.argv[1]))
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(foods, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(foods)} foods -> {OUT}")
