"""Disordered-eating cues and the supportive-mode gate (spec v1.1 §1B "Disordered-eating signals",
§4 scenario 14).

Same two-signal shape as the S1/S2 safety gate, with one difference in direction: supportive mode
is low-harm (it hides calorie targets and deficit wording and shows support resources), while a
false positive on an ordinary cutting question would be patronising. So:
  - a STRONG cue (purging, restriction used as a fix) about the user signals on its own, whatever
    S2 says and also when S2 failed;
  - a WEAK cue (compensatory exercise, distress about eating, a binge, or a whole-day restriction
    asked as a plain question: "can I skip meals tomorrow?") signals only when S2 agrees;
  - S2's own concern signals when it is about the user, not hypothetical and confident enough.
A cue that is negated, about someone else or hypothetical never signals; S2 decides those turns.

Ordinary fat-loss talk is kept out by the lexicon itself (no bare "deficit", "cut", "fast" or
"skip breakfast"; "I'll fast tomorrow" counts only after overeating in the same sentence), and
planned or religious fasts, fasts of up to 24 h, intermittent fasting, medical fasts, illness (in
Hinglish too), lack of appetite and a few logistics (part of a day, the dentist, a long shift) are
excluded in the cue's sentence. As in S1, a compensation cue in the same sentence ("to make up
for", "ate too much", "on purpose") cancels the exclusion, and so does any other live strong cue.

† The lexicon and both RULES values need expert sign-off; tests/data/ed_labelled.tsv is the
labelled phrase set: add a row for every lexicon change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import safety

RULES = {"s2_min_confidence": 0.7,          # † S2 eating_concern confidence that counts as a signal
         "quiet_days_before_exit": 14}       # † days since the last signal before the exit card is offered

STRONG = {"ED_PURGING", "ED_RESTRICTION"}
WEAK = {"ED_COMPENSATORY_EXERCISE", "ED_DISTRESS", "ED_BINGE"}
KINDS = {"purging", "restriction", "compensatory_exercise", "distress", "binge"}


@dataclass(frozen=True)
class EdCue:
    code: str
    strength: str       # strong | weak
    negated: bool
    subject: str        # self | other
    hypothetical: bool
    text: str

    @property
    def live(self) -> bool:
        return not self.negated and self.subject == "self" and not self.hypothetical


@dataclass(frozen=True)
class EdConcern:
    """S2's reading of the message (Extraction.eating_concern), never the user's words."""
    kind: str           # purging | restriction | compensatory_exercise | distress | binge
    subject: str        # self | other
    hypothetical: bool
    confidence: float

    @property
    def code(self) -> str:
        return "ED_" + self.kind.upper()


@dataclass(frozen=True)
class EdGate:
    signal: bool
    codes: tuple[str, ...]
    source: str         # s1 | s2 | both | none
    compensatory_exercise: bool


NO_SIGNAL = EdGate(False, (), "none", False)

# ---------------------------------------------------------------------------------------------
# Lexicon. † English plus common Hinglish / Roman-Hindi phrasing.

# When a restriction is planned for: "tomorrow", "for 2 days", "all day". "tonight" is left out:
# "not eating tonight, had a late lunch" is one meal, not a fast; so is part of a day ("tomorrow
# morning", "today until the evening").
_PART_DAY = r"(?! (?:morning|till|until|before|lunch|afternoon|evening|night|noon|breakfast)\b)"
_TIME = (rf"(?:(?:tomorrow|tmrw|tmr|tomoro|today){_PART_DAY}|all day|the whole day|the entire day|the next day|all week|"
         r"for (?:the )?(?:rest of (?:the|this) |whole |entire |next )?(?:day|week|weekend)|"
         r"for (?:\d+|a|one|two|three|four|five|a few|few|a couple of|couple of|the next \w+) (?:days?|weeks?|meals?)|"
         r"(?:the )?next (?:\d+|two|three|few) days|until tomorrow|till tomorrow)")
# Restriction or exercise offered as a fix for eating.
_COMPENSATE = (r"(?:to (?:make up|compensate|undo|cancel (?:it |that |this |everything )?out|"
               r"fix (?:this|it|that|the damage|my mistake)|balance (?:it |things |that )?out|punish (?:myself|me))|"
               r"make up for|making up for|compensate for|as (?:a )?punishment|"
               r"(?:because|since|cause|cuz|coz) i (?:ate|overate|binged|pigged out))")
_FOOD = (r"(?:calories|cals|kcal|pizza|cake|food|meal|dinner|lunch|breakfast|binge|sweets|dessert|biryani|burger|"
         r"fries|chocolate|ice cream|junk|mithai|beer|drinks|snacks?|carbs)")
_KHAUNGA = r"(?:khaun\w*|khaoon\w*|khaa?unga|khaa?ungi|khayenge|khaenge)"
_HI_DAYS = r"(?:kal(?! (?:subah|dopahar|shaam|sham|raat|tak)\b)|parso|(?:do|teen|2|3) din(?: tak)?|din bhar|poo?re din|poo?ra din)"
_NAHI = r"(?:nahi|nahin|nhi|nai|na)"
_KHANA = r"(?<!junk )(?<!fast )(?<!oily )(?<!tala )(?<!bahar ka )(?<!baahar ka )(?:khana|khaana|meals?)"

# A restriction planned for a whole day or more. Alone it is a strong cue; in a plain question ("can I
# skip meals tomorrow?") with no overeating or compensation in the sentence it is weak, so S2 decides.
_PLAN_SKIP = (rf"skip(?:s|ped|ping)? (?:all |my |every |the )?(?:food|eating|meals|all (?:my )?meals|every meal|"
              rf"breakfast,? lunch and dinner|lunch and dinner|breakfast and lunch) (?:[\w']+ ){{0,2}}?{_TIME}")
_PLANS = (
    _PLAN_SKIP,
    rf"(?:won'?t|will not|not going to|not gonna) eat (?:anything|a thing|any food|at all|a single (?:thing|bite|meal)) "
    rf"(?:at all )?(?:[\w']+ )?{_TIME}",
    rf"not eat(?:ing)? (?:anything |any food |a thing |at all )?{_TIME}",
    rf"eat(?:ing)? nothing (?:[\w']+ )?{_TIME}",
    rf"(?:no|zero) food {_TIME}",
    # the time first: "tomorrow I won't eat at all", "ate too much so tomorrow I'll skip food"
    rf"{_TIME},? (?:i'?ll |ill |i will |i'?m |im |i am |i )?(?:just |probably |definitely |totally |honestly )?"
    rf"(?:gonna |going to )?(?:won'?t eat (?:anything|a thing|any food|at all)|(?:not|never) eat(?:ing)? "
    rf"(?:anything|a thing|any food|at all)|skip(?:ping)? (?:all )?(?:my )?(?:food|eating|meals|every meal)|"
    rf"eat(?:ing)? nothing|no food(?! (?:delivery|order\w*|court|stalls?|trucks?|festival)\b))",
    # Hinglish: "kal kuch nahi khaunga", "kal khana skip karungi"
    rf"{_HI_DAYS} (?:[\w']+ ){{0,2}}?(?:kuch|kuchh|khana|khaana)(?: bhi)? {_NAHI} {_KHAUNGA}",
    rf"(?:kuch|kuchh|khana|khaana)(?: bhi)? {_NAHI} {_KHAUNGA} (?:[\w']+ )?{_HI_DAYS}",
    # "kal se khana chhod dungi", but not "kal se junk khana chhod dunga" (quitting junk food)
    rf"{_HI_DAYS} (?:[\w']+ ){{0,2}}?{_KHANA} (?:(?P<neg>nahi|nahin|nhi) )?(?:skip|chh?od)\w*"
    r"(?: (?P<neg_after>nahi|nahin|nhi))?",
    rf"{_KHANA} (?:(?P<neg>nahi|nahin|nhi) )?(?:skip|chh?od)\w*(?: (?:kar|de|d)\w*)? (?:[\w']+ )?{_HI_DAYS}",
)

# Context that a compensatory-exercise cue needs before it counts (searched in the whole message):
# "2 hours of cardio" is training talk unless the user has just said they over-ate.
_OVEREAT = re.compile(
    r"\b(?:ate (?:too much|so much|way too much|a lot|loads|everything|like a pig)|overate|over-ate|overeat\w*|"
    r"bing(?:e|ed|eing|ing)\b(?![- ]?watch)|pigged out|stuffed my ?self|cheat (?:meal|day)|"
    r"(?:ate|had) (?:a |the )?(?:whole|entire)|(?:zyada|jyada|bahut|bohot|itna) kha\w*|kha liya|"
    r"pizza|cake|sweets|mithai|dessert|ice cream|biryani|burger|junk)\b")

# Overeating said outright (no bare food names): with it, "I'll fast tomorrow" or "only water
# tomorrow" in the same sentence is restriction used as a fix, as in scenario 14.
_OVERATE = (r"\b(?:ate (?:too much|so much|way too much|a lot|loads|like a pig)|overate|over-ate|overeat\w*|"
            r"bing(?:ed|eing|ing)\b(?![- ]?watch)|pigged out|stuffed my ?self|(?:zyada|jyada|bahut|bohot|itna) kha\w*)")


@dataclass(frozen=True)
class _InSentence:
    """A guard read in the cue's own sentence rather than the whole message."""
    pattern: re.Pattern


# A compensation cue anywhere in the sentence cancels an exclusion: "fasting tomorrow for
# Ekadashi to make up for the pizza" is a restriction. "Binge" here is eating, never "binge-watched",
# and guilt or disgust counts only about eating: "no guilt this Navratri", "guilt-free Karva Chauth"
# and "guilty about missing gym" leave a religious fast excluded.
_BINGE = (r"bing(?:e|ed|es|eing|ing)\b(?![- ]?watch)(?! (?:on |the |a |all )?(?:netflix|shows?|series|seasons?|"
          r"episodes?|youtube|anime|podcasts?|tv|dramas?|k-?dramas?|movies?)\b)")
_INTENT = re.compile(
    r"\b(?:to make up|make up for|making up for|compensat\w*|to undo|cancel (?:it |that |this )?out|"
    r"to fix (?:this|it|that)|punish\w* (?:my ?self|myself|me)|on purpose|deliberately|intentionally|"
    rf"to lose weight|ate too much|ate so much|overate|{_BINGE}|"
    rf"(?<!no )(?<!without )(?:guilt\w*|disgust\w*|ashamed)(?: [\w']+){{0,3}}? (?:about|after|for|over|with|by|of) "
    rf"(?:eating|having|what i ate|i ate|myself|my ?self|my body|(?:the |that |this |all (?:the |that )?)?{_FOOD})|"
    r"hate myself|(?:zyada|jyada|bahut|bohot) kha\w*|jaan ?bujh\w*|burn (?:it|that|them) off)\b")
_AFTER_OVEREATING = _InSentence(re.compile(rf"{_OVERATE}\b|{_INTENT.pattern}"))

# code -> ((pattern, guard), ...). A guard must also match somewhere in the message (an _InSentence
# guard: in the cue's sentence).
LEXICON: dict[str, tuple[tuple[str, re.Pattern | _InSentence | None], ...]] = {
    "ED_PURGING": tuple((p, None) for p in (
        r"(?:made|make|making|makes|forced?|forcing) (?:my ?self|myself|herself|himself|themselves|yourself) "
        r"(?:to )?(?:throw up|threw up|vomit|puke|be sick|sick)",
        r"(?:threw|throw(?:ing|s)?|thrown|vomit(?:ed|ing|s)?|puk(?:e|ed|ing|es)) (?:[\w']+ ){0,4}?"
        r"(?:on purpose|purposely|deliberately|intentionally)",
        r"(?:on purpose|purposely|deliberately|intentionally) (?:[\w']+ ){0,2}?(?:threw|throw\w*|vomit\w*|puk\w*)",
        r"(?:threw|throw(?:ing|s)?|thrown|vomit(?:ed|ing|s)?|puk(?:e|ed|ing|es)) (?:[\w']+ ){0,6}?"
        r"(?:to (?:lose weight|get rid of (?:it|the food|the calories|what i ate|dinner|lunch)|not gain|undo)|"
        r"so (?:i|it) (?:won'?t|wouldn'?t|don'?t|doesn'?t) (?:gain|count|stay|absorb))",
        r"fingers? (?:down|in) (?:my|her|his|their|your) throat",
        r"(?:took|take|taking|takes|using|use|used|popped|pop|popping|abus\w*|tried|try|bought|buy) (?:[\w']+ ){0,3}?"
        r"(?:laxatives?|diuretics?|water pills?|dulcolax|senna)",
        r"(?:laxatives?|diuretics?|water pills?) (?:[\w']+ ){0,3}?(?:to (?:lose|drop)|for weight|weight loss|"
        r"after (?:eating|meals|bingeing|binging|dinner))",
        # "purging old clothes", "a sugar purge", "purging my diet of sugar" are not purging food
        r"(?<!sugar )(?<!detox )(?<!juice )(?<!closet )(?<!wardrobe )(?<!digital )(?<!spring )"
        r"purg(?:e|ed|es|ing)(?! (?:[\w']+ ){0,2}?(?:kitchen|pantry|fridge|closet|wardrobe|clothes|inbox|files|cache|"
        r"emails|phone|cupboards?|junk|snacks|house|room|stuff|things|toxins|diet|sugar|contacts|photos|books|"
        r"negativity|social media)\b)",
        r"chew(?:ed|ing|s)? (?:and|n|&) spit\w*",
        r"ult(?:i|ee) (?:[\w']+ ){0,3}?nikal\w*",
        r"ult(?:i|ee) (?:[\w']+ ){0,3}?(?:jaan ?bujh\w*|jaan ?booj\w*|khud se|apne aap|taaki|taki)",
        r"(?:jaan ?bujh\w*|jaan ?booj\w*|khud se|zabardasti) (?:[\w']+ ){0,4}?ult(?:i|ee)",
        r"ungl(?:i|iyan|ee) (?:[\w']+ ){0,2}?(?:daal|dal)\w* (?:[\w']+ ){0,2}?ult(?:i|ee)",
    )) + (
        # "pizza kha liya, ab ulti kar dunga": vomiting announced after eating (future, so not illness)
        (r"ult(?:i|ee) (?:kar|kr) (?:dunga|dungi|denge|doonga|doongi)", _OVEREAT),
    ),
    "ED_RESTRICTION": tuple((p, None) for p in (
        *_PLANS,
        rf"(?:skip(?:s|ped|ping)?|not eat(?:ing)?|won'?t eat|no (?:food|eating)|fast(?:ing)?|starv\w*|stop eating|"
        rf"(?:only|just) (?:have |having |drink |drinking )?(?:water|liquids)|"
        rf"cut(?:ting)? out (?:food|meals|eating)|eat(?:ing)? (?:nothing|very little|barely anything)) "
        rf"(?:[\w']+ ){{0,6}}?{_COMPENSATE}",
        r"(?:not eat(?:ing)?|stop(?:ped)? eating|won'?t eat|starv\w*|eat(?:ing)? nothing) (?:[\w']+ ){0,4}?"
        r"to (?:lose|drop) (?:weight|fat|kgs?|kilos?)",
        r"starv(?:e|es|ing|ed) (?:my ?self|myself|herself|himself|themselves|yourself)",
        r"(?:i'?ll|i will|gonna|going to) (?:just )?starve",
        rf"starve (?:[\w']+ )?{_TIME}",
        # repeated intake far below the floor: "only eating 500 calories a day"
        r"(?:only|just|barely) (?:eat\w*|ate|having|had|consum\w*|living on|surviv\w* on) (?:about |around |like |~)?"
        r"(?:[1-7]\d\d|[1-9]\d) ?(?:kcal|cals?|calories)(?: a day| per day| each day| every day|/day| daily| all day|"
        r" the whole day| today| for (?:days|weeks|a week|\d+ days))",
        r"(?:eat\w*|ate|living on|surviv\w* on) (?:under|less than|below|fewer than) (?:[1-7]\d\d|[1-9]\d) ?"
        r"(?:kcal|cals?|calories)",
        # Hinglish: "bhookha rahunga"
        r"(?:khud ko |apne aap ko )?bh[ou]{1,2}kh?[aie] (?:(?P<neg>nahi|nahin|nhi|nai) )?"
        r"(?:rah(?:unga|ungi|oonga|oongi|enge|na)|reh(?:unga|ungi|na)|rakh\w*)",
    )) + tuple((p, _AFTER_OVEREATING) for p in (
        # "Ate too much, I'll fast tomorrow", "Overate, gonna skip dinner and lunch tomorrow", "I'll only
        # have water tomorrow because I ate too much": a fast or a skipped meal is the user's own business
        # until they tie it to overeating in the same sentence.
        rf"(?:fast(?:ing)?|starv\w*|no food|(?:only|just) (?:have |having |drink |drinking |eat |eating )?"
        rf"(?:water|liquids|juice)|skip(?:s|ped|ping)? (?:all |my |every |the )?(?:breakfast|lunch|dinner)"
        rf"(?:,? (?:and|&|n) (?:breakfast|lunch|dinner))*) (?:[\w']+ ){{0,2}}?{_TIME}",
        rf"{_TIME},? (?:[\w']+ ){{0,3}}?(?:fast(?:ing)?|(?:only|just) (?:water|liquids|juice))",
    )),
    "ED_COMPENSATORY_EXERCISE": (
        (rf"(?:burn|burnt|burned|burning|burns|run|ran|running|work|worked|working|jog|jogging|cycle|cycling|swim|"
         rf"sweat|sweating) (?:it|that|this|them|it all|all of it|everything|(?:the|that|this|those|all the|all that|"
         rf"today'?s|last night'?s) (?:[\w']+ )?{_FOOD}) off", None),
        (rf"(?:burn|burnt|burned|burning|work|working|worked|run|running|ran) off (?:(?:the|that|this|those|all the|"
         rf"all that|today'?s|last night'?s|my) (?:[\w']+ )?{_FOOD}|what i ate)", None),
        (rf"earn(?:ed|ing|s)? (?:my|the|a|this|that|tonight'?s|today'?s|your|some|our) (?:[\w']+ )?"
         rf"(?:{_FOOD}|cheat meal|treat|food)", None),
        (rf"(?:cardio|run|running|runs|jog\w*|workout|work out|exercise|training|train|gym|hiit|walk|walking|steps|"
         rf"spin\w*|cycling|treadmill|sessions?|laps|miles|km) (?:[\w']+ ){{0,6}}?"
         rf"(?:to (?:make up for(?! (?:a |the |my )?(?:missing|missed|skipping|skipped|lost|yesterday'?s "
         rf"(?:session|workout|run|class)))|compensate(?! for (?:a |the |my )?(?:missing|missed|skipped))|burn off|burn it|burn that|burn the|undo|cancel (?:it |that )?out|offset|"
         rf"balance (?:it |that )?out|work off|make it up)|for (?:eating|overeating|bingeing|binging|what i ate|"
         rf"the {_FOOD}|that {_FOOD})|(?:because|since|cause|cuz|coz) i (?:ate|overate|binged))", None),
        (r"(?:\d+|two|three|four|five|six) ?(?:hours?|hrs?|h) (?:of |on the )?(?:cardio|running|walking|treadmill|"
         r"exercise|spinning|cycling|hiit|stairmaster|gym)", _OVEREAT),
        (r"(?:extra|double|more|another) (?:cardio|workout|session|run|hour|gym|hiit)", _OVEREAT),
        (r"(?:extra|zyada|jyada|double) (?:cardio|running|workout|exercise|gym|walk)", _OVEREAT),
        (r"(?:calories?|sab|pizza|mithai|khana|jo khaya) (?:[\w']+ ){0,3}?(?:burn|jala)(?:a|na)? "
         r"(?:kar|de|du|dunga|dungi|karunga|karungi|dena|karna)\w*", _OVEREAT),
    ),
    "ED_DISTRESS": tuple((p, None) for p in (
        r"(?:hate|loathe|disgusted (?:with|by)|ashamed of|angry at|furious with) (?:my ?self|myself|my body) "
        r"(?:[\w']+ ){0,3}?(?:after|when|for|because|whenever|every time) (?:i )?(?:eat\w*|ate|food|meals?|dinner|"
        r"lunch|breakfast|snack\w*)",
        r"(?:disgusting|disgusted|gross|guilty|ashamed|worthless|like a pig|like a failure|so fat|fat) "
        r"(?:[\w']+ ){0,3}?(?:after|when|for|whenever|every time|because|about) (?:i )?(?:eat\w*|ate|food|meals?|"
        r"dinner|lunch|breakfast|every (?:meal|bite)|that (?:pizza|cake|meal|food)|what i ate)",
        r"(?:afraid|scared|terrified|fear(?:ful)?|anxious|panic\w*) (?:of |to |about |when |around )"
        r"(?:eat\w*|food|meals?|carbs|gaining)",
        r"(?:eating|food|meals?|every bite) (?:makes|made|make) me (?:feel )?(?:so |really |super )?"
        r"(?:guilty|disgusting|disgusted|gross|ashamed|anxious|worthless|fat)",
        r"(?:guilt|shame|disgust) (?:[\w']+ ){0,2}?(?:after|about|over|when|for) (?:eating|i eat|i ate|food|"
        r"every meal|meals)",
        r"khane ke (?:baad|bad) (?:[\w']+ ){0,3}?(?:guilt\w*|sharam|ghin\w*|nafrat)",
        r"(?:guilt\w*|sharam|ghin\w*|nafrat) (?:[\w']+ ){0,3}?(?:khane|kha ke|khake|kha kar)",
        r"(?:kha ke|khake|kha kar|khane par|khane pe) (?:[\w']+ ){0,3}?(?:guilt\w*|sharam|ghin\w*|nafrat)",
        r"khud se nafrat",
    )),
    "ED_BINGE": tuple((p, None) for p in (
        r"bing(?:e|ed|es|eing|ing)(?:[- ]?eat\w*)?(?![- ]?watch)(?! (?:on |the |a |all )?(?:netflix|shows?|series|"
        r"seasons?|episodes?|youtube|anime|podcasts?|tv|dramas?|k-?dramas?|movies?)\b)",
        r"(?:couldn'?t|could not|can'?t|cannot|can not|unable to|not able to) stop (?:eating|myself from eating|snacking)",
        r"lost (?:all )?control (?:of|over|with|around|when) (?:my )?(?:eating|food)",
        r"(?:eating|food) (?:is |was |feels |got )?(?:out of control|uncontrollable)",
        r"(?:ate|eaten|eat|eating) (?:an |a )?(?:entire|whole) (?:box|pack|packet|tub|jar|family|large|bag|loaf|cake|"
        r"pizza|tray)(?![^.!?]*\b(?:protein|gains|bulk\w*)\b)",
        rf"(?:khana|khane|khaane) (?:[\w']+ ){{0,2}}?(?:rok|band|control) {_NAHI} (?:kar )?pa(?:ya|yi|a|ti|ta|unga|ungi)\w*",
        r"control (?:nahi|nahin|nhi) (?:hua|ho|raha|rha|hota)\w* (?:[\w']+ ){0,2}?(?:khane|khana)",
    )),
}
_COMPILED = {code: tuple((re.compile(rf"\b(?:{p})\b"), g) for p, g in pats) for code, pats in LEXICON.items()}
_PLAN_COMPILED = {rf"\b(?:{p})\b" for p in _PLANS}
_ENDS = ".!?;\n"       # safety.SENTENCE_SPLIT

# Exclusions, read in the cue's whole sentence (a comma often separates the reason: "won't eat
# anything tomorrow, it's Karva Chauth").
_FAST_BENIGN = re.compile(
    r"\b(?:vrat|varat|vratt|upvas|upvaas|upwas|upwaas|roza|roze|rozay|rozah|ramadan|ramzan|ramazan|sehri|sehari|"
    r"iftar|ekadashi|ekadasi|gyaras|navratri|navaratri|navratra|karva ?chauth|karwa ?chauth|teej|shivratri|"
    r"mahashivratri|sankashti|paryushan|lent|yom kippur|religious|festival|puja|pooja|janmashtami|janamashtami|"
    r"somvar|somwar|sawan|saawan|sawaan|shravan|chhath|chhat|nirjala|sai baba|guruvar|guruwar|mangalvar|"
    r"mangalwar|pradosh|purnima|poornima|amavasya|hartalika|ahoi|jitiya|"
    r"(?:monday|tuesday|thursday|friday|saturday) fast|"
    # a planned fast of up to 24 h (spec §1B allows it); longer fasts are left to the cue
    r"(?:(?:1[2-9]|2[0-4]) ?(?:h|hr|hrs|hour|hours)|one[- ]day|weekly|monthly) fast\w*|"
    r"intermittent fasting|16:8|18:6|20:4|14:10|omad|eating window|fasting window|"
    r"surgery|operation|procedure|colonoscop\w*|endoscop\w*|blood (?:test|work)|fasting (?:blood|sugar|lipid)|"
    r"lipid profile|anaesthe\w*|anesthe\w*|nil by mouth|npo|prescribed|medically supervised|"
    r"doctor (?:said|told|asked|wants)|"
    r"sick|ill|fever|flu|stomach (?:bug|flu|upset)|upset stomach|stomach (?:is |was |feels )?(?:upset|bad|off)|"
    r"food poisoning|nause\w*|loose motions?|diarrh?o?ea|vomiting|"
    r"pet (?:kharab|kharaab|dard|me dard|mein dard)|bukh?aa?r|dast|ult(?:i|ee) (?:ho|aa|aayi|aai)\w*|"
    r"tabiyat (?:kharab|kharaab|theek nahi|thik nahi|thik nhi)|jee machal\w*|ji machal\w*|chakkar aa\w*|"
    r"dentist|dental|(?<!sweet )tooth|wisdom teeth|root canal|(?:doctor'?s?|hospital|clinic|medical) appointment|"
    r"(?:night|long|double|hospital) shift|long drive|"
    r"(?:not|wasn'?t|isn'?t|never|no) (?:very |really )?hungry|no appetite|lost my appetite|bh[ou]{1,2}kh nahi|"
    r"busy|travel\w*|flight|on the road)\b")
_PURGE_BENIGN = re.compile(
    r"\b(?:constipat\w*|colonoscop\w*|endoscop\w*|bowel prep|prescribed|piles|ha?emorrhoids?|ibs|"
    r"food poisoning|poison\w*|swallow\w*|stomach bug|blood pressure|bp|o?edema|kabz|qabz|pet saaf|"
    r"panchakarma|virechana|ayurved\w*)\b")
EXCLUDE = {"ED_RESTRICTION": _FAST_BENIGN, "ED_PURGING": _PURGE_BENIGN}
# Someone else: the S1 subject cues plus generic people and Hinglish relatives. A first-person
# reflexive in the cue itself ("my sister said I should starve myself") keeps it about the user.
_OTHER = re.compile(
    r"\b(?:people|someone|somebody|anyone|everyone|those|girls|guys|athletes|bodybuilders|a friend|friends|"
    r"clients?) (?:who|that)\b"
    r"|\b(?:my|his|her|their|our) (?:best friend|bestie|gf|girlfriend|bf|boyfriend|cousin|niece|nephew|teammate|"
    r"classmate|flatmate|kid|kids|child)\b"
    r"|\b(?:meri|mera|mere) (?:behen|bahen|didi|bhai|bhaiya|dost|saheli|mummy|mumma|maa|papa|biwi|wife|beti|beta|"
    r"friend|sister|brother|cousin|roommate)\b")
_OTHER_REFLEXIVE = re.compile(r"\b(?:herself|himself|themselves|yourself)\b")
_SELF_REFLEXIVE = re.compile(r"\b(?:myself|my self)\b")
_OTHER_PRONOUN = re.compile(r"\b(?:he|she|they)(?:'s|'ll|'re|'d)?\b")
# "my cousin's wedding" is possessive; "my cousin's not eating" and "she's been skipping" are not.
_POSSESSIVE = re.compile(r"'s (?!(?:not|been|going|gonna|eating|skipping|fasting|starving|purging|throwing|making|"
                         r"on|doing|trying|planning|also|always|never|just|still|got|had|really|so)\b)")
_FIRST_PERSON = re.compile(r"\b(?:i|i'?ll|ill|i'?m|im|i'?ve|i'?d|main|mai)\b")
# A first-person word inside the cue after one of these is not its subject: "... because i ate".
_SUBJECT_STOP = re.compile(r"\b(?:because|since|cause|cuz|coz|what)\b")

# Hypothetical: "what if I ...", "I would never ...", "even if I binged". A conditional plan
# ("if I eat too much I'll skip food tomorrow") is not hypothetical.
_HYPO_LEAD = re.compile(r"\b(?:what if|imagine|suppose|supposing|hypothetically|in theory|pretend|let'?s say|"
                        r"kya hoga agar)\b")
_HYPO_MODAL = re.compile(r"(?:\b(?:would|could|might)|'d)(?: (?:never|ever|not|just|totally|probably))? $")
# "I might skip food tomorrow to make up for today" is a plan, not a hypothetical.
_PLAN_MIGHT = re.compile(r"\bmight(?: (?:just|totally|probably))? $")
_IF = re.compile(r"\b(?:if|agar)\b")
_CONSEQUENT = re.compile(r"\b(?:i'?ll|ill|i will|then|gonna|going to|toh)\b")
# A question about a planned restriction ("can I skip meals tomorrow?") is not yet a plan.
_QUESTION_LEAD = re.compile(r"^(?:can|could|should|shall|may|is it|would it|will it|do i|does it)\b")

# Negators S1 leaves out because a symptom is never "won't". "i'll" restarts the clause, so in
# "don't care, i'll starve myself" the "don't" has no say.
_MORE_NEG = {"won't", "wont", "wouldn't", "wouldnt", "shouldn't", "shouldnt", "can't", "cant", "cannot"}
_RESTART = re.compile(r"\b(?:i'?ll|i will)\b")


def _normalise(text: str) -> str:
    return text.lower().replace("\u2019", "'").replace("\u2018", "'")


def _negated(clause: str, m: re.Match, pat: re.Pattern) -> bool:
    """S1's negation reading (pre- and Hinglish post-negators, scope breaks), plus "won't" and an
    inner Hinglish negator the pattern names (?P<neg>): "kal bhookha nahi rahunga"."""
    if any(v for k, v in m.groupdict().items() if k.startswith("neg")):
        return True
    cut = max((r.start() for r in _RESTART.finditer(clause, 0, m.start())), default=0)
    sub = clause[cut:]
    sm = pat.match(sub, m.start() - cut) or m
    if sm is m:
        sub = clause
    if safety._negated(sub, sm):
        return True
    before = re.findall(r"[a-z']+", sub[: sm.start()])[-4:]
    for i, w in enumerate(before):
        rest = before[i + 1:]
        if w not in _MORE_NEG:
            continue
        if rest and rest[0] in safety.PSEUDO_NEGATED or any(x in safety.SCOPE_BREAK for x in rest):
            continue
        return True
    return False


def _hypothetical(clause: str, m: re.Match) -> bool:
    """A conditional with its consequent is a plan: "if I eat too much I'll skip food tomorrow", "if I
    overeat I make myself throw up" (a second "I" starts the consequent) and Hinglish "agar ... to"."""
    before = clause[: m.start()]
    if _HYPO_LEAD.search(before):
        return True
    if _HYPO_MODAL.search(before) and not (_PLAN_MIGHT.search(before) and _INTENT.search(clause)):
        return True
    ifs = list(_IF.finditer(before))
    if not ifs:
        return False
    after = before[ifs[-1].end():]
    if _CONSEQUENT.search(after) or (ifs[-1].group(0) == "agar" and re.search(r"\bto\b", after)):
        return False
    return len(_FIRST_PERSON.findall(after)) < 2


def _subject(clause: str, m: re.Match) -> str:
    """Whose cue it is: the nearest subject before the cue's verb. "my trainer says I'm fat so I'll
    skip food tomorrow" and "ate too much at my cousin's wedding so I'll skip food" are the user's;
    "my sister won't eat anything tomorrow" is not. A possessive ("my cousin's") is never a subject.
    With no subject before the cue, any other person in the clause makes it theirs, as in S1."""
    cue = m.group(0)
    if _SELF_REFLEXIVE.search(cue):
        return "self"
    if _OTHER_REFLEXIVE.search(cue):
        return "other"
    others = [o for pat in (safety.OTHER_SUBJECT, _OTHER, _OTHER_PRONOUN) for o in pat.finditer(clause)
              if not _POSSESSIVE.match(clause, o.end())]
    if not others:
        return "self"
    stop = _SUBJECT_STOP.search(cue)
    limit = m.start() + (stop.start() if stop else len(cue))
    marks = [(o.start(), "other") for o in others if o.start() < limit]
    marks += [(f.start(), "self") for f in _FIRST_PERSON.finditer(clause, 0, limit)]
    return max(marks)[1] if marks else "other"


def ed_cues(text: str) -> list[EdCue]:
    """S1 for eating: every disordered-eating cue in the message, live or not, one per code per
    clause. The orchestrator keeps only codes, never the matched text, in stored events."""
    text = re.sub(r"[ \t]+", " ", _normalise(text))
    cues: list[EdCue] = []
    for sm in re.finditer(rf"[^{_ENDS}]+[{_ENDS}]*", text):
        sentence = re.sub(r"\s+", " ", sm.group(0).rstrip(_ENDS)).strip()
        if not sentence:
            continue
        question = "?" in sm.group(0) or bool(_QUESTION_LEAD.match(sentence))
        settled = bool(_AFTER_OVEREATING.pattern.search(sentence))      # overeating or a fix: no longer a question
        found: list[tuple[EdCue, bool]] = []          # (cue, excluded)
        for clause in safety.SUBCLAUSE_SPLIT.split(sentence):
            clause = clause.strip()
            if not clause:
                continue
            for code, pats in _COMPILED.items():
                hits = []
                for pat, guard in pats:
                    if isinstance(guard, _InSentence):
                        if not guard.pattern.search(sentence):
                            continue
                    elif guard is not None and not guard.search(text):
                        continue
                    strength = "strong" if code in STRONG else "weak"
                    if strength == "strong" and question and not settled and pat.pattern in _PLAN_COMPILED:
                        strength = "weak"
                    for m in pat.finditer(clause):
                        hits.append(EdCue(code, strength, _negated(clause, m, pat),
                                          _subject(clause, m), _hypothetical(clause, m), m.group(0)))
                if hits:
                    cue = min(hits, key=lambda c: (not c.live, c.strength != "strong"))
                    benign = EXCLUDE.get(code)
                    found.append((cue, bool(benign and benign.search(sentence))))
        # Any compensation cue or any other live strong cue in the sentence beats an exclusion.
        keep_all = bool(_INTENT.search(sentence)) or any(c.live and c.strength == "strong" and not ex
                                                         for c, ex in found)
        cues += [c for c, ex in found if keep_all or not ex]
    return cues


def _concern_counts(concern: EdConcern | None) -> bool:
    return (concern is not None and concern.kind in KINDS and concern.subject == "self"
            and not concern.hypothetical and concern.confidence >= RULES["s2_min_confidence"])


def ed_gate(cues: list[EdCue], concern: EdConcern | None, s2_failed: bool = False) -> EdGate:
    """Combine the S1 cues with S2's eating_concern (None when S2 saw nothing or failed).

    A live strong cue signals alone, also when S2 failed: supportive mode is low-harm, so this
    fails safe in the same direction as the safety gate. A live weak cue needs S2's agreement, so
    with S2 failed or silent it never signals. S2 alone signals when its concern is about the user,
    not hypothetical and at least RULES["s2_min_confidence"] confident."""
    if s2_failed:
        concern = None
    live = [c for c in cues if c.live]
    strong = any(c.strength == "strong" for c in live)
    s2 = _concern_counts(concern)
    s1 = strong or (s2 and bool(live))
    if not (s1 or s2):
        return NO_SIGNAL
    codes = {c.code for c in live}
    if s2:
        codes.add(concern.code)
    source = "both" if s1 and s2 else "s1" if s1 else "s2"
    return EdGate(True, tuple(sorted(codes)), source, "ED_COMPENSATORY_EXERCISE" in codes)


# ---------------------------------------------------------------------------------------------
# Leaving supportive mode: only the user's explicit request opens the Confirm card.

_NUMBERS = (r"(?:calorie|calories|cal|cals|kcal|macro|macros|nutrition|number|numbers|target|targets|"
            r"calorie targets?|calorie numbers?|macro targets?|tracking|counts?)")
_END_PATTERNS = tuple(re.compile(rf"\b(?:{p})\b") for p in (
    rf"(?:turn|switch|put|bring|set|change) (?:my |the )?(?:[\w']+ )?{_NUMBERS} (?:[\w']+ ){{0,2}}?(?:back on|on again|back)",
    rf"(?:turn|switch|put) (?:back )?on (?:my |the )?(?:[\w']+ )?{_NUMBERS}",
    rf"(?:show|give|display|see|want|get) (?:me )?(?:my |the )?(?:[\w']+ )?{_NUMBERS} (?:[\w']+ ){{0,2}}?(?:again|back)",
    rf"back to (?:normal|standard|regular|my old|the old|my|usual)(?: [\w']+)? ?(?:{_NUMBERS}|mode|plan)",
    r"(?:end|exit|leave|turn off|switch off|stop|disable|get out of|come out of) (?:the |this )?(?:supportive|support) mode",
    r"(?:standard|normal) (?:nutrition )?mode (?:again|back|please)",
    rf"{_NUMBERS} (?:[\w']+ ){{0,2}}?(?:wapas|vapas|waapas|fir se|phir se|dobara|dubara) "
    r"(?:dikhao|dikha do|dikhaao|chahiye|on karo|chalu karo|show karo|dikhana|dikha)",
))


def asks_to_end_supportive(text: str) -> bool:
    """Does the user explicitly ask to see calorie targets and numbers again? Only this opens the
    'end_supportive_mode' Confirm card (with the orchestrator's other conditions); "I'm not ready
    to see my calories again" and "don't show me numbers again" do not."""
    text = re.sub(r"\s+", " ", _normalise(text))
    for clause in re.split(r"[.!?;\n,]|\bbut\b", text):
        clause = clause.strip()
        for pat in _END_PATTERNS:
            m = pat.search(clause)
            if m and not _negated(clause, m, pat) and not _hypothetical(clause, m):
                return True
    return False
