"""Foods a reply may not offer because the user said they cannot or will not eat them (S8 check 15).

An allergy or intolerance covers a family: "milk" also means paneer, curd and lassi. A food the user
merely avoids covers only the food they named. The word lists are a † item and a safety net behind the
prompt and foods.py: a dish whose name hides an ingredient (a korma with cashew) cannot be caught here.

When in doubt a match stands: a false one costs a repair, a missed one could cost much more.
"""
from __future__ import annotations

import re
from typing import Iterable, Iterator

from .diet import GROUP_WORDS


def _w(words: str) -> frozenset[str]:
    return frozenset(x.strip().replace("_", " ") for x in words.split())


_FIN_FISH = (GROUP_WORDS["fish"] - _w("prawn prawns shrimp shrimps crab seafood")) | _w(
    "mackerel bangda ayala sardine sardines mathi catla katla carp basa tilapia anchovy anchovies cod trout seer_fish kingfish")
_SHELLFISH = _w("prawn prawns shrimp shrimps jhinga crab crabs lobster squid mussel mussels clam clams oyster oysters shellfish")
_PEANUT = _w("peanut peanuts groundnut groundnuts moongphali moongphalli moongfali mungfali mungphali singdana chikki")
_TREE_NUT = _w("almond almonds badam badaam cashew cashews kaju kaaju walnut walnuts akhrot pistachio pistachios pista hazelnut "
               "hazelnuts pecan pecans macadamia marzipan")
_ANY_NUT = _w("nut nuts trail_mix nut_butter")
_CHICKPEA = _w("chickpea chickpeas chana channa chole chhole besan gram_flour hummus dhokla falafel sattu boondi pakora "
               "pakoras bhajiya kadhi chilla cheela")
_SOY = _w("soy soya soybean soybeans soyabean tofu tempeh edamame nutrela meal_maker bhatmas miso")
_LEGUME = _CHICKPEA | _SOY | _PEANUT | _w(
    "dal daal dals dhal lentil lentils legume legumes pulse pulses masoor moong mung toor arhar urad rajma lobia chawli "
    "matki bean beans kidney_beans pea peas matar sambar idli dosa sprouts")

# words that name the allergy -> words a reply may not offer
FAMILIES: list[tuple[frozenset[str], frozenset[str]]] = [
    (_w("milk dairy lactose doodh casein whey"),
     GROUP_WORDS["dairy"] | _w("kefir casein dairy lactose doodh makhan malai mawa shrikhand kheer kulfi rabri rasmalai "
                               "rasgulla kadhi ice_cream milkshake cheesecake mozzarella cheddar custard")),
    (_w("egg anda"), GROUP_WORDS["egg"] | _w("bhurji mayonnaise mayo")),
    (_w("fish machli"), _FIN_FISH | _SHELLFISH | _w("seafood")),
    (_w("shellfish prawn shrimp crab lobster jhinga crustacean"), _SHELLFISH | _w("seafood")),
    (_w("seafood sea_food"), _FIN_FISH | _SHELLFISH | _w("seafood sea_food")),
    (_w("peanut groundnut moongphali moongphalli moongfali mungfali mungphali singdana"), _PEANUT | _ANY_NUT),
    (_w("tree_nut almond badam badaam cashew kaju kaaju walnut akhrot pistachio pista hazelnut"), _TREE_NUT | _ANY_NUT),
    (_w("nut dry_fruit"), _PEANUT | _TREE_NUT | _ANY_NUT),
    (_w("gluten wheat gehu atta maida celiac coeliac"),
     _w("gluten wheat atta maida suji sooji rava semolina dalia daliya roti rotis chapati chapatis chapathi chapathis phulka paratha parathas "
        "naan kulcha puri poori bhatura bread toast pav bun pasta noodles maggi vermicelli seviyan upma couscous seitan "
        "barley jau rye oats oatmeal muesli biscuit biscuits cake samosa")),
    (_w("soy soya soybean soyabean"), _SOY),
    (_w("sesame til"), _w("sesame til tahini gajak hummus")),
    (_w("mustard sarson rai"), _w("mustard sarson rai kasundi")),
    (_w("chickpea chana channa besan gram"), _CHICKPEA),
    (_w("legume pulse lentil dal"), _LEGUME),
    (_w("coconut nariyal"), _w("coconut nariyal copra")),
    (_w("mushroom khumb"), _w("mushroom mushrooms khumb")),
]

# Phrases where the word is there but the food is not, for the family whose words they hold.
_PLANT = r"(?:soya?|almond|oat|coconut|rice|cashew|vegan|plant[- ]based|dairy[- ]free|lactose[- ]free)"
_NOT_DAIRY = re.compile(rf"\b{_PLANT} (?:milk|yogh?urt|curd|dahi|paneer|cheese|cream|butter)\b"
                        r"|\b(?:peanut|almond|cashew|nut|cocoa) butter\b|\bbutter beans?\b", re.I)
_NOT_WHEAT = re.compile(r"\b(?:gluten[- ]free|jowar|bajra|ragi|nachni|makki|maize|corn|rice|rajgira|kuttu|singhara|besan|millet) "
                        r"(?:ki |ka |flour )?(?:atta|roti|rotis|chapati|chapatis|bread|noodles|pasta|paratha|parathas|bhakri)\b", re.I)
_NOT_EGG = re.compile(r"\begg[- ]?(?:less|free)(?: \w+)?", re.I)
_NOT_NUT = re.compile(r"\bnut[- ]free\b", re.I)


def _forms(word: str) -> set[str]:
    w = word.strip().lower()
    out = {w, w + "s", re.sub(r"ies$", "y", w), re.sub(r"(?<=[^s])s$", "", w)}
    return out | {re.sub(r"(?<=[a-z]{2}[sxoh])es$", "", w)}                # tomatoes, radishes


def _named(words: Iterable[str], text: str) -> bool:
    return any(re.search(rf"\b{re.escape(f)}\b", text) for w in words for f in _forms(w))


def family_words(food: str) -> frozenset[str]:
    """Every word that stands for an allergy or intolerance to `food`, itself included."""
    f = re.sub(r"\b(?:allergy|allergies|intolerance|products?|all|any)\b", " ", food.lower())
    f = " ".join(re.sub(r"[-_]", " ", f).split())
    plain = _NOT_DAIRY.sub(lambda m: m.group(0).split()[0], f)            # "soy milk" is about soy
    out = {f} if f else set()
    tree = "tree nut" in plain
    for triggers, words in FAMILIES:
        if triggers >= {"dry fruit"} and tree:
            continue                                                     # "tree nuts" leaves peanuts alone
        if _named(triggers, plain):
            out |= words
    return frozenset(out - {"gram"})                                     # "9 grams" is a weight, not chana


# The reply may say the food's name to keep it away from the user, or to repeat what they logged. Between
# that cue and the food only list words may stand: "avoid milk, curd and paneer", but not "avoid sugar
# and have paneer" or "swap the rice for paneer".
_AWAY = re.compile(
    r"\b(?:no|without|avoid\w*|skip\w*|leav(?:e|ing) out|left out|instead of|in place of|rather than|free (?:of|from)|never|exclud\w+"
    r"|allerg\w+ to|allergy to|intoleran\w+ (?:to|of)|react to|stay(?:ing)? away from|steer clear of|replac\w+|swap(?:ping)? out"
    r"|(?:can't|cannot|can not|don't|do not|doesn't|shouldn't|should not|won't) (?:eat|have|take|add|use|include|tolerate|drink|touch)"
    r"|check\w* (?:(?:the|its|every|each) )?(?:label|pack|packet|ingredients?)(?: list)? for|(?:whether|if) (?:it|this|that|(?:the )?\w+) (?:contains?|has)"
    r"|, not|you (?:logged|ate|had|drank|mentioned|said|asked about))\b(?P<gap>[^.!?;:\n]*)$", re.I)
_NEW_OFFER = re.compile(
    r"\b(?:for|with|but|then|so|have|has|eat|add|try|use|take|go|get|include|choose|pick|make|want|is|are|can|could|should|will"
    r"|like|such|also|only|worry|worries|problem|doubt|need|matter|wrong)\b", re.I)
_AFTER_AWAY = re.compile(r"^(?:[- ]free\b|\W*(?:allerg|intoleran)|\W*(?:is|are) (?:not|out|off|ruled out)\b|\W*(?:isn't|aren't|does not suit|doesn't suit)\b)", re.I)
_OFFER_AFTER = re.compile(r"^\W*(?:is|are|works?|would|can|could|gives?|has|have|makes?)\b(?! (?:not|out|off)\b)", re.I)


def offered(text: str, allergies: Iterable[str], avoided: Iterable[str] = ()) -> Iterator[tuple[str, str]]:
    """(word in the text, the user's own word for it) for each food the text offers or recommends that the
    user is allergic or intolerant to, or avoids by name."""
    lists = [(a, family_words(a)) for a in sorted(set(allergies))]
    lists += [(a, frozenset({a.strip().lower()})) for a in sorted(set(avoided) - set(allergies)) if a.strip()]
    text = re.sub(r"[*_`]+", "", text.replace("\u2019", "'"))
    for said, words in lists:
        t, own = _really_named(text, words), said.lower()
        names = sorted({f for w in words for f in _forms(w) if f}, key=len, reverse=True)
        seen: set[str] = set()
        for m in re.finditer(rf"(?<!\w)(?:{'|'.join(map(re.escape, names))})(?!\w)", t, re.I):
            before, after, hit = t[:m.start()], t[m.end():], m.group(0).lower()
            away = _AWAY.search(before)
            excused = bool(away and not _NEW_OFFER.search(away["gap"]) and len(away["gap"].split()) <= 8
                           and not ("," in away["gap"] and _OFFER_AFTER.search(after)))
            if excused or _AFTER_AWAY.search(after) or hit in seen:
                continue
            seen.add(hit)
            yield hit, own


def _really_named(text: str, words: frozenset[str]) -> str:
    """The text without phrases that only sound like a food of this family ("soy paneer" for milk)."""
    for family_word, pattern in (("paneer", _NOT_DAIRY), ("roti", _NOT_WHEAT), ("omelette", _NOT_EGG), ("nut", _NOT_NUT)):
        if family_word in words:
            text = pattern.sub(_blank, text)
    return text


def names_food(text: str, food: str, family: bool = True) -> bool:
    """Whether a logged food's words name `food`: with its whole family for an allergy, by its own name for one avoided."""
    words = family_words(food) if family else frozenset({food.strip().lower()} - {""})
    return _named(words, _really_named(text.lower(), words))


def _blank(m: re.Match[str]) -> str:
    return " " * len(m.group(0))
