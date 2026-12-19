"""† The onboarding form's laxative, diuretic and weight-control list (app/domain/supplements.py), and S8 1.8.0:
supplement doses are grounded and check 13 bars fat-burner wording. Add a case here for every list change."""
from __future__ import annotations

import pytest

from app.domain.supplements import weight_control
from app.domain.validate import SUPPORTIVE_WORDING, quantities


@pytest.mark.parametrize("name", [
    "laxative", "Laxatives", "diuretic", "water pills", "water tablet", "Dulcolax", "dulcoflex", "senna",
    "sennosides", "Senokot", "Ex-Lax", "exlax", "bisacodyl", "lactulose", "Duphalac", "Softovac", "Cremaffin",
    "Pet Saffa", "furosemide", "frusemide", "Lasix", "torsemide", "Dytor", "spironolactone", "Aldactone", "HCTZ",
    "hydrochlorothiazide", "diet pills", "fat burner", "Fat Cutter", "fatburner", "appetite suppressant",
    "slimming tea", "weight loss tea", "detox tea", "phentermine", "orlistat", "semaglutide", "Ozempic", "Wegovy",
    "Rybelsus", "tirzepatide", "Mounjaro", "liraglutide", "Saxenda", "garcinia", "green coffee",
])
def test_the_form_sends_these_to_chat(name):
    assert weight_control(name)


@pytest.mark.parametrize("name", [
    "whey protein", "creatine monohydrate", "Vitamin D3 60K", "cholecalciferol", "omega-3", "fish oil",
    "magnesium glycinate", "zinc", "multivitamin", "B12", "methylcobalamin", "iron", "ferrous bisglycinate",
    "calcium citrate", "ashwagandha", "isabgol", "psyllium husk", "electrolytes", "ORS", "green tea",
    "coffee", "caffeine", "beta alanine", "ON Gold Standard Whey", "MuscleBlaze Biozyme", "HK Vitals",
])
def test_ordinary_supplements_are_stored(name):
    assert not weight_control(name)


@pytest.mark.parametrize("text, found", [
    ("Your 60,000 IU of vitamin D3 is taken monthly.", ["60,000 IU"]),
    ("Take 500 mg magnesium and 2 capsules of fish oil.", ["500 mg", "2 capsules"]),
    ("B12 at 0.0025 mg, 1 scoop of whey, 10 ml syrup, 2 tabs, 3 drops, 1 sachet, 400 mcg.",
     ["0.0025 mg", "1 scoop", "10 ml", "2 tabs", "3 drops", "1 sachet", "400 mcg"]),
    ("Missed 2 days? Fine.", ["2 days"]),
])
def test_supplement_doses_must_be_grounded(text, found):
    assert quantities(text) == found


@pytest.mark.parametrize("text", [
    "Keep taking it to burn fat.", "Your fat burner is fine.", "A fat cutter at 2 capsules is within the label dose.",
    "An appetite suppressant could help.", "Diet pills are an option.", "Slimming teas work for some people.",
    "Weight loss tea is popular.",
])
def test_supportive_mode_bars_weight_control_wording(text):
    assert SUPPORTIVE_WORDING.search(text)
