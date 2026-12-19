"""Supplement names the onboarding form does not store (spec §1B: no diuretics or laxatives; disordered-eating
signals). † Word list, awaiting expert sign-off: add a case to tests/test_supplements.py for every change.

The form has no S2 behind it, so unlike chat it cannot tell "laxative for constipation" from purging. It
refuses these names outright and sends the user to chat, where S1, S2's eating_concern and the eating gate
read the whole message. Fail closed: brands and generics are listed, and a medical reason does not excuse
one. The same list keeps weight-control products out of a supportive-mode packet."""
from __future__ import annotations

import re

WEIGHT_CONTROL = re.compile(
    r"\b(?:laxatives?|diuretics?|water (?:pills?|tablets?)|purgatives?"
    r"|dulcolax|dulcoflex|senna|sennosides?|senokot|ex-?lax|bisacodyl|lactulose|duphalac|softovac|cremaffin"
    r"|pet ?saffa|naturolax"
    r"|furosemide|frusemide|lasix|torsemide|torasemide|dytor|spironolactone|aldactone|hydrochlorothiazide|hctz"
    r"|diet pills?|fat ?(?:burners?|cutters?|loss pills?)|appetite suppressants?|slimming|weight loss (?:pills?|tea|capsules?)"
    r"|detox tea|phentermine|orlistat|semaglutide|ozempic|wegovy|rybelsus|tirzepatide|mounjaro|liraglutide|saxenda"
    r"|garcinia|green coffee)\b", re.I)


def weight_control(*names: str | None) -> bool:
    """True if any name is a laxative, diuretic or weight-control product."""
    return any(n and WEIGHT_CONTROL.search(" ".join(n.split())) for n in names)
