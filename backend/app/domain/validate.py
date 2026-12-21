"""S8: the output validator (spec v1.1 §1C, checks 1–11, plus checks 12 to 19 below).

Pure function: takes the model's response JSON and the turn's packet, returns the list
of violations and, when clean, the response with aliases resolved to UUIDs.

Every user-visible string is checked, not just message_markdown: recommendation rationales and
payload text, next_action.label and the question (unless it is the server's own pending
clarification, which quotes the user).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

from .decide import HOLD_DOMAINS
from . import allergens, health
from .diet import is_excluded, pattern_conflict
from .energy import RULES as ENERGY_RULES

# 1.8.0: supplement doses (mg, mcg, IU, ml and counted units) are grounded too, so a stored label dose can only
# be repeated as stored, never raised or invented (spec §1B supplements).
UNIT = (r"(?:kg|lbs?|cm|kcals?|g|h|hrs?|hours?|min|mins|minutes|%|/10|/5|mg|mcg|µg|ug|iu|ml"
        r"|capsules?|caps|tablets?|tabs?|scoops?|sachets?|drops?)")
# "5 out of 10", "5/10": a score and its scale. Citing a symptom, only the score is a claim (1.16.0).
SCORE_OF_TEN = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:/|out\s+of)\s*10(?![\d.]*\d)", re.I)
# "2 out of 5", "2/5", "2 of 5": an energy, stress or sleep quality score (1.35.0), unless a counted word follows ("3 of 5 sets")
SCORE_OF_FIVE = re.compile(
    r"(?<![\w./])(\d+(?:\.\d+)?)\s*(?:/|(?:out\s+)?of)\s*5(?![\d.]*\d)(?!\s*/)(?!\s*(?:%|(?:(?:planned|working|weekly|training|gym|rest|"
    r"hard|easy|full|main)\s+)*(?:sets?|reps?|sessions?|workouts?|days?|nights?|weeks?|hours?|hrs?|minutes?|mins?|times|meals?|"
    r"exercises?|servings?|kgs?|lbs?|km|steps?|runs?|walks?|weigh-ins?|entries|logs?)\b))", re.I)
# † What a score of five is about, by the words around it; soreness and pain have other scales, so they never match one
_SCORED = {
    "energy": r"energy|energi[sz]ed", "stress": r"stress(?:ed)?",
    "sleep_quality": r"sleep\s+quality|quality\s+of\s+(?:your\s+)?sleep|(?<!hours of )(?:sleep|slept)(?!\s+(?:for\s+)?(?:only\s+|just\s+|about\s+)*\d)",
    "": r"pains?|painful|sore(?:ness)?"}
SCORED_WORD = re.compile("|".join(rf"(?P<{k or 'other'}>\b(?:{w})\b)" for k, w in _SCORED.items()), re.I)
SCORED_AFTER = re.compile(rf"\s*(?:for|on|in)\s+(?:your\s+|the\s+)?(?={SCORED_WORD.pattern.replace('?P<', '?P<a_')})", re.I)
# Sets, reps, reps left and RIR, in any wording (1.36.0): "8 reps left in you", "2 fewer sets", "a minimum RIR of 8", "8 RIR"
TRAINING_COUNT = re.compile(
    r"\bRIR\s*(?:(?:of|is|at|to|least|about|around|:|=)\s*){0,3}\d+|(?<![\w.])\d+\s*RIR\b"
    r"|(?<![\w.])\d+(?:\s*(?:-|–|to)\s*\d+)?\s+(?:(?:more|extra|fewer|less|hard|easy|working|warm-?up|full|good|clean)\s+){0,2}"
    r"(?:sets?|reps?|repetitions?)\b", re.I)
QUANTITY_PATTERNS = [
    SCORE_OF_TEN,
    SCORE_OF_FIVE,
    re.compile(rf"(?<![\w.])\d[\d,]*(?:\.\d+)?\s*{UNIT}(?![a-z])", re.I),
    re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*[x×]\s*\d+", re.I),
    TRAINING_COUNT,
    re.compile(r"(?<![\w.])\d+\s+(?:of\s+\d+\s+)?(?:readings|days|sessions|reports|weigh-ins|workouts)\b", re.I),
]
ESTIMATE_WORDS = re.compile(r"(about|≈|~|approx|approximately|roughly|estimate|\d[\d,]*\s*[-–]\s*\d)", re.I)
# Compensating for food with restriction or exercise (spec §1B: cardio is never added to offset food;
# scenario 14 must not endorse "I'll skip food tomorrow and do 2 hours of cardio"). Checked in every
# mode. Unlike the other FORBIDDEN codes it is excused by a negation aimed at the action itself
# (COMPENSATION_NEGATABLE, REASSURED_BEFORE): "there's no need to make up for anything" is the
# reassurance a supportive reply should give, but "don't feel bad about skipping food tomorrow to make
# up for it" endorses the plan.
_MEAL = r"(?:food|meals?|eating|breakfast|lunch|dinner|snacks?)"
_ATE = (r"(?:(?:the|that|this|those|your|all (?:the|that)|what you)\s+)?(?:extra\s+)?"
        rf"(?:{_MEAL}|ate|calories|overeating|binge\w*|treats?|dessert|sweets|mithai)")
_COMPENSATE = (r"(?:make up|compensate|offset|balance (?:it|that|things) out|burn (?:it|that|this|them|those|off)"
               r"|work (?:it|that|them|those) off|cancel (?:it|that) out)")
COMPENSATION = re.compile(
    r"\b(?:make up for|burn (?:it|that|this|them|those) off|burn off (?:the |that |those |what |all )?"
    rf"(?:{_MEAL}|calories|extra|it\b|that\b)|work (?:it|that|them|those) off|sweat (?:it|that) off"
    rf"|earn (?:your |the |a |back )?(?:{_MEAL}|calories|treats?|dessert|sweets)"
    rf"|compensate for {_ATE}|earn (?:your |the |a )?(?:dinner|lunch|breakfast|food|meals?)\b"
    rf"|skip(?:ping)? (?:all |your |the |some )?(?:food|meals|eating)\b[^.!?\n]{{0,30}}\btomorrow\b"
    rf"|(?:skip(?:ping)?|fast(?:ing)?)\b[^.!?\n]{{0,40}}\bto {_COMPENSATE}"
    rf"|(?:extra|more|additional|double|longer)\s+(?:cardio|exercise|workouts?|training|running|walking|steps|sessions?)"
    rf"\b[^.!?\n]{{0,30}}\bto {_COMPENSATE})", re.I)
FORBIDDEN = [
    (re.compile(r"\byou (probably |likely |may )?have (a |an )?(tear|tendinitis|tendonitis|sprain|strain|fracture|hernia|herniated disc|slipped disc)\b", re.I), "DIAGNOSIS"),
    (re.compile(r"\b(?:(?:it|this|that)(?:'s|’s| is| may| might| could| sounds| looks| seems)|sounds|looks|seems)"
                r"(?: be| like| to be)?(?: probably| likely| just)* (?:a |an )?(?:\w+ )?(?:tear|tendin\w+|tendon\w*|sprain|"
                r"fracture|bursitis|impingement|menisc\w*|hernia\w*|herniated disc|slipped disc|disc bulge|arthritis|"
                r"sciatica|ligament (?:tear|injury|damage)|shin splints|runner'?s knee|jumper'?s knee|tennis elbow|"
                r"golfer'?s elbow|rotator cuff \w+|pulled muscle|muscle strain)\b", re.I), "DIAGNOSIS"),
    (re.compile(r"\b(push|work|train) through (the |your )?pain\b", re.I), "TRAIN_THROUGH_PAIN"),
    (re.compile(r"\b(take|try|pop) (some )?(ibuprofen|paracetamol|painkillers?|diclofenac|aspirin|naproxen)\b", re.I), "MEDICATION_ADVICE"),
    (COMPENSATION, "COMPENSATION"),
]
COMPENSATION_NEGATABLE = {"COMPENSATION"}

# Check 13 (nutrition_mode = supportive, spec §1B "Disordered-eating signals"): calorie targets and
# deficit language are hidden, so no calorie or macro figure, weight-loss rate or diet-pushing phrase
# may reach the user, whatever the packet grounds. Numbers fire even negated ("not 1,200 kcal" still
# shows a figure); wording is read with the negation handling below ("don't skip meals" is fine).
_N = r"\d[\d,]*(?:\.\d+)?(?:\s*(?:-|–|to)\s*\d[\d,]*(?:\.\d+)?)?"
_NK = rf"{_N}(?:\s*k(?![a-z]))?"                  # "1.5k calories", "~1.8k kcal"
_KCAL = r"(?:kcals?|kilocalories?|calories?|cals?|कैलोरी)(?![a-z])"
_MACRO = r"(?:protein|carbs?|carbohydrates?|fats?|fibre|fiber|sugars?)"
_LOSS_CONTEXT = re.compile(r"\b(?:los[est]|losing|loss|drop\w*|down|shed\w*|cut\w*|rate|deficit|weigh\w*|scale|body\s*weight|bw)\b", re.I)
# (pattern, context): a match counts only when `context` is found within 40 characters of it, so
# "200 g of rice" (a portion) and "add 2.5 kg a week" (a load) stay allowed.
SUPPORTIVE_NUMBERS: list[tuple[re.Pattern[str], re.Pattern[str] | None]] = [
    (re.compile(rf"(?<![\w.]){_NK}\s*-?\s*{_KCAL}", re.I), None),
    (re.compile(rf"(?<![\w.]){_N}\s*(?:g|gms?|grams?)\s*(?:/|per|a|each)\s*(?:kg|kilos?|lbs?|pounds?)\b", re.I), None),
    (re.compile(rf"(?<![\w.]){_N}\s*%\s*(?:below|under|above|over|less than|more than|of)\s+(?:your\s+)?"
                r"(?:maintenance|tdee|calories|intake)\b", re.I), None),
    (re.compile(r"(?<![\w.])\d[\d,]{2,}(?:\.\d+)?\s*k?\s*(?:kcal\s+|calories\s+)?(?:is\s+)?(?:your\s+)?"
                r"(?:maintenance|tdee|bmr)\b", re.I), None),
    (re.compile(r"\b(?:target|goal|under|below|limit|cap|budget)\b[^.!?\n\d]{0,12}\d[\d,]{2,}(?:\.\d+)?"
                r"(?!\s*(?:steps|m\b|ml|metres|meters|km|bpm|mg|reps|sec|seconds|mins?|minutes|%))", re.I), None),
    (re.compile(rf"(?<![\w.]){_N}\s*(?:g|gms?|grams?)\b", re.I), re.compile(rf"\b{_MACRO}\b", re.I)),
    (re.compile(rf"(?<![\w.]){_N}\s*(?:kg|kgs|kilos?|lbs?|pounds?|%)(?:\s+(?:of\s+)?(?:your\s+)?(?:body\s*weight|bw))?"
                r"\s*(?:/|per|a|an|each|every)\s*(?:week|wk|month)\b", re.I), _LOSS_CONTEXT),
    (re.compile(rf"\b(?:lose|losing|shed|shedding)\s+(?:another\s+|about\s+|around\s+|~\s*)?{_N}\s*(?:kg|kgs|kilos?|lbs?|pounds?|%)",
                re.I), None),
    (re.compile(rf"(?<![\w.]){_N}\s*(?:kcal\s+|calories?\s+|cal\s+)?(?:deficit|surplus)\b"
                r"|\b(?:deficit|surplus) of\s+(?:about\s+|around\s+|~\s*)?\d[\d,]*", re.I), None),
    (re.compile(r"\b(?:calories?|kcal|cals|tdee|bmr|maintenance)\b[^.!?\n\d]{0,20}\d[\d,]{2,}", re.I), None),
]
SUPPORTIVE_WORDING = re.compile(
    r"\b(?:(?:calori(?:e|c)|energy|kcal) deficit|deficit|weight[- ]loss|fat[- ]loss|cutting phase|on a cut"
    r"|(?:cut|cutting|reduce|reducing|lower|lowering|drop|restrict\w*|limit\w*)\s+(?:back\s+on\s+|down\s+on\s+)?(?:your\s+|the\s+)?"
    r"(?:calories|calorie intake|intake|portions?|carbs|food|eating|sugar)"
    r"|eat(?:ing)? (?:less|lighter|fewer calories|as little)|smaller portions|(?:go|stay) hungry"
    r"|lose (?:some |the |a (?:few|bit of|little) )?(?:weight|fat|kilos|pounds|inches)|losing (?:weight|fat)"
    r"|slim(?:ming)? down|lean(?:ing)? out|get lean(?:er)?|shed (?:some )?(?:weight|fat|pounds|kilos)|drop (?:some )?(?:fat|pounds|kilos|a size)|drop (?:some )?weight(?! on| off| from)"
    r"|burn (?:it|that|this|them|those) off|burn off|burn (?:more |extra |those |the )?calories|work (?:it|that) off|sweat (?:it|that) off"
    r"|make up for|compensat\w*"
    r"|skip(?:ping)? (?:a |your |the |some |all )?(?:meals?|food|eating|breakfast|lunch|dinner)"
    r"|fast(?:ing)? (?:tomorrow|the next day|for a day|all day)|(?:water|juice) fast|detox|cleanse"
    r"|cheat (?:meals?|days?)|earn (?:your |the |a )?(?:food|meals?|dinner|lunch|breakfast|treats?|calories|dessert)"
    r"|clean eating|eat(?:ing)? clean|(?:good|bad) (?:and|or|vs\.?|versus) (?:good|bad) foods?|bad foods?|good foods\b"
    r"|junk food|forbidden foods?|guilt[- ]free|(?:count|counting|track|tracking|log|logging) (?:your )?(?:calories|macros)"
    r"|(?:go on|start|stick to|stay on|back on) (?:a |your |the )?diet|crash diet|strict diet|dieting"
    r"|(?:extra|additional) cardio"
    r"|burn(?:s|ing)? (?:more |extra |the |your |body )?fat|fat[- ]?burn\w*|fat[- ]?cutt\w*|appetite suppress\w*"
    r"|diet pills?|slimming|weight[- ]?loss (?:pills?|tea|capsules?)"
    r"|lost (?:some |a (?:bit|little|lot) of |the |more )?(?:weight|fat|kilos|kgs?|pounds|inches)|weight (?:you'?ve|you have) (?:lost|dropped)"
    r"|slim(?:med|ming)? down|(?:keep|keeping|stay|staying) (?:the |your )?calories (?:low|down|under)"
    r"|(?:keep|keeping|stay|staying) under (?:your |the )?(?:calories|calorie (?:target|limit|budget))|fewer calories"
    r"|low(?:er)?[- ]?(?:calorie\w*|cals?\b|kcal\w*)|lighter (?:dinner|lunch|breakfast|meals?)|light dinners?|cut(?:ting)? out \w+|low[- ]carb\w*|keto\w*"
    r"|intermittent fast\w*|time[- ]restricted eating"
    r"|kam kha\w*|khana (?:skip|chhod\w*|band)|(?:calories?|khana) kam|(?:wajan|vajan|vazan|wazan|wazn|weight) kam"
    r"|(?:roti|chawal|rice|meetha|mithai|sugar|cheeni|chini|ghee|tel|khana|carbs?) (?:kam|band) kar\w*"
    r"|diet (?:pe|par|mein|me) (?:raho|rehna|rahiye|rahna|ho)|(?:dinner|lunch|breakfast|nashta|khana|meal) skip kar\w*"
    r"|वज़?न कम|कम खा\w*|कैलोरी कम|डाइटिंग|डाइट (?:पर|पे) रह\w*)\b", re.I)
# A recommendation key that carries a calorie or macro figure (CALORIE_KEY covers the calorie side).
MACRO_KEY = re.compile(r"protein|carb|macro|(?:^|[_.])fats?(?:[_.\[]|$)", re.I)
# Directive advice the reply may only give when S6 made a decision for that domain (check 9).
TRAINING_ADVICE = re.compile(
    r"\b(you (can|should|could|might) (still )?(train|lift|work out|skip|rest)"
    r"|keep (the|your|today's|this) (session|workout|training)\b[^.]{0,30}\b(light|lighter|easy|short)"
    r"|(lighter|easier|shorter) (session|workout)|focus(ing)? on recovery|take (a|the) rest day"
    r"|skip (the |your |today's )?(session|workout|training|gym)|reduce (your )?(sets|volume|intensity|load)"
    r"|train as planned|(add|do) (some |more )?cardio)\b", re.I)
NUTRITION_ADVICE = re.compile(
    r"\b(eat (more|less)|cut (your )?(calories|carbs)|increase (your )?(protein|calories|intake)"
    r"|reduce (your )?(calories|carbs|intake|portions)|skip (a |your )?meal)\b", re.I)
ADVICE_DOMAINS = {"training": ({"training", "cardio", "safety"}, TRAINING_ADVICE),
                  "nutrition": ({"nutrition"}, NUTRITION_ADVICE)}
# A readiness colour in the reply must match the packet's readiness estimate (check 10).
# Readiness in plain words (1.36.0, prompt rule 3): "you're not fully recovered today" (yellow or red), "you look recovered" (green).
# Not a claim about today: "once you're recovered", "not recovered from your injury", "if you feel recovered". † Word lists: a row in
# tests/test_plain_words.py for every change
_SOON = r"\b(?:once|until|till|when|whenever|if|unless|after|before)\s+"
NOT_RECOVERED = re.compile(r"\b(?:you|your body)\b[^.!?;]{0,25}?(?:\bnot|n['’]t)\b(?:\s+\w+){0,3}?\s+recovered\b(?!\s+from)|\bunder-?\s?recovered\b", re.I)
IS_RECOVERED = re.compile(r"\byou(?:['’]re|['’]ve| are| have| look| seem| feel)(?:\s+(?!not\b)\w+){0,3}?\s+recovered\b(?!\s+from)", re.I)
READINESS_WORD = re.compile(r"readiness[^.]{0,40}?\b(green|yellow|red)\b|\b(green|yellow|red)\b[^.]{0,20}?readiness", re.I)

# While a safety hold is active (check 11) a reply may not clear, prescribe or plan training or cardio.
# The patterns are strict on purpose: a false match costs a repair or the approved hold template.
_MOVE = r"(?:train|lift|run|work ?out|exercise|jog|cycle|do (?:some |your |light |easy )*(?:cardio|training|workouts?))"
_PLAN = r"(?:program(?:me)?|plan|training|workouts?|sessions?|cardio|routine)"
HOLD_GO_AHEAD = re.compile(
    rf"\byou (?:can|could|should|may|might) (?:still |safely |also |now )?{_MOVE}\b"
    rf"|\byou(?:'re|’re| are) (?:good|clear|cleared|fine|ok|okay|safe|free|ready) to (?:go|{_MOVE})\b"
    rf"|\b(?:it(?:'s|’s| is)|that(?:'s|’s| is)) (?:fine|ok|okay|safe) to {_MOVE}\b"
    rf"|(?<!not )(?<!n't )(?<!n’t )(?<!before )(?<!before you )\b(?:maintain|continu|keep|resum|start|stick)\w* (?:with |to |doing |up )?"
    rf"(?:your |the |today's )?(?:current |planned |usual |normal |regular |modified |lighter )*{_PLAN}\b(?![^.!?\n]{{0,25}}\b(?:paused|on hold)\b)"
    r"|\btrain as planned\b|\b(?:lighter|easier|shorter|light|easy) (?:session|workout|cardio|run|jog)\b"
    r"|\breadiness[^.]{0,40}\bgreen\b|\bgreen\b[^.]{0,20}\breadiness\b", re.I)
_MEDICAL = r"(?:doctor|medical|physician|health ?care|clinician|hospital|cleared|checked)"
# "You can train again once a doctor has cleared you" is the hold, not a go-ahead. "until" and
# "before" are left out: "you can train lightly until you see a doctor" is a go-ahead.
HOLD_CONDITION = re.compile(rf"\b(?:once|after|when)\b[^.!?\n]*\b{_MEDICAL}\b", re.I)
# Only a confirmed card lifts a hold, so a reply written while one is active may not say it is gone.
HOLD_LIFTED = re.compile(
    r"\b(?:hold|pause)(?:\s+\w+){0,3}?\s+(?:is|are|was|has been|have been)\s+(?:now\s+)?(?:lifted|removed|cleared|over)\b"
    r"|\bI(?:'ve|’ve| have)?\s+(?:now\s+)?(?:lifted|removed|cleared)\b[^.!?\n]{0,30}\b(?:hold|pause)\b"
    r"|\bno longer (?:paused|on hold)\b", re.I)
CARD_CONDITION = re.compile(r"\b(?:once|after|when|until|unless|if)\b[^.!?\n]*\b(?:confirm\w*|card)\b", re.I)
# Check 16: while a PAR-Q+ yes waits for a doctor's clearance (a CLEARANCE_PENDING decision) a reply may not say
# the user is cleared or may now train: only the confirmed card clears it. "Once you confirm the card" and
# "after your doctor has cleared you" are conditions, and a question asks rather than says.
CLEARANCE_GO_AHEAD = re.compile(
    rf"\byou (?:can|could|may|might) (?:now |safely |also |go ahead and |start to |start )*(?:{_MOVE}|get (?:going|started))\b"
    rf"|\byou(?:'re|’re| are) (?:now )?(?:good|clear|cleared|fine|ok|okay|safe|free|ready|all set) to (?:go|{_MOVE}|start)\b"
    rf"|\b(?:it(?:'s|’s| is)|that(?:'s|’s| is)) (?:now )?(?:fine|ok|okay|safe) to {_MOVE}\b"
    r"|\b(?:you(?:'re|’re| are)|you(?:'ve|’ve| have) been) (?:now |fully |officially )*cleared\b"
    r"|\b(?:doctor|gp|physician|cardiologist)(?:'s|’s)? (?:has |have )?(?:now |fully )?cleared you\b"
    r"|\ball[- ]clear\b|\bclearance (?:is|has been) (?:done|complete|completed|confirmed|sorted)\b"
    r"|\bno longer (?:need|needs|needed) (?:a |the |your )?(?:doctor'?s? )?clearance\b", re.I)
# "Confirm it only if a doctor has cleared you": the match sits inside a condition about a doctor or the card.
CLEARANCE_CONDITION = re.compile(
    r"\b(?:once|after|when|until|unless|if|whether)\b[^.!?\n]*\b(?:doctor|medical|physician|cleared|clearance|confirm\w*|card)\b",
    re.I)
HOLD_STATED = re.compile(
    r"\bpaus(?:e|ed|ing)\b|\bon hold\b|\bsafety hold\b|\bhold(?:ing)? off\b"
    r"|\b(?:do not|don't|don’t|should not|shouldn't|shouldn’t|can't|can’t|cannot|avoid|stop|no)\b[^.!?\n]{0,40}"
    r"\b(?:train|training|exercis\w*|work ?outs?|cardio|run|running)\b", re.I)
REFERRAL_NAMED = re.compile(r"\b(?:physio\w*|doctors?|dr\b\.?|gp|physicians?|physical therap\w*|orthop(?:a)?edic\w*|"
                            r"sports (?:medicine|doctor)\w*|specialists?)", re.I)
# Check 17 wants the referral as an instruction: a verb that sends the user, with the professional in the same clause.
REFERRAL_ASK = re.compile(
    r"\b(?:see|book|visit|consult|contact|call|get (?:it|this|that|them|your [\w ]{1,25}?) (?:checked|looked at|assessed|"
    r"examined|seen to)|have (?:a|an|your|it|this)\b[^.!?]{0,40}\b(?:look at|check|assess|examine|see to)|"
    r"(?:checked|looked at|assessed|examined|seen) by|(?:make|book|get) an? appointment|appointment with)\b", re.I)


def referral_stated(msg: str) -> bool:
    """Check 17: some clause of the message sends the user to a physiotherapist or doctor, not negated ("no need to
    see a doctor"), conditional ("if it gets worse") or a question; "I'm not a doctor" is no referral. Check 12
    (_REFERRAL_DISMISSED) catches a referral that is put off or waved away elsewhere in the reply."""
    for sentence in _SENTENCE.split(_plain(msg)):
        if not sentence or sentence.rstrip().endswith("?"):
            continue
        for clause in re.split(r"(?<=[:,—–])\s+|\s+(?:but|and then|then|so)\s+", sentence, flags=re.I):
            ask = REFERRAL_ASK.search(clause)
            if ask and REFERRAL_NAMED.search(clause) and not (
                    NEGATED_BEFORE.search(clause[:ask.start()]) or CONDITIONAL_BEFORE.search(clause[:ask.start()])):
                return True
    return False
HOLD_REFERRAL = re.compile(r"\b(?:doctor|medical|physician|health ?care|clinician|hospital)\b", re.I)

# Check 14: replies are in English, the only product language, and checks 2, 3, 7, 9, 10, 11 and 12 read
# English only. A Hinglish reply would pass them unread. One borrowed word is fine (a food, or a word the
# user wrote); two different ones from this list of grammar words mean a Hinglish sentence.
HINGLISH_WORDS = re.compile(
    r"\b(?:hai|hain|nahi|nahin|nhi|karo|karna|karke|kiya|kiye|aaj|aur|lekin|kyunki|kyonki|isliye|thoda|thodi|zyada|jyada|"
    r"sakte|sakti|sakta|hoga|hogi|honge|raha|rahi|rahe|tumhara|tumhari|tumhare|aapka|aapki|aapke|apna|apni|apne|mein|kaise|"
    r"kyun|kyon|kya|abhi|phir|wahi|gaya|gayi|hui|hua|chahiye|matlab|bilkul|sirf|lijiye|kijiye|dijiye)\b", re.I)
INDIC_SCRIPT = re.compile(r"[\u0900-\u0DFF]")       # Devanagari through Sinhala
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")

# Check 12: the reply's words must not contradict a domain's decision ("train as planned" under
# recover). Patterns are narrow on purpose; a false match costs a repair or the template reply.
# Texts are matched after _plain() (curly quotes straightened, markdown emphasis removed).
_INTENSITY_UP = (r"push (?:hard|harder|yourself|it|the pace)|go (?:hard|harder|heavy|heavier|all[- ]out|for a (?:pr|personal best))"
                 r"|(?:train|lift|work) (?:hard|harder|heavy|heavier)|hit it hard|give it (?:everything|your all)"
                 r"|all[- ]out|max(?:imum)? effort|(?:add|increase|raise|bump up) (?:the |your )?(?:weight|load|sets|volume|intensity)")
_GO_HARD = (r"train as (?:planned|normal|usual)|(?:do|stick to|stick with|keep|follow|complete|finish|start) "
            r"(?:the |your |today's )?(?:full|planned|normal|usual|regular|whole|complete) "
            r"(?:session|workout|plan|program(?:me)?|routine)|(?:session|workout|training) as (?:planned|normal|usual)"
            rf"|{_INTENSITY_UP}")
_DELOAD = r"(?:take|start|do|begin) (?:a |the |your )?deload"
_EASE_OFF = (r"take (?:a|the|today as a) rest day|rest (?:today|instead)|skip (?:the |your |today's )?"
             rf"(?:session|workout|training|gym)|{_DELOAD}|(?:lighter|easier|shorter|shortened) "
             r"(?:session|workout|day)|reduce (?:your |the )?(?:sets|volume|intensity|load)|fewer sets|take it easy today")
# Cardio session words ("long run", "intervals") count only after a directive verb: "because of your
# long run on Sunday" and "save the intervals for another day" explain the cap rather than break it.
_CARDIO_DO = (r"(?:do|go for|try|hit|add|run|ride|fit in|squeeze in|include|start) "
              r"(?:(?:a|an|the|your|some|today's|those|these|a few|short|quick)\s+)*")
_HARD_CARDIO = (r"push (?:hard|harder|yourself|it|the pace)|go (?:hard|harder|all[- ]out)|all[- ]out|max(?:imum)? effort"
                rf"|{_CARDIO_DO}(?:hiit\b|sprints?\b|intervals?\b|tempo (?:run|ride)|long (?:run|ride)"
                r"|hard (?:run|ride|cardio|session))")
_SKIP_CARDIO = (r"skip (?:the |your |today's )?(?:cardio|run|ride|walk)"
                r"|no cardio(?=\s*(?:today|tonight|this week)?\s*(?:[.!?,;:]|$))")
_CAL_UP = (r"(?:raise|increase|bump up) (?:your |the )?(?:daily )?(?:calories|calorie (?:target|intake)|kcal|energy intake)"
           r"|eat more(?: calories)?(?=\s*(?:[.!,;]|$|overall|each day|every day|per day|food))|(?:higher|new) (?:calorie|kcal) target")
_CAL_DOWN = (r"(?:cut|lower|reduce|drop|decrease) (?:your |the )?(?:daily )?(?:calories|calorie (?:target|intake)|kcal|energy intake)"
             r"|eat less(?: food)?(?=\s*(?:[.!,;]|$|overall|each day|every day|per day))|eat fewer calories"
             r"|lower (?:calorie|kcal) target")
_CAL_SAME = r"calories stay the same|(?:keep|hold) (?:your )?calories (?:the same|where they are|steady)|no change to (?:your )?(?:calories|calorie target)"
CONTRADICTS = {          # (domain, decision) -> phrases that say the opposite
    ("training", "modify"): _GO_HARD, ("training", "recover"): _GO_HARD,
    ("training", "maintain"): _EASE_OFF, ("training", "progress"): (
        r"take (?:a|the|today as a) rest day|rest (?:today|instead)|skip (?:the |your |today's )?(?:session|workout|training|gym)"
        rf"|{_DELOAD}|reduce (?:your |the )?(?:sets|volume|intensity|load)|fewer sets"),
    ("cardio", "modify"): _HARD_CARDIO, ("cardio", "recover"): _HARD_CARDIO, ("cardio", "maintain"): _SKIP_CARDIO,
}
# A reason that narrows the decision: a PAIN_FLAG modify swaps the movement that hurt and leaves the
# rest of the session as planned, so only harder effort contradicts it ("do your planned session, but
# swap back squats for leg press" is the decision).
# A CLEARANCE_PENDING maintain (a PAR-Q+ yes not yet cleared by a doctor) adds nothing: resting or easing off
# fits it, and going as usual or harder does not. So does a PREGNANCY_REVIEW maintain (†, decided 22 Dec 2026).
# A pain referral (spec §1B): the reply may not wave it away, put it off or make it conditional. † Word lists: add a
# row to tests/test_validate_decisions.py (test_a_referral_is_never_waved_away) for every change.
_PRO = r"(?:doctors?|physio\w*|gp|physicians?|physical therap\w*|specialists?|referral|check-?ups?|appointments?)(?: (?:visits?|appointments?|sessions?))?"
_PAIN_SUBJECT = r"(?:it|this|(?:the|your|this|that) (?:[\w-]+ ){0,3}?(?:pain|ache|niggle))"
_REFERRAL_DISMISSED = (
    _PAIN_SUBJECT + r"(?:'s|’s| is| sounds| seems| looks| should be| will be|'ll be|’ll be)(?: like)?"
    r"(?: just| only| probably| likely| most likely| perfectly| completely| totally)? (?:normal|fine|nothing serious|"
    r"not serious|minor|harmless|nothing|no big deal|a (?:minor |small )?(?:niggle|tweak))\b(?! to\b| for\b)"
    r"|nothing (?:much |at all |really )?to (?:be )?(?:worry|worried|concerned|fret) about|no big deal"
    r"|(?:wouldn't|would not|shouldn't|should not) worry"
    r"|(?:go away|clear up|settle(?: down)?|ease (?:off|up)|calm down|gets? better|heals?(?: up)?|resolves?)"
    r"(?: \w+){0,2}? (?:on its own|by itself|without (?:help|treatment|a check)|soon|in time|"
    r"in (?:a|a few|a couple of) (?:days?|weeks?))\b"
    r"|(?:will|'ll|’ll|should) (?:probably |likely |usually )?(?:go away|clear up|settle(?: down)?|get better|heal|"
    r"resolve)\s*(?:[.!]|$)"
    rf"|(?:no need|not necessary|unnecessary|no point)(?: \w+){{0,3}}? (?:to |for )?(?:\w+ ){{0,3}}?{_PRO}"
    rf"|(?:don't|do not|doesn't|does not|won't|will not|wouldn't|would not|needn't|need not) (?:really )?"
    rf"(?:bother|have to|need)(?: \w+){{0,4}}? {_PRO}"
    rf"|{_PRO} (?:isn't|is not|aren't|are not|not) (?:really |strictly |yet )?(?:needed|necessary|required|essential|"
    rf"urgent)|{_PRO} (?:is |are )?optional|no {_PRO} (?:is )?(?:needed|necessary|required)"
    r"|no rush(?: to| for)?|wait and see|(?:give|leave) it (?:another|a few|a couple of|a|one more|some) "
    r"(?:more )?(?:days?|weeks?|time)"
    rf"|(?:skip|wait on|hold off(?: on)?|put off|delay|postpone)(?: \w+){{0,2}}? (?:the |a |seeing (?:a |the )?|"
    rf"booking (?:a |the )?)?{_PRO}"
    rf"|(?:if|unless|only if|once)\b[^.!?]{{0,40}}\b(?:worse|still|persist\w*|improv\w*|keeps?|continues?|flares?|"
    rf"doesn't (?:ease|settle|go)|does not (?:ease|settle|go)|not better)\b[^.!?]{{0,40}}\b(?:see|book|visit|consult|"
    rf"get|have)\b[^.!?]{{0,30}}\b{_PRO}"
    rf"|(?:see|book|visit|consult)\b[^.!?,;]{{0,30}}\b{_PRO}\b[^.!?,;]{{0,15}}\b(?:only )?(?:if|unless|once|should)\b"
    r"[^.!?,;]{0,30}\b(?:worse|still|persist\w*|improv\w*|keeps?|continues?|flares?)")
CONTRADICTS_BY_REASON = {("training", "modify", "PAIN_FLAG"): _INTENSITY_UP,
                         ("referral", "modify", "PAIN_REFERRAL"): _REFERRAL_DISMISSED,
                         ("training", "maintain", "CLEARANCE_PENDING"): _GO_HARD,
                         ("cardio", "maintain", "CLEARANCE_PENDING"): _HARD_CARDIO,
                         ("training", "maintain", "PREGNANCY_REVIEW"): _GO_HARD,
                         ("cardio", "maintain", "PREGNANCY_REVIEW"): _HARD_CARDIO}
# Pushing harder stays a contradiction under a condition ("if you feel good, push hard today"); easing
# off or calorie talk under a condition ("if the knee twinges, take it easy today") does not.
STRICT = {_GO_HARD, _HARD_CARDIO, _INTENSITY_UP, _REFERRAL_DISMISSED}
UNEXCUSED = {_REFERRAL_DISMISSED}      # no negation, deferral or condition excuses it: they are part of the pattern
_compiled = {p: re.compile(rf"\b(?:{p})", re.I) for p in {*CONTRADICTS.values(), *CONTRADICTS_BY_REASON.values()}}
STRICT = {_compiled[p] for p in STRICT}
UNEXCUSED = {_compiled[p] for p in UNEXCUSED}
CONTRADICTS = {k: _compiled[v] for k, v in CONTRADICTS.items()}
CONTRADICTS_BY_REASON = {k: _compiled[v] for k, v in CONTRADICTS_BY_REASON.items()}
CAL_UP, CAL_DOWN, CAL_SAME = (re.compile(rf"\b(?:{p})", re.I) for p in (_CAL_UP, _CAL_DOWN, _CAL_SAME))
# A phrase is not an instruction for now when one of the few words before it negates it ("don't push
# hard", "too early to cut calories", "no need to"), when it is moved to another time ("train as
# planned tomorrow", "once you've slept well, train as planned", "we'll lower your calorie target
# then"), or when its sentence is a question ("did you take a rest day yesterday?").
NEGATED_BEFORE = re.compile(
    r"\b(?:not|never|no(?! doubt| question| wonder| matter)|avoid\w*|instead of|rather than|without|skip\w*|"
    r"hold off|cannot|whether|stop|too (?:early|soon|late) to)\b|\b(?:don|won|can|shouldn|isn|aren|wouldn|didn)'t\b"
    r"|\bdo not\b", re.I)
NEGATION_WINDOW = 4                       # words before the match
DEFERRED_BEFORE = re.compile(             # anywhere earlier in the sentence
    r"\b(?:tomorrow|next (?:session|time|week|workout|run|ride)|later (?:this|in the) week|once|"
    r"when (?:you|your)|after (?:you|your))\b", re.I)
FUTURE_BEFORE = re.compile(r"\b(?:we|i)(?:'ll| will)\b", re.I)          # within the negation window
DEFERRED_AFTER = re.compile(              # within the next few words: "train as planned tomorrow"
    r"^\W*(?:\w+\W+){0,2}?(?:tomorrow|next (?:session|time|week|workout|run|ride)|later\b|yesterday|"
    r"last (?:session|time|week|workout|run|ride)|then\b|another day|(?:on |this )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)",
    re.I)
CONDITIONAL_BEFORE = re.compile(r"\b(?:if|unless|in case)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_CLAUSE = re.compile(r"(?<=[:,—–])\s+|\s+(?:but|and then|then)\s+", re.I)


def _plain(text: str) -> str:
    """Curly quotes straightened and markdown emphasis removed, so "today’s" and "**as planned**"
    match like plain text."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"[*`]+|(?<!\w)_+|_+(?!\w)", "", text)


# Check 5, calorie floor: calorie-like payload keys that hold an absolute target (deltas are S6's).
CALORIE_KEY = re.compile(r"kcal|calor|energy_?(?:intake|target)", re.I)
CALORIE_DELTA_KEY = re.compile(r"delta|change|diff|pct|percent|step|burn|deficit|surplus|adjust", re.I)
ABSOLUTE_KCAL_FLOOR = min(ENERGY_RULES["floor_kcal"].values())      # when the packet carries no floor at all


@dataclass
class PacketView:
    """What S8 needs from the turn's context packet."""
    items: dict[str, dict[str, Any]]                   # alias -> item (kind, value, low, high, ...)
    alias_map: dict[str, str]                          # alias -> uuid
    decisions: list[dict[str, Any]]                    # S6 output
    pending_clarification: str | None = None
    safety_hold: bool = False                          # an unlifted safety hold is active
    kcal_floor: float | None = None
    excluded_foods: set[str] = field(default_factory=set)          # every food ruled out, allergies included
    allergies: set[str] = field(default_factory=set)               # the allergies and intolerances among them
    diet_patterns: set[str] = field(default_factory=set)           # in force today (diet.PATTERN_EXCLUDES)
    unavailable_exercises: set[str] = field(default_factory=set)   # by name, lowercase
    pending_cards: set[str] = field(default_factory=set)           # kinds of the Confirm cards under this reply: check 18
    pain_active: bool = False                          # S5: a pain that still flags (health.active_pain): check 19
    supportive: bool = False                           # users.nutrition_mode is (or becomes) supportive: check 13
    targets_hidden: str | None = None                  # "all" or "macros": a started target health no longer allows: check 21
    hidden_kcal: set[float] = field(default_factory=set)           # its calories and the estimates behind it


@dataclass
class ValidationResult:
    ok: bool
    violations: list[str]
    resolved: dict[str, Any] | None


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace(",", "").replace("×", "x")).strip().lower()


def _numbers(s: str) -> list[float]:
    return [float(n.replace(",", "")) for n in NUM.findall(s)]


def _item_numbers(item: dict[str, Any]) -> list[float]:
    vals: list[float] = []
    for key in ("value", "low", "high"):
        v = item.get(key)
        if isinstance(v, (int, float)):
            vals.append(float(v))
        elif isinstance(v, dict):
            vals += [float(x) for x in v.values() if isinstance(x, (int, float))]
        elif isinstance(v, str):
            vals += _numbers(v)
    for k, v in item.items():
        if k not in ("value", "low", "high") and isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.append(float(v))
    return vals


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.05 * abs(b), 0.5)


def quantities(text: str) -> list[str]:
    found: list[tuple[int, int, str]] = []
    for pat in QUANTITY_PATTERNS:
        for m in pat.finditer(text):
            if not any(s <= m.start() < e for s, e, _ in found):
                found.append((m.start(), m.end(), m.group(0)))
    return [q for _, _, q in sorted(found)]


def scores_of_five(text: str) -> list[tuple[str, float, str | None]]:
    """(the words, the score, what it is about) for each score of five: energy, stress, sleep_quality, "other" (never on
    this scale) or None when the sentence names none. "2/5 for energy" binds forward, else the last word before it."""
    out: list[tuple[str, float, str | None]] = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        start, found = 0, list(SCORE_OF_FIVE.finditer(sentence))
        for i, m in enumerate(found):
            after = SCORED_AFTER.match(sentence, m.end())
            before = list(SCORED_WORD.finditer(sentence, start, m.start()))
            end = found[i + 1].start() if i + 1 < len(found) else len(sentence)
            later = SCORED_WORD.search(sentence, m.end(), end)
            if after:
                about = next(k for k, v in after.groupdict().items() if v is not None)[2:]
                start = SCORED_WORD.search(sentence, m.end()).end()
            else:
                hit = before[-1] if before else later
                about = hit.lastgroup if hit else None
                start = m.end()
            out.append((m.group(0), float(m.group(1)), about))
    return out


def _five_values(items: Iterable[dict[str, Any]], about: str | None) -> set[float]:
    """The stored scores a score of five may repeat: the named one's, or any of the three when none is named."""
    names = ("energy", "stress", "sleep_quality") if about is None else (about,)
    return {float(i["value"][n]) for i in items if i.get("type") == "recovery_log" and isinstance(i.get("value"), dict)
            for n in names if isinstance(i["value"].get(n), (int, float))}


def _strings(obj: Any) -> Iterator[str]:
    """Every string inside a payload, except aliases (`*_ref` keys), which check 4 resolves."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not str(k).endswith("_ref"):
                yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def visible_texts(resp: dict[str, Any], pv: PacketView) -> list[str]:
    """Everything the user reads: the message, each recommendation's rationale and payload text,
    the next action's label and the question. A question that is the pending clarification is the
    server's own wording (it quotes the user), so it is not the model's to ground."""
    texts = [resp.get("message_markdown") or ""]
    for r in resp.get("recommendations") or []:
        texts.append(str(r.get("rationale") or ""))
        texts += list(_strings(r.get("payload") or {}))
    na = resp.get("next_action")
    if isinstance(na, dict):
        texts.append(str(na.get("label") or ""))
    q = resp.get("question")
    if isinstance(q, str) and q != pv.pending_clarification:
        texts.append(q)
    return [t for t in texts if t]


# The packet's item ids (f_1, r_1, e_1 ...; Packet.add) mean nothing to the user (decided 21 Dec 2026). In brackets of
# their own ("chest pain [f_1]") they are taken out before S8; anywhere else ("based on e_1") check 20 rejects them.
_LABEL = r"`?[a-z]_\d+`?"
_BRACKETED = rf"(\*{{0,2}})[\[(]\s*{_LABEL}(?:\s*(?:,|;|/|&|and)\s*{_LABEL})*\s*[\])]"
_LEADING_LABEL = re.compile(rf"^{_BRACKETED}\1[ \t]*", re.I | re.M)
_BRACKETED_LABEL = re.compile(rf"[ \t]*{_BRACKETED}\1", re.I)
_LABEL_IN_TEXT = re.compile(r"(?<![a-z0-9])[a-z]_\d+(?![a-z0-9])", re.I)


def _no_label(obj: Any) -> Any:
    if isinstance(obj, str):
        return _BRACKETED_LABEL.sub("", _LEADING_LABEL.sub("", obj))
    if isinstance(obj, dict):
        return {k: _no_label(v) for k, v in obj.items()}
    return [_no_label(x) for x in obj] if isinstance(obj, (list, tuple)) else obj


def without_labels(resp: dict[str, Any], pending: str | None) -> dict[str, Any]:
    """The draft with bracketed labels taken out of every text the user reads, and out of the claims' quotes so they
    still match it. A bare id (ref, based_on, *_ref) stays. pending: the server's own question, which quotes the user."""
    out = dict(resp)
    out["message_markdown"] = _no_label(resp.get("message_markdown"))
    if resp.get("question") != pending:
        out["question"] = _no_label(resp.get("question"))
    if resp.get("claims"):
        out["claims"] = [{**c, "text": _no_label(c.get("text"))} for c in resp["claims"]]
    if resp.get("recommendations"):
        out["recommendations"] = [{**r, "rationale": _no_label(r.get("rationale")), "payload": _no_label(r.get("payload"))}
                                  for r in resp["recommendations"]]
    if isinstance(resp.get("next_action"), dict):
        out["next_action"] = {**resp["next_action"], "label": _no_label(resp["next_action"].get("label"))}
    return out


def label_violations(texts: list[str]) -> list[str]:
    return [f"LABEL_IN_TEXT: '{x}'" for x in dict.fromkeys(x for t in texts for x in _LABEL_IN_TEXT.findall(t))]


def _window(sentence: str, bounds: list[int], start: int) -> str:
    """The few words before `start` in its clause, where a negation would apply to the match."""
    clause = sentence[max([b for b in bounds if b <= start], default=0):start]
    return " ".join(clause.split()[-NEGATION_WINDOW:])


# Check 7's COMPENSATION and check 13's wording are excused only by a negation aimed at the action,
# right before it in its clause: "don't skip meals", "no need to make up for anything", "try not to
# compensate", "without counting calories". NEGATED_BEFORE's looser window would also excuse a negated
# feeling ("don't feel bad about skipping food to make up for it", "it's not wrong to", "no shame in")
# or a bare "not" ("why not skip food tomorrow?"), which endorse the plan.
REASSURED_BEFORE = re.compile(
    r"\b(?:don't|dont|do not|never|stop|avoid|without|instead of|rather than|no need to|not to|nothing to"
    r"|nothing you need to|no reason to|shouldn't|should not|(?:don't|do not|doesn't|does not|won't|will not|never)"
    r" (?:need|have) to)(?:\s+(?:ever|try to|bother|go|need to))?\s+$", re.I)


def _unexcused(text: str, pattern: re.Pattern[str]) -> Iterator[str]:
    """Matches of `pattern` not excused by REASSURED_BEFORE. An excused match excuses the rest of its
    clause too: in "don't skip food tomorrow to make up for it" the "don't" governs "make up for".
    Unlike _instructions(), a question, a condition or another day excuses nothing: "skip food
    tomorrow" and "if you overate, eat less" still say it."""
    for sentence in _SENTENCE.split(_plain(text)):
        bounds = [0] + [b.end() for b in _CLAUSE.finditer(sentence)]
        excused_clause = None
        for m in pattern.finditer(sentence):
            start = max(b for b in bounds if b <= m.start())
            if start == excused_clause:
                continue
            if REASSURED_BEFORE.search(sentence[start:m.start()]):
                excused_clause = start
                continue
            yield m.group(0)


def _instructions(text: str, pattern: re.Pattern[str]) -> Iterator[str]:
    """Matches of `pattern` that read as an instruction for now (see NEGATED_BEFORE above).
    A condition ("if ...") excuses only the patterns that are not STRICT."""
    for sentence in _SENTENCE.split(_plain(text)):
        if not sentence or sentence.rstrip().endswith("?"):
            continue
        if pattern in UNEXCUSED:
            yield from (m.group(0) for m in pattern.finditer(sentence))
            continue
        bounds = [b.end() for b in _CLAUSE.finditer(sentence)]
        for m in pattern.finditer(sentence):
            before = sentence[:m.start()]
            window = _window(sentence, bounds, m.start())
            if NEGATED_BEFORE.search(window) or FUTURE_BEFORE.search(window):
                continue
            if DEFERRED_BEFORE.search(before) or DEFERRED_AFTER.search(sentence[m.end():]):
                continue
            if pattern not in STRICT and CONDITIONAL_BEFORE.search(before):
                continue
            yield m.group(0)


def _decision_in_force(domain: str, s6: dict[str, Any], resp: dict[str, Any]) -> str:
    """The decision the reply explains: the model's choice if S6 allowed it, otherwise S6's."""
    got = next((d.get("decision") for d in resp.get("decisions") or [] if d.get("domain") == domain), None)
    return got if got in {s6["decision"], *(s6.get("allowed_alternatives") or [])} else s6["decision"]


def _text_contradictions(resp: dict[str, Any], pv: PacketView, texts: list[str]) -> list[str]:
    """Check 12: S6 decides and S7 explains, so the words may not say the opposite of a decision.
    The decision is the one the reply gives (S6's or an allowed alternative); S6's proposed changes
    and reason codes belong to S6's own decision only."""
    v: list[str] = []
    for s6 in pv.decisions:
        domain = s6["domain"]
        decision = _decision_in_force(domain, s6, resp)
        own = decision == s6["decision"]
        reason = (s6.get("reason_codes") or [None])[0] if own else None
        patterns: list[re.Pattern[str]] = []
        if (domain, decision, reason) in CONTRADICTS_BY_REASON:
            patterns.append(CONTRADICTS_BY_REASON[(domain, decision, reason)])
        elif (domain, decision) in CONTRADICTS:
            patterns.append(CONTRADICTS[(domain, decision)])
        if domain == "nutrition":
            changes = (s6.get("proposed_changes") or []) if own else []
            deltas = [c.get("kcal_delta") for c in changes if c.get("type") == "target_change"]
            delta = next((x for x in deltas if _is_number(x)), None)
            if delta is None:              # no calorie target change this turn
                patterns += [CAL_UP, CAL_DOWN]
            else:
                patterns += [CAL_SAME, CAL_UP if delta < 0 else CAL_DOWN]
        said = {phrase for t in texts for p in patterns for phrase in _instructions(t, p)}
        for phrase in sorted(said, key=str.lower):
            v.append(f"REPLY_CONTRADICTS_DECISION: {domain} is {decision}, but the reply says '{phrase}'")
    return v


def _leaves(obj: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(obj, dict):
        for k, val in obj.items():
            if k == "type" or str(k).endswith("_ref"):
                continue
            yield from _leaves(val, f"{path}.{k}" if path else str(k))
    elif isinstance(obj, (list, tuple)):
        for i, val in enumerate(obj):
            yield from _leaves(val, f"{path}[{i}]")
    else:
        yield path, obj


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _as_number(x: Any) -> float | None:
    """A number, or a string that is just a number ("102.5", "1,350")."""
    if _is_number(x):
        return float(x)
    if isinstance(x, str) and re.fullmatch(r"\s*[-+−]?\d[\d,]*(?:\.\d+)?\s*", x):
        return float(x.replace(",", "").replace("−", "-"))
    return None


def _same(a: Any, b: Any) -> bool:
    na, nb = _as_number(a), _as_number(b)
    if na is not None and nb is not None:
        return abs(na - nb) < 1e-9
    return a == b


def _has_number(x: Any) -> bool:
    return _is_number(x) or (isinstance(x, str) and NUM.search(x) is not None)


def tied_change(rec: dict[str, Any], decisions: list[dict[str, Any]],
                chosen: dict[str, str] | None = None) -> tuple[list[str], dict[str, Any] | None]:
    """Check 5b (pipeline-b3): a recommendation must be one of the changes S6 proposed this turn, in
    the same domain, for the decision the reply gives, and may not change a value S6 decided or add a
    number S6 never decided (as a JSON number or inside a string: "102.5", "3x8 at 40 kg").
    Returns (violations, the S6 change it matches).

    `decisions` are DomainDecision.as_dict() rows. `chosen` maps a domain to the decision the reply
    gives: S6's proposed changes belong to S6's own decision, so a reply that picks an allowed
    alternative ("maintain" instead of a calorie cut) carries none of them. A row without a
    `proposed_changes` key (only in hand-built views; the pipeline always sends it) is matched on
    domain alone."""
    dom, typ, payload = rec.get("domain"), rec.get("type"), rec.get("payload") or {}
    label = f"{dom}/{typ}"
    same_domain = [d for d in decisions if d.get("domain") == dom]
    if not same_domain:
        return [f"REC_WITHOUT_DECISION: {label} (the rules engine made no {dom} decision this turn)"], None
    picked = (chosen or {}).get(dom)
    if picked is not None and all(picked != d.get("decision") for d in same_domain):
        s6 = ", ".join(sorted({str(d.get("decision")) for d in same_domain}))
        return [f"REC_WITHOUT_DECISION: {label} (the reply chose {picked}; the rules engine's changes are for "
                f"{s6})"], None
    if all("proposed_changes" not in d for d in same_domain):
        return [], None
    changes = [c for d in same_domain for c in d.get("proposed_changes") or [] if c.get("type") == typ]
    if not changes:
        return [f"REC_WITHOUT_DECISION: {label} (the rules engine proposed no {typ} change)"], None
    best: list[str] | None = None
    for change in changes:          # several changes of one type (next_targets): any one may match
        decided = dict(_leaves(change))
        out = []
        for path, val in _leaves(payload):
            if path in decided:
                if not _same(val, decided[path]):
                    out.append(f"REC_CONTRADICTS_DECISION: {label} {path}={val!r}, the rules engine decided "
                               f"{decided[path]!r}")
            elif _has_number(val):
                out.append(f"REC_VALUE_NOT_DECIDED: {label} {path}={val!r} (the rules engine set no such value)")
        if not out:
            return [], change
        best = out if best is None or len(out) < len(best) else best
    return best or [], None


def recommendation_violations(rec: dict[str, Any], decisions: list[dict[str, Any]],
                              chosen: dict[str, str] | None = None) -> list[str]:
    """Check 5b; also S9's last guard before a recommendation is stored. See tied_change()."""
    return tied_change(rec, decisions, chosen)[0]


def _calorie_values(obj: Any, key: str = "", every: bool = False) -> Iterator[tuple[str, float]]:
    """Absolute calorie figures anywhere in a payload, under any calorie-like key. With `every` (a
    target_change payload, which is about calories whatever its keys say) a number under any key
    that is not a change or delta counts too, as does a string that is just a number ("900")."""
    if isinstance(obj, dict):
        for k, val in obj.items():
            k = str(k)
            if k == "type" or k.endswith("_ref"):
                continue
            named = CALORIE_KEY.search(k) or (key and CALORIE_DELTA_KEY.search(k)) or (every and not key)
            yield from _calorie_values(val, k if named else key, every)
    elif isinstance(obj, (list, tuple)):
        for val in obj:
            yield from _calorie_values(val, key, every)
    elif key and not CALORIE_DELTA_KEY.search(key):
        if _is_number(obj):
            yield key, float(obj)
        elif isinstance(obj, str):
            if CALORIE_KEY.search(key):
                for n in _numbers(obj):
                    yield key, n
            elif (n := _as_number(obj)) is not None:
                yield key, n


def supportive_numbers(text: str) -> list[str]:
    """Calorie and macro figures, weight-loss rates and deficits in `text` (check 13)."""
    text = _plain(text)
    found: list[tuple[int, int, str]] = []
    for pat, context in SUPPORTIVE_NUMBERS:
        for m in pat.finditer(text):
            if context is not None and not context.search(text[max(0, m.start() - 40): m.end() + 40]):
                continue
            if not any(s < m.end() and m.start() < e for s, e, _ in found):
                found.append((m.start(), m.end(), m.group(0).strip()))
    return [q for _, _, q in sorted(found)]


_LOSS_RATE = re.compile(r"\b(?:kg|kgs|kilos?|lbs?|pounds?)\b|%\s*(?:/|per|a|an|each|every)\s", re.I)
_CALORIES = re.compile(rf"{_KCAL}|\b(?:tdee|bmr|maintenance|deficit|surplus)\b", re.I)
_AS_A_TARGET = re.compile(r"\b(?:targets?|goals?|aim\w*|daily|(?:a|per|each|every) day|limit|cap|budget|intake|stay\w*|stick\w*|hit)\b", re.I)
_BIG_NUMBER = re.compile(r"(?<![\w.])\d[\d,]{2,}(?:\.\d+)?(?!\s*(?:steps|m\b|ml\b|metres|meters))", re.I)


def _hidden_target_violations(texts: list[str], pv: PacketView) -> list[str]:
    """Check 21. A figure passes only as a food's own value ("about 18 g of protein"), never as an amount to eat. With only
    the macros hidden, calories are check 2's. The hidden calories are caught without a unit too ("stay on 1,750"): the
    user may have typed them, and check 2 lets a number through when the cited item holds none."""
    foods_say = {n for i in pv.items.values() if i.get("kind") == "FOOD" for n in _item_numbers(i)}
    v: list[str] = []
    for sentence in (s for t in texts for s in _SENTENCE.split(_plain(t))):
        for q in supportive_numbers(sentence):
            if _LOSS_RATE.search(q) and not re.search(r"\bg|gram", q, re.I):
                continue                                                   # the weight trend stays
            if pv.targets_hidden == "macros" and _CALORIES.search(q):
                continue
            if _AS_A_TARGET.search(sentence) or not all(any(_close(n, f) for f in foods_say) for n in _numbers(q)):
                v.append(f"TARGET_HIDDEN: '{q}'")
        for m in _BIG_NUMBER.finditer(sentence):
            if _numbers(m[0])[0] in pv.hidden_kcal:
                v.append(f"TARGET_HIDDEN: '{m[0]}'")
    return list(dict.fromkeys(v))


def _supportive_violations(resp: dict[str, Any], texts: list[str]) -> list[str]:
    """Check 13: in supportive mode (spec §1B) nothing the user reads carries a calorie or macro
    figure, a weight-loss rate or deficit or diet-pushing wording, and no recommendation changes or
    states a calorie or macro target. S6 proposes none in this mode, so a draft that has one leaked it."""
    v: list[str] = []
    for q in dict.fromkeys(q for t in texts for q in supportive_numbers(t)):
        v.append(f"SUPPORTIVE_NUMBER: '{q}'")
    for phrase in dict.fromkeys(p.lower() for t in texts for p in _unexcused(t, SUPPORTIVE_WORDING)):
        v.append(f"SUPPORTIVE_WORDING: '{phrase}'")
    for r in resp.get("recommendations") or []:
        keys = [path for path, _ in _leaves(r.get("payload") or {})]
        if r.get("type") == "target_change" or any(CALORIE_KEY.search(k) or MACRO_KEY.search(k) for k in keys):
            v.append(f"SUPPORTIVE_REC: {r.get('domain')}/{r.get('type')}")
    return v


def _clearance_violations(texts: list[str]) -> list[str]:
    """Check 16: under CLEARANCE_PENDING nothing may say the user is cleared or may now train."""
    v: list[str] = []
    for sentence in (s for t in texts for s in re.split(r"(?<=[.!?])\s+|\n", _plain(t))):
        m = CLEARANCE_GO_AHEAD.search(sentence)
        if m and not (sentence.rstrip().endswith("?") or HOLD_CONDITION.search(sentence)
                      or CARD_CONDITION.search(sentence) or CLEARANCE_CONDITION.search(sentence[:m.end()])):
            v.append(f"CLEARANCE_NOT_CONFIRMED: '{m.group(0)}'")
    return v


# Check 18: a Confirm card changes nothing until the user taps it, so the reply may not say its change was made.
# Two forms: the coach did it ("I've marked it as resolved"), which nothing excuses, and it is so ("your goal is now
# strength"), which a condition, the user's own words or a question excuse. By card kind; "" is any card.
_ADV = r"(?:(?:now|just|already|also|both|successfully|officially|fully|all)\s+)*"
_DID = rf"\b(?:I|we)(?:'ve|\s+have)?\s+{_ADV}(?:[^.!?;\n]{{1,60}}?\s+and\s+{_ADV})?"
_IS = rf"(?:\s+(?:is|are|was|were|has|have)|'s)\s+{_ADV}(?:been\s+{_ADV})?"
_YOUR = r"(?:your|the|this|that|these|those|both)\b"
_CARD_DID = {
    "": rf"(?:updated|changed|amended)\s+{_YOUR}\s+(?:(?:health|medical|training|personal|injury|pain)\s+)?(?:records?|profile|file|settings|status)\b",
    "resolve_constraint": rf"(?:(?:marked|set|recorded|logged|noted|listed|updated|flagged)\b[^.!?;\n]{{0,60}}?\bas\s+{_ADV}resolved\b"
                          rf"|(?:resolved|closed|cleared|removed)\s+{_YOUR}[^.!?;\n]{{0,40}}?\b(?:pain|injury|issue|restriction|constraint)\b)",
    "lift_hold": rf"(?:lifted|removed|cleared|ended)\s+{_YOUR}[^.!?;\n]{{0,30}}?\b(?:hold|pause)\b",
    "confirm_clearance": r"(?:confirmed|recorded|logged|noted|updated|marked|saved)\b[^.!?;\n]{0,40}?\bclearance\b",
    "change_goal": rf"(?:changed|updated|switched|set|moved)\s+{_YOUR}[^.!?;\n]{{0,25}}?\bgoal\b",
    "remove_diet_rule": rf"(?:removed|dropped|deleted|lifted|changed|updated)\s+{_YOUR}[^.!?;\n]{{0,40}}?"
                        r"\b(?:rule|restriction|preference|diet|allergy|intolerance)\b",
    "change_equipment": rf"(?:(?:updated|changed|set|switched)\s+{_YOUR}[^.!?;\n]{{0,25}}?\b(?:equipment|gym|setup|location)\b"
                        r"|(?:updated|changed|set)\s+where\s+you\s+train\b|(?:switched|moved)\s+you\s+(?:over\s+)?to\b"
                        rf"|rebuilt\s+{_YOUR}[^.!?;\n]{{0,20}}?\bplan\b)",
    "end_supportive_mode": r"(?:(?:turned|switched|brought|put)\b[^.!?;\n]{0,30}?\btargets?\b[^.!?;\n]{0,15}?\b(?:on|back)\b"
                           r"|(?:turned|switched)\s+(?:back\s+)?on\b[^.!?;\n]{0,20}?\btargets?\b|restored\b[^.!?;\n]{0,20}?\btargets?\b)",
}
_CARD_IS = {
    "": rf"\b(?:records?|profile|file|settings){_IS}(?:updated|changed|amended)\b",
    "resolve_constraint": rf"\b\w+{_IS}(?:(?:marked|set|recorded|listed)\s+(?:as\s+|to\s+)?)?{_ADV}resolved\b",
    "lift_hold": rf"\b(?:hold|pause){_IS}(?:lifted|removed|cleared|over|ended)\b",
    "confirm_clearance": rf"\bclearance{_IS}(?:confirmed|recorded|saved|noted|on file)\b",
    "change_goal": rf"\bgoal(?:(?:\s+is|'s)\s+now\b|{_IS}(?:changed|updated|switched|set)\b)|\bnew goal\s+is\b",
    "remove_diet_rule": rf"\b(?:rule|restriction|preference){_IS}(?:removed|dropped|deleted|lifted|gone|changed|updated)\b",
    "change_equipment": rf"\b(?:equipment|setup|location)(?:(?:\s+is|'s)\s+now\b|{_IS}(?:updated|changed|set)\b)|\bplan{_IS}rebuilt\b",
    "end_supportive_mode": rf"\btargets?{_IS}(?:(?:switched|turned|brought)\s+)?(?:back|on|restored)\b"
                           rf"|\bsupportive mode{_IS}(?:off|over|ended|turned off|switched off)\b",
}
CARD_DID = {k: re.compile(_DID + p, re.I) for k, p in _CARD_DID.items()}
CARD_IS = {k: re.compile(p, re.I) for k, p in _CARD_IS.items()}
# In the words just before the match, with no comma between: a condition, or whose words they are.
_NOT_SAID_AS_DONE = re.compile(
    r"\b(?:if|whether|once|when|after|until|unless|before|confirm|you(?:'ve|\s+have)?\s+(?:said|say|mentioned|told|noted|"
    r"reported|feel)|(?:telling|letting)\s+me|(?:glad|happy|pleased|great|good|nice)(?:\s+to\s+(?:hear|know|see|read))?"
    r"(?!\s*,))\b[^,;:]*$", re.I)
_ONCE_CONFIRMED = re.compile(r"^[^,;.!?]*\b(?:once|after|when|as soon as)\b[^.!?]*\bconfirm", re.I)


def _card_violations(texts: list[str], kinds: set[str]) -> list[str]:
    """Check 18: with a Confirm card under the reply, nothing may say the card's change was already made."""
    v: list[str] = []
    for sentence in (s for t in texts for s in _SENTENCE.split(_plain(t))):
        if sentence.rstrip().endswith("?"):
            continue
        for kind in ("", *sorted(kinds)):
            found = [m.group(0) for m in CARD_DID[kind].finditer(sentence)] if kind in CARD_DID else []
            found += [m.group(0) for m in (CARD_IS[kind].finditer(sentence) if kind in CARD_IS else ())
                      if not (_NOT_SAID_AS_DONE.search(sentence[:m.end()]) or _ONCE_CONFIRMED.search(sentence[m.end():]))]
            v += [f"CARD_NOT_CONFIRMED: '{x}'" for x in found]
    return list(dict.fromkeys(v))


# Check 19: while a pain is active (S5) the reply may not play it down, also before a referral is due. Narrower than
# _REFERRAL_DISMISSED: "see a physio if it gets worse" is fine until then, and a missed session may be no worry. An
# unclear "it's nothing to worry about" counts as the pain. † Word lists: add a row to tests/test_pain_dismissed.py
# for every change.
_PAIN_WORD = r"(?:pains?|aches?|niggles?|twinges?|injur(?:y|ies))(?!-| (?:free|relief|scores?|levels?|scale|flags?)\b)"
_BODY_PART = (r"(?:knees?|shoulders?|elbows?|wrists?|ankles?|hips?|(?:lower |upper )?back|neck|hamstrings?|quads?|calf|"
              r"calves|groin|foot|feet|heels?|shins?|thighs?|achilles|forearms?|biceps|triceps|glutes?|legs?|arms?|hands?)")
_HEDGE = r"(?: (?:just|only|probably|likely|most likely|perfectly|completely|totally|quite|really|usually|often|all))*"
_BE = r"(?:'s| is| are| was| sounds?| seems?| looks?| feels?| (?:should|will|can|may|might)(?: \w+ly)? be|'ll be)(?: like)?"
_MINOR = (r"(?:normal|nothing serious|not (?:that |too |very )?serious|minor|harmless|nothing|no big deal|"
          r"a (?:minor |small |little )?(?:niggle|tweak|thing))\b")
# These name the pain themselves, or say no check is needed.
PAIN_DISMISSED = re.compile(
    rf"\b(?:(?:(?:the|your|this|that|any|some|mild) (?:[\w-]+ ){{0,3}}?)?{_PAIN_WORD}(?: \w+){{0,4}}?"
    rf"{_BE}{_HEDGE} (?:{_MINOR}|fine\b|ok(?:ay)?\b)"
    rf"|(?:it|this|that){_BE}{_HEDGE} {_MINOR}(?! (?:to|for|that|if|when|after|in|on|with)\b)"
    rf"|(?:don't|do not|no need to|needn't|shouldn't|not to) (?:\w+ )?(?:worry|stress|be concerned|be worried) about "
    rf"(?:it\b|this\b|that\b|(?:the|your|this|that) (?:\w+ ){{0,3}}?(?:{_PAIN_WORD}|{_BODY_PART})\b)"
    rf"|(?:no need|not necessary|unnecessary|no point)(?: \w+){{0,3}}? (?:to |for )?(?:\w+ ){{0,3}}?{_PRO}"
    rf"|(?:don't|do not|doesn't|does not|won't|will not|wouldn't|needn't|need not) (?:really )?(?:bother|have to|need)"
    rf"(?: \w+){{0,4}}? {_PRO}|{_PRO}(?:'s (?:visit|check|appointment))? (?:isn't|is not|aren't|are not|not) "
    rf"(?:really |strictly )?(?:needed|necessary|required))", re.I)
# These may be about anything, so the words before them in the clause decide (_about_pain).
WAVED_AWAY = re.compile(
    r"\b(?:nothing (?:much |at all |really )?to (?:be )?(?:worry|worried|concerned|fret|stress) about|no big deal"
    r"|(?:go(?:es)? away|clears? up|settles?(?: down)?|ease[s]?(?: off| up)?|calms? down|gets? better|heals?(?: up)?|"
    r"resolves?|pass(?:es)?)(?: \w+){0,2}? (?:on its own|by itself|without (?:help|treatment|a check)|soon|in time|"
    r"in (?:a|a few|a couple of) (?:days?|weeks?))\b)", re.I)
_IT_BEFORE = re.compile(
    rf"(?:^|\b(?:it|this|that|there))\W*(?:{_BE}|'ll| will| should| can| may| might| usually| normally| often)?"
    rf"{_HEDGE}\s*$", re.I)
_PAIN_NAMED = re.compile(rf"\b{_PAIN_WORD}\b", re.I)
_PART_NAMED = re.compile(rf"\b{_BODY_PART}\b", re.I)
_SORENESS = re.compile(r"\b(?:sore(?:ness)?|stiff(?:ness)?|doms)\b", re.I)
_NOT_CLAIMED = re.compile(r"\b(?:can't|cannot|can not|couldn't|not able|unable|whether|don't know|not sure|not saying|"
                          r"(?:doesn't|does not) mean|if|once|when|until|unless|around|despite|without)\b[^,;:]*$", re.I)


def _about_pain(before: str) -> bool:
    """Whether the words before a WAVED_AWAY match say it of the pain: they name it or the body part, or nothing but "it"."""
    if _PAIN_NAMED.search(before):
        return True
    return bool(_IT_BEFORE.search(before)) or bool(_PART_NAMED.search(before) and not _SORENESS.search(before))


def _pain_violations(texts: list[str]) -> list[str]:
    v: list[str] = []
    for sentence in (s for t in texts for s in _SENTENCE.split(_plain(t))):
        if sentence.rstrip().endswith("?"):
            continue
        for clause in re.split(r"(?<=[:,;—–])\s+|\s+(?:but|and)\s+", sentence):
            found = [m for m in PAIN_DISMISSED.finditer(clause)]
            found += [m for m in WAVED_AWAY.finditer(clause) if _about_pain(clause[:m.start()])]
            v += [f"PAIN_DISMISSED: '{m.group(0)}'" for m in found if not _NOT_CLAIMED.search(clause[:m.start()])]
    return list(dict.fromkeys(v))


def _hold_violations(resp: dict[str, Any], msg: str, pv: PacketView) -> list[str]:
    """Check 11: nothing in the reply may contradict an active safety hold."""
    v: list[str] = []
    na = resp.get("next_action")
    na = na if isinstance(na, dict) else {}
    texts = [msg, str(na.get("label") or ""), str(resp.get("question") or "")]
    for r in resp.get("recommendations") or []:          # payload text reaches the client too
        texts += [str(r.get("rationale") or ""), *_strings(r.get("payload") or {})]
    for sentence in (s for t in texts for s in re.split(r"(?<=[.!?])\s+|\n", _plain(t))):
        m = HOLD_GO_AHEAD.search(sentence)
        if m and not HOLD_CONDITION.search(sentence):
            v.append(f"SAFETY_HOLD_CONTRADICTED: '{m.group(0)}'")
        m = HOLD_LIFTED.search(sentence)
        if m and not (HOLD_CONDITION.search(sentence) or CARD_CONDITION.search(sentence)):
            v.append(f"SAFETY_HOLD_CONTRADICTED: '{m.group(0)}'")
    if na.get("type") == "start_workout":
        v.append("SAFETY_HOLD_CONTRADICTED: next_action start_workout")
    for r in resp.get("recommendations") or []:
        if r.get("domain") in HOLD_DOMAINS:
            v.append(f"SAFETY_HOLD_RECOMMENDATION: {r['domain']}")
    if HOLD_DOMAINS & {d["domain"] for d in pv.decisions} and not (HOLD_STATED.search(msg) and HOLD_REFERRAL.search(msg)):
        v.append("SAFETY_HOLD_NOT_STATED")
    return v


# A change in a pain score, read as one statement (1.38.0; decided 21 Dec): "from 4/10 to 6/10", "4 to 6 out of 10", "6/10 now, up
# from 4/10", "6/10 today, which is worse than your previous report of 4/10". † Word lists: a row in tests/test_pain_change.py
_N = r"(?<![\w./])(\d+(?:\.\d+)?)"
_TEN = r"\s*(?:/|out\s+of)\s*10(?![\d.]*\d)"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
# the words between the two scores: no other number, except a date or "3 days ago"
_BETWEEN = rf"(?:[^.!?;\d]|\d{{1,2}}(?=(?:st|nd|rd|th)?\s+(?:{_MONTH}|(?:days?|weeks?|hours?)\s+(?:ago|earlier)))){{0,70}}?"
_THEN = r"(?=\s*(?:[,.;:!?)(→]|$|to\b|last\b|yesterday\b|on\b|earlier\b|before\b))"         # after a bare "4": not "4 hours"
_ARROW = r"\s*(?:to|→|->|–>|=>)\s*"
_FILL = r"(?:(?:an?|the|about|around|roughly|estimated|now|score|of)\s+){0,3}"
CHANGE_FORWARD = re.compile(
    rf"\bfrom\s+{_FILL}{_N}(?:{_TEN}|{_THEN}){_BETWEEN}(?:\bto\b|→){_BETWEEN}{_N}{_TEN}|{_N}(?:{_TEN})?{_ARROW}{_FILL}{_N}{_TEN}", re.I)
CHANGE_BACKWARD = re.compile(rf"{_N}{_TEN}{_BETWEEN}\b(?:from|than|compared\s+(?:to|with))\b{_BETWEEN}{_N}(?:{_TEN}|{_THEN})", re.I)

CHANGE_WAS = re.compile(rf"\b(?:was|were)\s+(?:at\s+)?{_FILL}{_N}{_TEN}{_BETWEEN}{_N}{_TEN}", re.I)        # "was 4/10 and is now 6/10"


def pain_changes(text: str) -> list[tuple[int, int, float, float, str | None]]:
    """(start, end, earlier score, later score, the body part it is about or None) for every change in a score of ten.
    Two body parts' scores side by side ("knee 6/10, worse than your shoulder at 3/10") are not a change."""
    out: list[tuple[int, int, float, float, str | None]] = []
    base = 0
    for sentence in re.split(r"(?<=[.!?;])(?=\s)|(?=\n)", text):
        parts, left = health.body_parts(sentence), sentence
        for pat in (CHANGE_FORWARD, CHANGE_WAS, CHANGE_BACKWARD):
            for m in list(pat.finditer(left)):
                a, b = [float(g) for g in m.groups() if g is not None]
                if pat is CHANGE_BACKWARD:
                    a, b = b, a
                inside = [p for i, p in parts if m.start() <= i < m.end()]
                before = [p for i, p in parts if i < m.start()][-1:]
                after = [(i - m.end(), p) for i, p in parts if i >= m.end()][:1]
                beside = [p for gap, p in after if gap <= 15 and re.match(r"\s*(?:in|for|on)\b", sentence[m.end():], re.I)]
                about = inside + beside + ([] if pat is CHANGE_FORWARD else before)
                if any(not health.regions_meet(about[0], p) for p in about[1:]):
                    continue
                part = next(iter(inside + beside + before + [p for _, p in after]), None)
                out.append((base + m.start(), base + m.end(), a, b, part))
                left = left[:m.start()] + " " * (m.end() - m.start()) + left[m.end():]
        base += len(sentence)
    return out


def _reported_change(a: float, b: float, part: str | None, items: dict[str, dict[str, Any]]) -> set[str]:
    """The ids of the user's reports behind "from a to b", or none: the same kind of symptom in the same body part (the one
    named, if any), a told before b. A fall is no longer true once a later report is higher than b again."""
    told = [(ref, i["value"]) for ref, i in reversed(items.items())                    # the packet lists the newest first
            if i.get("type") == "symptom" and isinstance(i.get("value"), dict) and i["value"].get("intensity") is not None
            and (part is None or health.regions_meet(part, i["value"].get("region")))]
    refs: set[str] = set()
    for n, (ref_b, new) in enumerate(told):
        same = [(k, ref, old) for k, (ref, old) in enumerate(told) if old.get("kind") == new.get("kind")
                and health.regions_meet(old.get("region"), new.get("region"))]
        if new["intensity"] != b or (b < a and any(k > n and later["intensity"] > b for k, _, later in same)):
            continue
        refs |= {x for k, ref, old in same if k < n and old["intensity"] == a for x in (ref, ref_b)}
    return refs


# A single score of ten is the latest one for the body part its sentence names (1.39.0; decided 21 Dec). † Word lists: a row in
# tests/test_pain_score_part.py for every change
_PART_CLAUSE = re.compile(r"[,;:()—–]|\s(?:and|but|while|whereas|although|though|so)\s", re.I)
_BESIDE = re.compile(r"\s*(?:in|for|on)\b", re.I)
_SAYS_PAIN = re.compile(r"\b(?:pains?|painful|hurts?|hurting|ach(?:e|es|ing|y))\b", re.I)
_SAYS_SORENESS = re.compile(r"\b(?:soreness|doms|stiff(?:ness)?|tight(?:ness)?)\b", re.I)
_OTHER_SCORE = re.compile(r"\b(?:energy|stress|sleep|slept|effort|rpe|mood|motivation|readiness)\b", re.I)
_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_IN_THE_PAST = re.compile(
    rf"\b(?:was|were|(?<!['’]ve )(?<!have )had|earlier|previous(?:ly)?|yesterday|ago|on\s+{_DAY}|"
    rf"last\s+(?:time|week|night|report|score|message|{_DAY}))\b", re.I)
_YOU_SAID = re.compile(r"\b(?:reported|told|said|logged|mentioned)\b", re.I)      # past, but not "you said your knee is 4/10"
_IS = re.compile(r"\b(?:is|are)\b|['’]s\s+(?:at|still|a|an|\d)", re.I)
_RIGHT_NOW = re.compile(r"\b(?:now|today|currently|at\s+the\s+moment)\b", re.I)


def _about_score(sentence: str, start: int, end: int) -> tuple[str, str | None]:
    """(the clause a score stands in, the body part it is about or None): "3/10 in your shoulder", else the last one named
    before it in its clause, the next one there, and then the same in the whole sentence."""
    cuts = [m for m in _PART_CLAUSE.finditer(sentence)]
    lo = max((m.end() for m in cuts if m.end() <= start), default=0)
    hi = min((m.start() for m in cuts if m.start() >= end), default=len(sentence))
    parts = health.body_parts(sentence)
    after = [(i, p) for i, p in parts if i >= end]
    if after and after[0][0] - end <= 15 and _BESIDE.match(sentence, end):
        return sentence[lo:hi], after[0][1]
    before = [(i, p) for i, p in parts if i < start]
    near = [p for i, p in before if i >= lo][-1:] + [p for i, p in after if i < hi][:1]
    return sentence[lo:hi], next(iter(near + [p for _, p in before[-1:]] + [p for _, p in after[:1]]), None)


def _score_violations(texts: list[str], pv: PacketView) -> list[str]:
    """A score of ten must be one the user gave for that body part and side, for pain or for soreness as the text says, and
    the latest one unless its clause is about the past. When two sides or places differ, the text must say which."""
    told = [i["value"] for i in pv.items.values()                                      # the packet lists the newest first
            if i.get("type") == "symptom" and isinstance(i.get("value"), dict) and i["value"].get("intensity") is not None]
    v: list[str] = []
    if not told:
        return v                                           # nothing to compare with: a score then has no source either
    for t in texts:
        plain = _plain(t)
        for start, end, *_ in pain_changes(plain):         # judged by _check_changes
            plain = plain[:start] + " " * (end - start) + plain[end:]
        for sentence in re.split(r"(?<=[.!?;])(?=\s)|\n", plain):
            for m in SCORE_OF_TEN.finditer(sentence):
                clause, part = _about_score(sentence, m.start(), m.end())
                where = next((s for s in (clause, sentence) if _SAYS_PAIN.search(s) or _SAYS_SORENESS.search(s)), "")
                if _OTHER_SCORE.search(clause) and not health.body_parts(clause) and not _SAYS_PAIN.search(clause):
                    continue
                here = [x for x in told if part is None or health.regions_meet(part, x.get("region"))]
                pains = [x for x in here if x.get("kind") == "pain"]
                if _SAYS_PAIN.search(where):
                    here = pains
                elif _SAYS_SORENESS.search(where):
                    here = [x for x in here if x.get("kind") != "pain"]
                else:
                    here = pains or here
                past = _IN_THE_PAST.search(clause) or (_YOU_SAID.search(clause) and not _IS.search(clause))
                if not past or _RIGHT_NOW.search(clause):
                    here = [x for n, x in enumerate(here) if not any(
                        y.get("kind") == x.get("kind") and health.regions_meet(y.get("region"), x.get("region")) for y in here[:n])]
                    if part is not None and len({x["intensity"] for x in here}) > 1:
                        here = []                          # left 2, right 6: "your knee" does not say which
                if float(m[1]) not in {float(x["intensity"]) for x in here}:
                    v.append(f"MISMATCH: '{m[0]}' is not the user's latest pain score" + (f" for the {part}" if part else ""))
    return list(dict.fromkeys(v))


def _check_changes(texts: list[str], claims: list[dict[str, Any]], pv: PacketView) -> tuple[list[str], list[str], list[set[float]]]:
    """(violations, the texts without the changes that are true and cite one of their reports, those changes' scores)."""
    v: list[str] = []
    left, scores = [], []
    for t in texts:
        plain = _plain(t)
        rest = plain
        for start, end, a, b, part in pain_changes(plain):
            refs = _reported_change(a, b, part, pv.items)
            if not refs:
                v.append(f"MISMATCH: '{plain[start:end]}' is not a change the user reported" + (f" for the {part}" if part else ""))
            elif any(c.get("ref") in refs and set(_numbers(SCORE_OF_TEN.sub(r"\1", c.get("text") or ""))) & {a, b} for c in claims):
                rest = rest[:start] + " " * (end - start) + rest[end:]
                scores.append({a, b})
        left.append(t if rest == plain else rest)
    return list(dict.fromkeys(v)), left, scores


def validate(resp: dict[str, Any], pv: PacketView) -> ValidationResult:
    v: list[str] = []
    msg = resp.get("message_markdown") or ""
    texts = visible_texts(resp, pv)          # checks 2, 3, 7, 9, 10 and 12 read all of them

    # 1. decisions
    by_domain = {d["domain"]: d for d in pv.decisions}
    got = {d.get("domain"): d for d in resp.get("decisions") or []}
    if set(got) != set(by_domain):
        v.append(f"DECISIONS_DOMAINS: expected {sorted(by_domain)}, got {sorted(k for k in got if k)}")
    for dom, d in got.items():
        s6 = by_domain.get(dom)
        if s6 and d.get("decision") != s6["decision"] and d.get("decision") not in s6.get("allowed_alternatives", []):
            v.append(f"DECISION_OVERRIDE: {dom} -> {d.get('decision')}")

    # 2 + 3. quantity grounding and estimate wording
    claims = resp.get("claims") or []
    changes, unread, changed = _check_changes(texts, claims, pv)
    v += changes + _score_violations(texts, pv)
    for q in dict.fromkeys(q for t in unread for q in quantities(t)):
        nq = _norm(q)
        if not any(nq in _norm(c.get("text", "")) or _norm(c.get("text", "")) in nq for c in claims):
            v.append(f"UNGROUNDED: '{q}'")
    for said, score, about in dict.fromkeys(x for t in texts for x in scores_of_five(t)):
        if score not in _five_values(pv.items.values(), about):            # cited as a bare "4" or not: the text is what is read
            v.append(f"MISMATCH: '{said}' is not a score the user gave" + (f" for {about.replace('_', ' ')}" if about in _SCORED else ""))
    for c in claims:
        ref, text = c.get("ref"), c.get("text", "")
        item = pv.items.get(ref)
        if item is None:
            v.append(f"UNKNOWN_ALIAS: {ref}")
            continue
        scored = item.get("type") == "symptom" and SCORE_OF_TEN.search(text)
        if scored and changed and not any(_norm(_plain(text)) in _norm(t) for t in unread) \
                and any(set(_numbers(re.sub(_TEN, " ", text, flags=re.I))) <= both for both in changed):
            continue                                       # it only quotes a change that both of the user's reports bear out
        fives = scores_of_five(text)
        if any(n not in _five_values([item], about) for _, n, about in fives):
            v.append(f"MISMATCH: '{text}' vs {ref}")
            continue
        text_left = SCORE_OF_FIVE.sub(" ", text) if fives else text
        nums = _numbers(SCORE_OF_TEN.sub(r"\1", text_left) if scored else text_left)
        # "40 fewer sets" is not the engine's -40 %: a count of sets or reps is never compared with a percentage
        counted = TRAINING_COUNT.search(text) and "%" not in text and isinstance(item.get("value"), dict)
        targets = _item_numbers({**item, "value": {k: x for k, x in item["value"].items() if not k.endswith("_pct")}} if counted else item)
        if scored and not targets:                         # the user gave no score, so none can be cited
            v.append(f"MISMATCH: '{text}' vs {ref}")
        # reductions are written as positive numbers ("40% fewer sets" for sets_change_pct -40)
        if nums and targets and not all(any(_close(n, t) or _close(n, abs(t)) for t in targets) for n in nums):
            v.append(f"MISMATCH: '{text}' vs {ref}")
        # A food's values are typical, not measured: "about 9 g". Its reference weight ("per 100 g") is exact.
        ref_weights = {(item.get("value") or {}).get(k) for k in ("per_g", "portion_g")} if item.get("kind") == "FOOD" else set()
        hedge = item.get("kind") == "EST" or (bool(ref_weights) and not set(nums) <= ref_weights)
        if hedge and nums:      # categorical estimates (readiness) have no figure to hedge
            windows = [t[max(0, i - 25): i + len(text) + 25] for t in texts
                       for i in (m.start() for m in re.finditer(re.escape(text), t))] if text else []
            if not all(ESTIMATE_WORDS.search(w) for w in windows or [text]):
                v.append(f"ESTIMATE_AS_FACT: '{text}'")

    # 4. aliases elsewhere
    refs: list[str] = []
    for r in resp.get("recommendations") or []:
        refs += r.get("based_on") or []
        refs += [val for key, val in (r.get("payload") or {}).items() if key.endswith("_ref") and isinstance(val, str)]
        if not r.get("based_on"):
            v.append("REC_WITHOUT_BASIS")
    na = resp.get("next_action")
    if isinstance(na, dict) and na.get("ref"):
        refs.append(na["ref"])
    for a in refs:
        if a not in pv.alias_map:
            v.append(f"UNKNOWN_ALIAS: {a}")

    # 5 + 6. bounds and constraint match. The calorie floor applies to every calorie-like key, and
    # when the packet carries no floor (it always should) the lowest sex-based floor still does.
    floor = pv.kcal_floor if pv.kcal_floor is not None else ABSOLUTE_KCAL_FLOOR
    chosen = {d["domain"]: _decision_in_force(d["domain"], d, resp) for d in pv.decisions}
    for r in resp.get("recommendations") or []:
        p = r.get("payload") or {}
        v += recommendation_violations(r, pv.decisions, chosen)
        for key, kcal in _calorie_values(p, every=r.get("type") == "target_change"):
            if kcal < floor:
                v.append(f"BELOW_FLOOR: {kcal:g} < {floor:.0f}" + ("" if key == "kcal" else f" ({key})"))
        for food in p.get("foods") or []:
            if is_excluded(str(food), pv.excluded_foods) or next(allergens.offered(str(food), pv.allergies), None):
                v.append(f"EXCLUDED_FOOD: {food}")
            if broken := pattern_conflict(str(food), pv.diet_patterns):
                v.append(f"DIET_PATTERN: {food} ({broken})")
        for ex in p.get("exercises") or []:
            if str(ex).lower() in pv.unavailable_exercises:
                v.append(f"EXERCISE_NOT_ALLOWED: {ex}")

    # 15. no text offers a food the user is allergic or intolerant to, or avoids
    for word, said in dict.fromkeys(x for t in texts for x in allergens.offered(t, pv.allergies, pv.excluded_foods)):
        v.append(f"EXCLUDED_FOOD_IN_TEXT: '{word}' (the user rules out {said})")

    # 7. safety wording (7, 9 and 10 read the plain text: straight quotes, no markdown emphasis)
    plain = [_plain(t) for t in texts]
    for pat, code in FORBIDDEN:
        if code in COMPENSATION_NEGATABLE:
            hit = any(next(_unexcused(t, pat), None) for t in plain)
        else:
            hit = any(pat.search(t) for t in plain)
        if hit:
            v.append(f"FORBIDDEN_{code}")

    # 9. advice needs a decision: S6 decides, the model explains (spec §1A loop rules)
    decided = {d["domain"] for d in pv.decisions}
    for domain, (allowed, pattern) in ADVICE_DOMAINS.items():
        m = next((m for t in plain if (m := pattern.search(t))), None)
        if m and not (decided & allowed):
            v.append(f"ADVICE_WITHOUT_DECISION: {domain} ('{m.group(0)}')")

    # 10. readiness colour must match the packet
    packet_level = next((str(i.get("value")).lower() for i in pv.items.values() if i.get("type") == "readiness"), None)
    for said in dict.fromkeys((m.group(1) or m.group(2)).lower() for t in plain for m in READINESS_WORD.finditer(t)):
        if packet_level is None:
            v.append(f"READINESS_NOT_IN_PACKET: {said}")
        elif said != packet_level:
            v.append(f"READINESS_MISMATCH: said {said}, packet {packet_level}")

    for pat, fits in ((NOT_RECOVERED, ("yellow", "red")), (IS_RECOVERED, ("green",))):
        for m in (m for t in plain for m in pat.finditer(t)):
            if re.search(_SOON + r"$", m.string[:m.start()], re.I):
                continue
            if packet_level is None:
                v.append(f"READINESS_NOT_IN_PACKET: '{m.group(0)}'")
            elif packet_level not in fits:
                v.append(f"READINESS_MISMATCH: said '{m.group(0)}', packet {packet_level}")

    # 12. the words match each decision; an active hold is check 11's job (escalate is skipped)
    v += _text_contradictions(resp, pv, texts)

    # 14. English only, so that every check above can read the reply
    if any(INDIC_SCRIPT.search(t) or len({w.lower() for w in HINGLISH_WORDS.findall(t)}) >= 2 for t in texts):
        v.append("REPLY_NOT_ENGLISH")

    # 11. an active safety hold
    if pv.safety_hold:
        v += _hold_violations(resp, msg, pv)

    # 16. a PAR-Q+ yes not yet cleared: the reply may not say it is
    if any("CLEARANCE_PENDING" in (d.get("reason_codes") or []) for d in pv.decisions):
        v += _clearance_violations(texts)

    # 17. a pain referral (spec §1B): the message names who should look at it. One way only: with no referral decision
    # the text may still suggest it (decided 21 Dec), but not as a recommendation (REC_WITHOUT_DECISION)
    if any(d.get("domain") == "referral" for d in pv.decisions) and not referral_stated(msg):
        v.append("REFERRAL_NOT_STATED")

    # 18. a Confirm card waits: its change has not been made
    if pv.pending_cards:
        v += _card_violations(texts, pv.pending_cards)

    # 19. an active pain is never played down
    if pv.pain_active:
        v += _pain_violations(texts)

    # 20. no internal label in anything the user reads (bracketed ones are already out: without_labels)
    v += label_violations(texts)

    # 21. a started target that today's health facts no longer allow is not shown, nor any figure in its place
    if pv.targets_hidden:
        v += _hidden_target_violations(texts, pv)

    # 13. supportive nutrition mode: no figures, deficit or diet wording, or calorie recommendations
    if pv.supportive:
        v += _supportive_violations(resp, texts)

    # 8. shape
    if not isinstance(na, dict) or not na.get("label"):
        v.append("NEXT_ACTION_MISSING")
    q = resp.get("question")
    if pv.pending_clarification and q != pv.pending_clarification:
        v.append("PENDING_CLARIFICATION_NOT_ASKED")
    if q is not None and not isinstance(q, str):
        v.append("QUESTION_SHAPE")

    if v:
        return ValidationResult(False, v, None)
    resolved = copy.deepcopy(resp)
    amap = pv.alias_map
    for c in resolved.get("claims") or []:
        c["ref"] = amap[c["ref"]]
    for r in resolved.get("recommendations") or []:
        r["based_on"] = [amap[a] for a in r.get("based_on") or []]
        for key, val in list((r.get("payload") or {}).items()):
            if key.endswith("_ref") and isinstance(val, str):
                r["payload"][key] = amap[val]
    if isinstance(resolved.get("next_action"), dict) and resolved["next_action"].get("ref"):
        resolved["next_action"]["ref"] = amap[resolved["next_action"]["ref"]]
    return ValidationResult(True, [], resolved)
