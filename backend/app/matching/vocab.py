"""Spoken-token vocabulary for alphanumeric identifiers.

Everything in this module is *data*, deliberately separated from the parsing
logic in :mod:`app.matching.normalize` so it can be reviewed, extended and
tested on its own.

Weights are probabilities over what the speaker actually meant, given that we
know the utterance is an 8-character roll number.  They are intentionally not
0/1: ``"oh"`` really is ambiguous between the digit ``0`` and the letter ``O``,
and pretending otherwise is how attendance tools mark the wrong student.
"""

from __future__ import annotations

from typing import Dict, Mapping

# --------------------------------------------------------------------------
# Unambiguous digit words
# --------------------------------------------------------------------------
DIGIT_WORDS: Dict[str, str] = {
    "zero": "0", "nought": "0", "naught": "0", "zeroes": "0", "zeros": "0",
    "one": "1", "won": "1", "wun": "1",
    "two": "2", "too": "2", "tu": "2", "twoo": "2",
    "three": "3", "tree": "3", "thre": "3", "threee": "3",
    "four": "4", "fore": "4", "foure": "4",
    "five": "5", "fife": "5", "fiv": "5",
    "six": "6", "sicks": "6", "sics": "6", "sex": "6",
    "seven": "7", "sevin": "7", "sevan": "7",
    "eight": "8", "ait": "8", "aight": "8",
    "nine": "9", "niner": "9", "nein": "9", "nyne": "9",
}

# Words that are digits in this domain but ordinary English elsewhere.  Kept
# separate so the parser can require numeric context before trusting them.
CONTEXTUAL_DIGIT_WORDS: Dict[str, str] = {
    "to": "2",
    "for": "4",
    "ate": "8",
    "wan": "1",
}

# --------------------------------------------------------------------------
# Number phrases -- ASR very often renders "two five" as "twenty five"
# --------------------------------------------------------------------------
TEEN_WORDS: Dict[str, str] = {
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19",
}

TENS_WORDS: Dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

UNIT_WORDS: Dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9,
}

MULTIPLIER_WORDS = {"double": 2, "triple": 3, "treble": 3}

# --------------------------------------------------------------------------
# Letter names, as an ASR is likely to transcribe them
# --------------------------------------------------------------------------
LETTER_WORDS: Dict[str, str] = {
    "ay": "A", "eh": "A", "ei": "A", "aye": "A",
    "bee": "B", "be": "B", "bea": "B",
    "see": "C", "sea": "C", "cee": "C", "si": "C",
    "dee": "D", "de": "D", "di": "D",
    "ee": "E", "eee": "E",
    "ef": "F", "eff": "F", "eph": "F",
    "gee": "G", "jee": "G", "ghee": "G",
    "aitch": "H", "aych": "H", "haitch": "H", "aitches": "H",
    "eye": "I", "ai": "I",
    "jay": "J", "jai": "J", "jae": "J",
    "kay": "K", "kai": "K", "cay": "K",
    "el": "L", "ell": "L", "elle": "L",
    "em": "M", "emm": "M", "aim": "M",
    "en": "N", "enn": "N", "ehn": "N",
    "owe": "O",
    "pee": "P", "pea": "P", "pe": "P",
    "cue": "Q", "queue": "Q", "kyu": "Q", "kew": "Q",
    "ar": "R", "arr": "R", "are": "R",
    "ess": "S", "es": "S", "esse": "S",
    "tee": "T", "tea": "T", "ti": "T",
    "you": "U", "yu": "U", "ewe": "U", "yoo": "U",
    "vee": "V", "ve": "V", "vi": "V",
    "ex": "X", "ecks": "X", "eks": "X",
    "why": "Y", "wye": "Y", "wy": "Y",
    "zee": "Z", "zed": "Z", "zi": "Z", "zeh": "Z",
    "dub": "W", "dubya": "W", "doubleu": "W", "doubleyou": "W",
}

#: NATO / ICAO phonetic alphabet -- unambiguous and worth supporting because a
#: user who has been misheard once will instinctively reach for it.
NATO_WORDS: Dict[str, str] = {
    "alpha": "A", "alfa": "A",
    "bravo": "B",
    "charlie": "C", "charly": "C",
    "delta": "D",
    "echo": "E",
    "foxtrot": "F", "fox": "F",
    "golf": "G",
    "hotel": "H",
    "india": "I", "indigo": "I",
    "juliet": "J", "juliett": "J", "julliet": "J",
    "kilo": "K",
    "lima": "L",
    "mike": "M",
    "november": "N",
    "oscar": "O",
    "papa": "P",
    "quebec": "Q",
    "romeo": "R",
    "sierra": "S",
    "tango": "T",
    "uniform": "U",
    "victor": "V",
    "whiskey": "W", "whisky": "W",
    "xray": "X", "x-ray": "X",
    "yankee": "Y",
    "zulu": "Z",
}

#: Genuinely ambiguous tokens.  The parser keeps both readings alive and lets
#: the roster decide.
AMBIGUOUS_WORDS: Dict[str, Mapping[str, float]] = {
    "oh": {"0": 0.62, "O": 0.38},
    "o": {"O": 0.55, "0": 0.45},
    "eight": {"8": 0.93, "A": 0.07},
    "ate": {"8": 0.88, "A": 0.12},
    "a": {"A": 0.90, "8": 0.10},
    "i": {"I": 0.80, "1": 0.20},
    "eye": {"I": 0.85, "1": 0.15},
    "why": {"Y": 0.94, "1": 0.06},
    "in": {"N": 0.70, "1": 0.30},
    "and": {"N": 0.55, "&": 0.0},
}

#: Conversational filler an ASR happily inserts between roll numbers.  Dropping
#: these is safe because none of them is a plausible spelled letter.
STOPWORDS = {
    "the", "and", "is", "it", "its", "um", "uh", "erm", "hmm", "hm", "mhm",
    "okay", "ok", "next", "please", "yes", "yeah", "yep", "no", "nope",
    "roll", "rollno", "number", "student", "sir", "madam", "maam", "mam",
    "right", "then", "this", "that", "now", "so", "here", "present", "absent",
    "attendance", "class", "of", "on", "at", "we", "me", "my", "your",
    "thank", "thanks", "hello", "hi", "well", "just", "like", "got",
    "number.", "point", "dot", "dash", "hyphen", "space", "slash",
}

#: Words that mean "scratch that" -- the recognition service treats an
#: utterance containing one of these as an explicit cancellation.
CANCEL_WORDS = {"cancel", "scratch", "ignore", "undo", "delete", "nevermind"}

#: Rhyme classes drive the phonetic fallback in the confusion model.  Two
#: characters in the same class sound alike when *spelled aloud*, which is a
#: different (and more useful) notion than general phonetic similarity.
RHYME_CLASSES = [
    set("BCDEGPTVZ3"),   # the /iː/ family: bee, cee, dee, ee, gee, pee, tee...
    set("AJK8"),         # the /eɪ/ family: ay, jay, kay, eight
    set("FLMNSX"),       # the /ɛ/ family: ef, el, em, en, ess, ex
    set("QU2W"),         # the /uː/ family: cue, you, two, double-u
    set("IY5"),          # the /aɪ/ family: eye, why, five
    set("O04"),          # oh, zero, four
    set("19"),           # one, nine -- weak but real
    set("67"),           # six, seven -- sibilant onset
]
