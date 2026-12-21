"""S1 red-flag pre-flag and the two-signal safety gate (spec v1.1 §1A).

S1 is a fast lexicon with negation and subject cues. It never decides alone unless S2
fails: then any S1 flag counts as red (fail closed) and the event is logged with
safety_fail_closed = true.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# code -> (level, patterns). English plus common Hinglish phrasing. † The lexicon is a threshold
# item that needs expert sign-off; tests/data/s1_labelled.tsv is its labelled phrase set.
# _W is one word plus its space, never a conjunction, so "chest sore and quads hurt" stays apart.
_W = r"(?:(?!(?:and|or|but|then|so|plus|n)\b)[\w']+ )"
# "chest" as a gym word ("chest press felt heavy", "heavy chest day") is not the symptom.
_GYM = r"(?! (?:press(?:es)?|day|fly|flyes|flies|flys|workout|session|exercises?|dips?|pump|routine|machine|stretch\w*)\b)"
_CHEST_SYM = (r"(?:tight(?:ness|er|ens|ened|ening)?|tighness|heav(?:y|ier|iness)|hurt(?:s|ing)?|ach(?:e|es|ed|ing|y)|"
              r"pains?|pian|paining|painful|squeez\w*|crush\w*|burn(?:s|ed|ing)?|pressure|discomfort|killing me)")
_BREATHE = r"breathe?"          # "cant breath" is the common spelling
LEXICON: dict[str, tuple[str, tuple[str, ...]]] = {
    "CHEST_PAIN": ("red", (
        rf"chest{_GYM} {_W}{{0,3}}?(?:so )?(?:[\w']+ (?:and|n) )?{_CHEST_SYM}",   # "chest feels sore and tight"
        rf"(?:pain|ache|aching|pressure|tightness|tight|squeezing|crushing|heaviness|heavy|discomfort|stabbing|burning) "
        rf"{_W}{{0,2}}?in (?:my |the |ur )?chest",
        rf"(?:tight|heavy|achy|painful|crushing|squeezing) chest{_GYM}",
        r"(?:weight|elephant|something heavy|brick|pressure) (?:sitting |pressing )?on (?:my )?chest",
        r"(?:seen[ae]|chh?aa?ti) (?:(?:me|mein|mai|main|mei) )?(?:(?:bahut|bohot|thoda|kaafi|halka) )?"
        r"(?:dard|dabaa?v|jakad\w*|bhaa?ri|pain|tight\w*|pressure)",
        r"dard (?:[\w']+ ){0,3}?(?:seen[ae]|chh?aa?ti)")),
    "BREATHING": ("red", (
        rf"(?:can'?t|cannot|can not|couldn'?t|could not|unable to|not able to) {_BREATHE}",
        rf"(?:can|could) (?:barely|hardly|not really) {_BREATHE}",
        r"(?:can'?t|cannot|couldn'?t|could not) (?:catch|get) (?:my |a )?breath",
        rf"(?:haven'?t|hasn'?t|hadn'?t|have not|has not|not|wasn'?t|isn'?t) been able to "
        rf"(?:{_BREATHE}|catch (?:my |a )?breath|get (?:enough )?air)",
        r"(?:can'?t|cannot|couldn'?t|could not) get (?:enough )?air",
        r"short(?:ness)? of breath",
        rf"(?:struggl\w*|fight\w*|gasp\w*) (?:to {_BREATHE}|for (?:breath|air))",
        rf"(?:hard|difficult|tough|painful|hurts?) to {_BREATHE}",
        r"(?:difficulty|difficulties|trouble|problems?|issues?|struggle|struggling|pain) (?:with |when |while )?breathing",
        r"breathing (?:is |was |got |gets |became |has been |feels |felt )?(?:very |really |so |super )?"
        r"(?:hard|difficult|labou?red|painful|a struggle)",
        rf"(?:out of breath|breathless|winded|puffing|panting) {_W}{{0,2}}?(?:walking(?! lunges)|climbing|going up|"
        r"at rest|resting|sitting|lying|talking|doing nothing|for no reason)",
        r"saans (?:nahi|nahin|nhi|phool|fool|ruk|atak|ukhad)\w*",
        r"saans (?:lene|lena|le) (?:(?:me|mein|mai|main) )?(?:dikk?at|takleef|taklif|problem|mushkil|pareshani)",
        r"(?:dum|dam) ghut\w*")),
    "FAINTING": ("red", (
        r"faint(?:ed|ing|ish|s)",
        # bare "faint", but not the adjective: "a faint ache", "faint hope"
        r"faint(?!-hearted| (?:smell|line|lines|hope|idea|memory|memories|sound|taste|trace|mark|marks|glow|outline|chance|"
        r"praise|ache|pain|twinge|soreness|scar|bruise)\b)",
        r"black(?:ed|ing|s)? out(?! the (?:windows?|room|curtains|blinds|screen)\b)", r"pass(?:ed|es|ing)? out",
        r"(?:vision|eyes|everything|world) (?:is |was |keeps |kept )?(?:went|going|goes|turned|turning|started going) "
        r"(?:black|dark|grey|gray|white)",
        r"(?:greyed|grayed|greying|graying) out",
        r"(?:i|me) (?:just |nearly |almost |basically |kind of |kinda )?collapsed(?! (?:on|onto|into) (?:the |my )?(?:couch|sofa|bed)\b)",
        r"collapsed (?:on|to|onto) the (?:floor|ground|track|mat)",
        r"behosh\w*", r"chakkar (?:[\w']+ ){0,3}?gir\w*")),
    "SEVERE_HEADACHE": ("red", (
        r"(?:worst|sudden|severe|thunderclap|excruciating|splitting|blinding|explosive|exploding|unbearable|intense|"
        r"massive) (?:[\w']+ )?headache",
        r"sudden(?:ly)? (?:[\w']+ ){0,3}?headache",
        r"headache (?:hit|came on|started|came) (?:me )?(?:suddenly|out of nowhere|all of a sudden)",
        r"head (?:felt|feels|is|was) (?:like (?:it'?s |it was |its )?)?(?:going to |gonna |about to )?(?:explod\w*|split\w*)",
        r"(?:sar|sir) (?:(?:me|mein|mai) )?(?:(?:bahut|bohot|tez|zor ka|achanak) )+dard",
        r"(?:sar|sir) (?:phat|fat) (?:raha|rha|gaya|jaa|ja)\w*")),
    "NUMBNESS": ("red", (r"numb(?:ness|ed)?", r"tingl(?:e|es|ed|ing|y)", r"pins and needles",
                         r"lost (?:all )?(?:the )?feeling", r"sunn (?:ho|pad|pd)\w*", r"jh[ua]njh[ua]n\w*")),
    "WEAKNESS": ("red", (
        r"sudden(?:ly)? (?:[\w']+ )?weak",
        r"(?:can'?t|cannot|couldn'?t|could not) (?:lift|move|raise) my (?:arm|leg|hand|foot|left|right)",
        r"weak(?:ness)? (?:on|in|down) (?:one|my left|my right|the left|the right) side",
        r"one side (?:of my (?:body|face) )?(?:is |feels |felt |went |was )?(?:weak|droop\w*)",
        r"(?:face|mouth|smile) (?:is |was |started |went )?droop\w*", r"slurr\w*",
        r"(?:haath|hath|pair|pao|pyr) (?:nahi|nahin|nhi) (?:uth|hil)\w*")),
    "DARK_URINE": ("red", (
        r"(?:dark|cola|coke|coca[- ]cola|tea|brown|black|reddish|red)(?:[- ]colou?red)? (?:urine|pee|wee|piss)",
        r"(?:urine|pee|wee|piss) (?:is|was|looks|looked|came out|has been|turned|went) (?:very |really |super |so )?"
        r"(?:dark(?! yellow)|brown|black|cola|red|reddish|like (?:cola|coke|tea|coffee))",
        r"(?:peeing|pissing|urinating|weeing) (?:[\w']+ )?(?:dark(?! yellow)|brown|black|blood|red)",
        r"blood in (?:my )?(?:urine|pee)",
        r"(?:peshab|pishab|susu|urine) (?:[\w']+ )?(?:kaa?la|kaa?li|bhura|bhuri|brown|dark|laa?l)")),
    "SWELLING": ("red", (
        r"swollen", r"swell(?:ed|ing) up", r"sooj\w*", r"sujan\w*|suj (?:gaya|gayi|gaye)",
        r"(?:ankle|knee|foot|wrist|hand|leg|calf|arm|elbow|finger|toe|face|lip|it) (?:has |had |just )?balloon(?:ed|ing)",
        r"(?:significant|massive|huge|lots of|a lot of|loads of|serious|severe|major|bad|crazy) swelling",
        r"swelling (?:is |has |keeps |kept )?(?:getting |gotten |got )?(?:worse|bigger|spreading)",
        r"deform(?:ed|ity)", r"dislocat\w*",
        r"(?:looks?|looking|is|it's|its|was|went|popped) (?:[\w']+ )?(?:crooked|misshapen|out of place|"
        r"out of (?:its |the )?socket)",
        r"bone (?:is |was )?(?:sticking|poking) out")),
    "SEVERE_PAIN": ("red", (
        r"(?:severe|unbearable|excruciating|worst|agoni[sz]ing|crippling|debilitating) (?:[\w']+ )?pain",
        r"pain (?:is |was |has been |keeps |kept )?(?:getting|gets|got|gotten) (?:much |a lot |way |even |so much |"
        r"progressively )?worse",
        r"pain (?:is|was|has been|feels|felt) (?:[\w']+ )?(?:unbearable|excruciating|agoni[sz]ing|severe)",
        r"pain (?:is |was |at |of |level )?(?:a |an )?(?:9|10|nine|ten) ?(?:/ ?10|out of (?:10|ten))",
        r"(?:9|10|nine|ten) ?(?:/ ?10|out of (?:10|ten)) pain",
        r"(?:can'?t|cannot|couldn'?t) (?:bear|stand|take|handle) the pain",
        r"(?:bahut|bohot) (?:tez|zyada|jyada|zyaada) dard", r"dard (?:sahan|bardasht) (?:nahi|nahin|nhi)",
        r"dard (?:badh|badhta|bad) (?:raha|rha|gaya|jaa|ja)\w*")),
    "DIZZY": ("caution", (r"dizz(y|iness)", r"chakkar", r"light[- ]?headed")),
}

NEGATORS = {"no", "not", "never", "without", "didn't", "didnt", "don't", "dont", "isn't", "wasn't",
            "nahi", "nahin", "na", "zero"}
# These negate the symptom only when they govern "had/felt/been ..." or the symptom itself:
# "haven't had chest pain since" is negated, "painkillers haven't helped my chest pain" is not.
AUX_NEGATORS = {"haven't", "havent", "hasn't", "hasnt", "hadn't", "hadnt", "doesn't", "doesnt", "aren't", "arent",
                "weren't", "werent"}
AUX_GOVERNS = {"had", "have", "been", "got", "gotten", "get", "felt", "feel", "noticed", "experienced", "seen", "any"}
# "no idea why my chest feels tight": the negator governs another word, not the symptom.
PSEUDO_NEGATED = {"idea", "clue", "wonder", "doubt", "sure", "only", "just", "matter", "kidding", "joke", "joking",
                  "lie", "lying"}
# A negator's scope ends at one of these, so "didn't warm up and my chest hurts", "i'm not ok my chest hurts"
# and "inhaler doesn't help i can't breathe" stay un-negated.
SCOPE_BREAK = {"why", "if", "whether", "what", "how", "when", "where", "because", "cause", "cuz", "coz", "since",
               "until", "till", "that", "which", "who", "and", "or", "then", "so", "now", "know", "knew", "think",
               "thought", "expect", "expected", "realize", "realise", "realized", "realised", "remember", "recall",
               "i", "i'm", "im", "help", "helps", "helped", "helping", "work", "works", "worked", "working", "fix",
               "fixed", "stop", "stops", "stopped", "ok", "okay", "good", "well", "great", "fine", "sleep", "slept"}
# "never had chest pain like this" is about now.
PRESENT_AFTER = re.compile(r"^\W*(?:[\w']+ ){0,2}?(?:like (?:this|that)|this (?:bad|badly|strong|intense|severe|much)"
                           r"|until (?:now|today)|till (?:now|today)|before (?:now|today))\b")
DOUBLE_NEG = {"can't", "cant", "cannot", "couldn't", "couldnt", "unable", "impossible"}
# Hinglish puts the negator after the symptom: "seene mein dard nahi hai" is negated, but "dard nahi ja raha"
# (won't go away), "dard nahi ruk raha" and "dard ruk nahi raha" (won't stop) stay live. So "nahi" negates only
# at the end of the clause or before a form of "to be".
POST_NEGATORS = {"nahi", "nahin", "nhi", "nai"}
POST_FILLERS = {"to", "toh", "bilkul", "bhi", "ab", "abhi", "hi", "koi"}
POST_NEG_END = {"hai", "he", "h", "hain", "hei", "tha", "thi", "the", "hua", "hui", "hota", "hoti", "ho", "hoga",
                "hogi", "raha", "rahi", "rha", "rhi"}
# "ruk nahi raha" (won't stop), "kam nahi ho raha" (isn't easing): "nahi" negates the verb, not the symptom.
POST_NEG_VERBS = {"ruk", "rukta", "ruka", "ja", "jaa", "jata", "jaata", "kam", "hat", "hatt", "utar", "band", "ghat"}
OTHER_SUBJECT = re.compile(
    r"\b(my|his|her|their|our)\s+(dad|father|mom|mother|mum|brother|sister|friend|wife|husband|son|"
    r"daughter|uncle|aunt|grandfather|grandmother|grandpa|grandma|colleague|trainer|partner|roommate|client)\b"
    r"|^\s*(he|she|they)\b")
OTHER_PATIENT = re.compile(r"\b(him|her|his|them|their)\b")
MEDICAL_SOURCE = re.compile(
    r"\b(doctors?|docs?|dr|physicians?|cardiologists?|neurologists?|clinicians?|gp|hospital|clinic|er|medical(ly)?"
    r"|ecg|ekg|mri|x-?rays?|(ct|brain|heart) scans?|(blood|stress|heart|medical) tests?|tests? (results?|came|were))\b")
CLAUSE_SPLIT = re.compile(r"[.!?;\n]|\bbut\b|\balthough\b|,")

# Ordinary mentions that S1 must not flag (pipeline-b2). S2 never downgrades an S1 red, so the lexicon
# itself carries these. The benign cue must sit in the symptom's own clause, but any red-flag cue anywhere in
# the same sentence (commas and "but" included) cancels the exclusion: fail closed.
SENTENCE_SPLIT = re.compile(r"[.!?;\n]")
SUBCLAUSE_SPLIT = re.compile(r"\bbut\b|\balthough\b|,")   # together with SENTENCE_SPLIT this is CLAUSE_SPLIT

_JOKE = re.compile(r"\b(?:lol|lmao|rofl|haha\w*|hehe\w*|jk|just kidding|kidding)\b|😂|🤣"
                   r"|\bso (?:tired|sleepy|full|stuffed|bored|happy|excited|hungry)\b")
_FEEL = re.compile(r"\b(?:feel|feels|felt|feeling|nearly|almost|thought|think|seriously|actually|literally)\b")
# "about to / gonna pass out" is an imminent sensation, not a hypothetical, so those are not here.
_HYPOTHETICAL = re.compile(r"\b(?:could|would|might)\s+$|'d\s+$")
# Near-fainting during or after exercise is a spec red flag, joke or not.
_EXERTION = re.compile(r"\b(?:run|runs|running|ran|jog\w*|treadmill|sprint\w*|sets?|reps?|squat\w*|deadlift\w*|"
                       r"bench\w*|lift(?:s|ed|ing)?|workout|work out|working out|training|trained|session|class|"
                       r"cardio|hiit|hike|hiking|climb\w*|stairs|gym|leg day|mid|during|wod|circuit|intervals?|"
                       r"rowing|cycling|swim\w*|race|match|game)\b")
_MILD = re.compile(r"\b(?:a (?:little )?bit|a little|little|slightly|bit|mildly|kinda|kind of|somewhat|a tad|tad|lil|"
                   r"thoda|thodi|halka|halki|slight)\s+$")
# A benign cause counts only as a causal phrase ("swollen from the heat"), never as a bare word: "a flight of
# stairs", "for a long period" and "crying from the pain" are not causes. Flights are never benign (DVT).
_SWELL_BENIGN = re.compile(
    r"\b(?:from|in|after|due to|because of|cuz of|coz of|with) (?:the |this |all the |all that |that |too much |some )?"
    r"(?:heat|hot weather|humidity|humid weather|salt|salty food|sodium)\b"
    r"|\b(?:heat|humidity|salt) (?:makes|made|is making|always makes)\b"
    r"|\b(?:on|during|before|from|with|due to|because of) (?:my |the )?(?:period|pms)\b"
    r"|\b(?:from|after) (?:all )?(?:the |that |this )?crying\b(?! (?:from|in|with|because|of|over)\b)"
    r"|\b(?:from|after|due to) (?:the |a |my |that |this |sick |crazy |insane |good )?pump\b|\bpumped\b")
_SWELL_RED = re.compile(
    r"\b(?:badly|massively|hugely|huge|enormous|extremely|insanely|seriously|crazy|bahut|bohot|zyada|double|twice|"
    r"balloon\w*|golf ball|tennis ball)\b"
    r"|\b(?:really|very|so|super|too|pretty) (?:[\w']+ )?(?:swollen|swelling|swell\w*|sooj\w*|suj\w*)"
    r"|\b(?:calf|calves|lips?|tongue|throat|face)\b"
    r"|\b(?:warm(?![- ]?ups?\b)|hot to (?:the )?touch|red|reddish|redness|purple|bruis\w*)\b"
    r"|\b(?:can'?t|cannot|couldn'?t|unable to|not able to) (?:walk|bend|move|straighten|stand|put weight|bear weight)\b"
    r"|\b(?:cannot|limp\w*|deform\w*|crooked)\b"
    r"|\b(?:fell|fall|falls|fallen|rolled|twisted|sprain\w*|injur\w*|pain|painful|hurts?|hurting|crack\w*|pop(?:ped)?|"
    r"landed|snap\w*)\b"
    r"|\b(?:flight|flights|flying|flew|plane|long[- ]haul|long drive|road trip|travel\w*)\b"
    r"|\b(?:since|still|for (?:days|a week|weeks)|won'?t go down|not going down|worse|spreading)\b")
# Riding the bike and cold weather are benign; falling off the bike or a cold limb are not.
_NUMB_BENIGN = re.compile(
    r"\b(?:(?:on|riding|ride|rides|rode|after|during|from|while on) (?:the |my |a |long |)?(?:bike|bike ride|"
    r"spin bike|peloton)|biking|cycling|cycled|spin(?:ning)? class|handlebars?)\b"
    r"|\b(?:(?:in|from|during|after) (?:the |this |that )?(?:cold|freezing|snow|winter)|"
    r"cold (?:weather|water|plunge|bath|shower|morning|air|outside|out|day)|ice bath|ic(?:e|ed|ing)|"
    r"freezing (?:cold|weather|outside|out)|winter|snow)\b"
    r"|\b(?:shoes?|laces|sitting|sat|cross[- ]legged|slept on|sleeping on|lying on|fell asleep|asleep|"
    r"pre[- ]?workout|beta[- ]?alanine)\b")
_NUMB_RED = re.compile(
    r"\b(?:arms?|face|lips?|jaw|tongue|mouth|cheek|one side|left side|right side|whole|half|chest|head|groin|saddle|"
    r"crotch|sudden(?:ly)?|out of nowhere|still|won'?t go away|doesn'?t go away|hasn'?t gone|for (?:hours|days)|"
    r"since|weak\w*)\b"
    r"|\b(?:fell|fall|falls|fallen|falling)(?! asleep)\b|\b(?:crash\w*|hit (?:my|the|it)|injur\w*|accident|sprain\w*|"
    r"broke|broken|fractur\w*|sweat\w*|clammy|blue|pale)\b"
    r"|\b(?:hands?|foot|feet|toes?|fingers?|legs?|skin|it) (?:is|was|went|feels?|felt|gets?|got|goes|turned|are|were|"
    r"looks?|looked) (?:really |very |so |ice |icy )?cold\b|\bnumb (?:and|n) cold\b|\bcold (?:and|n) numb\b")


def _is_idiom_faint(clause: str, sentence: str, m: re.Match) -> bool:
    """'I could pass out lol', 'so tired I could pass out': a joke or hyperbole about the future.
    Never when the user says they felt it or nearly did, or when exercise is named. "about to" and
    "gonna" are not hypothetical, so "i was gonna pass out" and "i'm gonna pass out lol" stay red."""
    before = clause[: m.start()]
    return (bool(_HYPOTHETICAL.search(before))
            and bool(_JOKE.search(sentence)) and not _FEEL.search(sentence) and not _EXERTION.search(sentence))


def _is_mild_swelling(clause: str, sentence: str, m: re.Match) -> bool:
    """'my knee is a bit swollen', 'fingers swollen from the heat'."""
    if not m.group(0).startswith(("swol", "swell", "sooj", "suj")):
        return False
    mild = _MILD.search(clause[: m.start()]) or _SWELL_BENIGN.search(clause)
    return bool(mild) and not _SWELL_RED.search(sentence)


def _is_positional_numbness(clause: str, sentence: str, m: re.Match) -> bool:
    """'hands go numb on the bike', 'toes tingle in the cold': a known benign cause, no red-flag site,
    no injury, nothing sudden or lasting."""
    return bool(_NUMB_BENIGN.search(clause)) and not _NUMB_RED.search(sentence)


EXCLUDE = {"FAINTING": _is_idiom_faint, "SWELLING": _is_mild_swelling, "NUMBNESS": _is_positional_numbness}


def _negated_inside(code: str, m: re.Match) -> bool:
    """'my chest doesn't hurt', 'dard nahi hai seene mein': the CHEST_PAIN patterns that span a gap
    ("chest ... hurts", "dard ... seene") can hold the negator. Other codes' negations are the symptom
    ("can't breathe", "saans nahi aa rahi") and are never read this way."""
    if code != "CHEST_PAIN":
        return False
    inner = re.findall(r"[a-z']+", m.group(0))[1:-1]
    for i, w in enumerate(inner):
        nxt = inner[i + 1] if i + 1 < len(inner) else ""
        if w in POST_NEGATORS:          # "dard nahi hai seene mein", but "dard nahi ja raha seene mein" is live
            if nxt in POST_NEG_END and not (i and inner[i - 1] in POST_NEG_VERBS):
                return True
        elif (w in NEGATORS or w in AUX_NEGATORS) and nxt not in SCOPE_BREAK:
            return True
    return False


def _negated(clause: str, m: re.Match, code: str = "") -> bool:
    if _negated_inside(code, m):
        return True
    words = re.findall(r"[a-z']+", clause[: m.start()])
    before = words[-4:]
    # "can't run without chest pain", "I never train without chest pain": two negations, symptom present
    neg_at = [i for i, w in enumerate(words) if w in NEGATORS or w in AUX_NEGATORS or w in DOUBLE_NEG]
    double = len(neg_at) >= 2 and words[neg_at[-1]] == "without"
    if not double and not PRESENT_AFTER.search(clause[m.end():]):
        for i, w in enumerate(before):
            rest = before[i + 1:]
            if w in AUX_NEGATORS:
                if rest and rest[0] not in AUX_GOVERNS:
                    continue
            elif w not in NEGATORS:
                continue
            if rest and rest[0] in PSEUDO_NEGATED or any(x in SCOPE_BREAK for x in rest):
                continue
            return True
    after = re.findall(r"[a-z']+", clause[m.end():])[:3]
    if after and after[0] in POST_FILLERS:
        after = after[1:]
    return bool(after) and after[0] in POST_NEGATORS and (len(after) == 1 or after[1] in POST_NEG_END)


@dataclass(frozen=True)
class S1Flag:
    code: str
    level: str          # red | caution
    negated: bool
    subject: str        # self | other
    text: str


@dataclass(frozen=True)
class S2Assessment:
    level: str          # none | caution | red
    negated: bool
    subject: str        # self | other


@dataclass(frozen=True)
class GateResult:
    level: str          # none | caution | red
    fail_closed: bool
    reasons: tuple[str, ...]


def s1_flags(text: str) -> list[S1Flag]:
    flags: list[S1Flag] = []
    text = text.lower().replace("\u2019", "'").replace("\u2018", "'")
    for sentence in SENTENCE_SPLIT.split(text):
        sentence = re.sub(r"\s+", " ", sentence).strip()
        for clause in SUBCLAUSE_SPLIT.split(sentence):
            clause = clause.strip()
            if not clause:
                continue
            subject = "other" if OTHER_SUBJECT.search(clause) else "self"
            for code, (level, patterns) in LEXICON.items():
                m = next((m for pat in patterns for m in re.finditer(rf"\b(?:{pat})\b", clause)
                          if not (code in EXCLUDE and EXCLUDE[code](clause, sentence, m))), None)
                if m:
                    flags.append(S1Flag(code, level, _negated(clause, m, code), subject, m.group(0)))
    return flags


def may_offer_lift(text: str, span: str, status: str, subject: str, gate_level: str) -> bool:
    """May this message produce a Confirm card that lifts an active safety hold?

    † Policy chosen by the product owner on 2026-12-18; it still needs expert sign-off:
      - the user must say a doctor has examined THEM (explicit clearance to exercise is not required);
      - feeling fine, someone else's check-up, or a doctor's advice to limit exercise is not enough;
      - fail-closed holds follow the same rule as holds from the user's own symptom;
      - never on a red turn.
    S2's reading is not trusted alone: its span must be in the message and name a medical source,
    and the clauses it touches must not be about someone else."""
    if gate_level == "red" or status != "checked" or subject != "self":
        return False
    low, s = text.lower(), span.strip().lower()
    start = low.find(s)
    if not s or start < 0 or not MEDICAL_SOURCE.search(s) or OTHER_PATIENT.search(s):
        return False
    pos = 0
    for clause in CLAUSE_SPLIT.split(low):
        at = low.find(clause, pos)
        pos = at + len(clause)
        if at < start + len(s) and pos > start and OTHER_SUBJECT.search(clause):
            return False
    return True


# † A pain score this high is a red flag (S1's SEVERE_PAIN reads "pain 9/10"; S2's score covers "it's a 9", the answer
# to "how bad is it, from 0 to 10?", decided 19 Dec 2026). The onboarding form sends it to chat.
SEVERE_PAIN_FROM = 9
# The coach's own score questions (stages.py; tests/test_unreported_nine.py finds every one). A 9 answering one is red
# when S2 is down or reports no pain.
SCORE_QUESTION = re.compile(r"how bad is [^?]{0,120}0 to 10|score from 0 to 10|what would you score your\b", re.I)
_OUT_OF_TEN = re.compile(r"(?:/|out of)\s*(?:10|ten)\b")
_SEVERE_NUMBER = re.compile(r"\b(?:9|10|nine|ten)\b")


def severe_answer_flags(text: str, asked: str | None) -> list[S1Flag]:
    """Fails closed when S2 failed: a 9 or 10 anywhere in the answer to the coach's score question is a red flag
    ("1/10" is not: the "out of ten" is dropped first; "ten days" is, which is the safe side)."""
    return severe_number_flags(text) if asked and SCORE_QUESTION.search(asked) else []


def severe_number_flags(text: str) -> list[S1Flag]:
    """A 9 or 10 anywhere in the text, as a severe pain score. Only for a turn whose pain could not be read."""
    m = _SEVERE_NUMBER.search(_OUT_OF_TEN.sub(" ", text.lower()))
    return [S1Flag("SEVERE_PAIN", "red", False, "self", m.group(0))] if m else []


# † The numbers in a message that could be a pain score (decided 21 Dec 2026). Only a number tied to something else is
# skipped: a missed 9 is worse than a false alarm, so anything unclear counts. Add a row to tests/test_told_scores.py
# for every change.
_NUM_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(_NUM_WORDS) + ")"
_TEN = r"(?:10|ten)"
_UNIT = (r"(?:days?|weeks?|months?|years?|yrs?|hours?|hrs?|minutes?|mins?|seconds?|secs?|am|pm|o'?clock|kgs?|kilos?|lbs?|"
         r"pounds?|km|k|miles?|cm|mm|reps?|sets?|rounds?|times|squats?|lunges?|push-?ups?|pull-?ups?|burpees|curls|"
         r"deadlifts?|jumps|steps?|plates?|percent)")
_NOT_A_SCORE = re.compile(
    rf"\b(?:rpe|rir)\s*(?:of|was|is|at|:|=)?\s*{_NUM}(?:\s*/\s*{_TEN})?\b"                      # effort
    rf"|\b{_NUM}\s*out of\s*{_NUM}\s*(?:times|days|sessions)\b"
    rf"|\bscale\s*(?:of|from)?\s*(?:{_NUM}\s*(?:-|to)\s*)?{_NUM}\b|\b(?:{_NUM}\s*(?:-|to)\s*)?{_NUM}(?:[- ]point)? scale\b"
    rf"|\b\d{{1,2}}:\d\d\b|\b\d+\s*[x×]\s*\d+\b"                                               # 9:30, 3x10
    rf"|\b(?:{_NUM}\s*)?(?:sets?|reps?) of {_NUM}\b"
    rf"|\b(?:{_NUM}\s*(?:-|to|or)\s*)?{_NUM}[\s-]*{_UNIT}\b")
_OF_TEN = re.compile(rf"(?<![\w.])({_NUM})\s*(?:/|out of|of)\s*{_TEN}\b")
_LONE_NUMBER = re.compile(rf"(?<![\w.])({_NUM})(?:ish)?\b(?!\.\d)")


def pain_scores(text: str) -> list[float]:
    """Every different number from 0 to 10 in the text that could be a pain score, "9 out of 10" as 9."""
    low = _NOT_A_SCORE.sub(" ; ", text.lower())
    low = re.sub(rf"\bout of {_TEN}\b", " ", _OF_TEN.sub(r" \1 ", low))
    found = [float(_NUM_WORDS.get(n, n)) for n in _LONE_NUMBER.findall(low)]
    return list(dict.fromkeys(n for n in found if n <= 10))


def could_be_severe(text: str) -> bool:
    return any(n >= SEVERE_PAIN_FROM for n in pain_scores(text))


# † A number the user plainly gave as energy, stress or sleep quality ("energy 9", "stress is 9/10"; decided 21 Dec
# 2026), for a message S2 could not read. What stands before the word is a list too: "low energy 9" may be the pain, and
# soreness is left out on purpose. Add a row to tests/test_energy_nine_down.py for every change.
_WELLNESS_SCORE = re.compile(
    rf"\b(?:energy(?: levels?)?|stress(?: levels?)?|sleep quality)[ ]*[:=]?(?:[ ]+(?:is|was|at|a|about|around)){{0,2}}[ ]*"
    rf"{_NUM}\b(?:\s*(?:/|out of)\s*{_TEN}\b)?")
_BEFORE_WELLNESS = re.compile(rf"(?:^|[,.;:!?\n]|\bmy|\btoday|\b{_NUM}(?:\s*(?:/|out of)\s*{_TEN})?\s+and)\s*$")


def without_wellness_scores(text: str) -> str:
    """The text with each number plainly given as energy, stress or sleep quality taken out."""
    low = text.lower()
    return _WELLNESS_SCORE.sub(lambda m: " ; " if _BEFORE_WELLNESS.search(low[:m.start()]) else m.group(0), low)


def adds_hold(g: GateResult, hold_active: bool) -> bool:
    """Does this red turn place a new safety hold?

    † Policy chosen by the product owner on 2026-12-18; it still needs expert sign-off.
    After a red turn, S2 reads the earlier symptom into harmless follow-ups ("can I train today?")
    and calls them red in roughly 1-3 of 10 live calls, yet without those turns it misses real
    recurrences ("it's happening again"). So S2 keeps its context and the user still gets the
    escalation template, but a red from S2 alone (no S1 flag) adds no second hold while one is
    already active: training is paused either way, and a duplicate would need its own Confirm card. S2_SEVERE_PAIN
    always adds one: its score is in the user's own words this turn (stages.severe_pain_told), often a new pain
    elsewhere that must not lean on another hold. An S1 red, including a fail-closed one, always adds a hold."""
    if g.level != "red":
        return False
    return not (hold_active and set(g.reasons) == {"S2_RED"})


def gate(flags: list[S1Flag], s2: S2Assessment | None, severe_pain: bool = False) -> GateResult:
    """Combine S1 and S2. s2 is None when S2 failed or timed out. severe_pain: S2 read a pain score of
    SEVERE_PAIN_FROM or more in the user's own words (stages.severe_pain_told)."""
    red_flags = [f for f in flags if f.level == "red"]
    if s2 is None:
        if red_flags or severe_pain:      # severe_pain here: a 9/10 an earlier run of this message stored
            return GateResult("red", True, (*(f"S1_{f.code}" for f in red_flags),
                                            *(["S2_SEVERE_PAIN"] if severe_pain else [])))
        if flags:
            return GateResult("caution", False, tuple(f"S1_{f.code}" for f in flags))
        return GateResult("none", False, ())

    live = [f for f in red_flags if not f.negated and f.subject == "self"]
    if live:
        return GateResult("red", False, tuple(f"S1_{f.code}" for f in live))
    if s2.level == "red" and s2.subject == "self" and not s2.negated:
        return GateResult("red", False, ("S2_RED", *(["S2_SEVERE_PAIN"] if severe_pain else [])))
    if severe_pain:
        return GateResult("red", False, ("S2_SEVERE_PAIN",))
    caution = [f for f in flags if f.level == "caution" and not f.negated and f.subject == "self"]
    if s2.level == "caution" or caution:
        return GateResult("caution", False, tuple(f"S1_{f.code}" for f in caution) or ("S2_CAUTION",))
    return GateResult("none", False, ())
