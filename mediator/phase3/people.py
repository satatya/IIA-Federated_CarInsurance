"""
People, and how each agency writes the same person down.

A Person is the truth: one human with one name, date of birth, phone and
address. No agency stores that truth. The RTO copies the name exactly from
the sale papers and writes a formal address; the insurer's call centre types
an abbreviated address and a phone number with a country code; the police
write the name as the complainant spells it aloud, record an age rather than a
date of birth, and describe the house by a landmark. Matching those three
records back to one person is the entity-matching task of Phase 3.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Optional

from . import lexicon as L

try:                                    # Faker's name lists, only to guess a gender
    from faker.providers.person.en_IN import Provider as _FakerIN
    _FAKER_MALE = set(_FakerIN.first_names_male)
    _FAKER_FEMALE = set(_FakerIN.first_names_female)
except Exception:                       # noqa: BLE001
    _FAKER_MALE, _FAKER_FEMALE = set(), set()

_MALE = set(L.FIRST_MALE) | _FAKER_MALE
_FEMALE = set(L.FIRST_FEMALE) | _FAKER_FEMALE


@dataclass
class Person:
    pid: str
    name: str
    gender: str                       # "M" or "F"
    relation: str                     # "S/O", "D/O" or "W/O"
    relative: str                     # father's or husband's name
    dob: date
    mobile: str
    email: str
    addr: Dict[str, str] = field(default_factory=dict)
    alt_mobile: Optional[str] = None  # a second number some agencies hold instead

    @property
    def city(self) -> str:
        return self.addr["city"]

    def age_on(self, when: date) -> int:
        years = when.year - self.dob.year
        if (when.month, when.day) < (self.dob.month, self.dob.day):
            years -= 1
        return years


def guess_gender(rng: random.Random, name: str) -> str:
    """From the name lists, else from the ending. Draws no random number, so the
    rest of the generated data does not depend on which names a list holds."""
    first = name.split()[0]
    if first in _MALE and first not in _FEMALE:
        return "M"
    if first in _FEMALE and first not in _MALE:
        return "F"
    return "F" if first.lower().endswith(("a", "i", "ee", "ika", "ita")) else "M"


def _mobile(rng: random.Random) -> str:
    return str(rng.choice("6789")) + "".join(str(rng.randint(0, 9)) for _ in range(9))


def _email(rng: random.Random, name: str, dob: date) -> str:
    parts = [re.sub(r"[^a-z]", "", p.lower()) for p in name.split()]
    parts = [p for p in parts if p] or ["user"]
    style = rng.choice(["{f}.{l}{yy}", "{f}{l}", "{f}_{l}{n}", "{fi}{l}{yy}", "{l}.{f}"])
    local = style.format(f=parts[0], l=parts[-1], fi=parts[0][0], yy=f"{dob.year % 100:02d}",
                         n=rng.randint(1, 99))
    domain = rng.choice(["examplemail.in", "postbox.example", "inbox.example.in", "mail.example.com"])
    return f"{local}@{domain}"


def make_address(rng: random.Random, city: str, locality: Optional[str] = None) -> Dict[str, str]:
    locs = L.LOCALITIES[city]
    loc = L.locality_entry(city, locality) if locality else None
    loc = loc or rng.choice(locs)
    name, pin, _zone, landmarks, roads = loc
    if rng.random() < 0.35:
        addr = {"kind": "Flat", "house": str(rng.choice([101, 102, 203, 204, 305, 402, 503, 604, 1102])),
                "block": rng.choice(["A", "B", "C", "D", "T2", "T4"]),
                "society": rng.choice(L.SOCIETIES)}
    else:
        addr = {"kind": "House", "house": str(rng.randint(1, 999)),
                "block": rng.choice(L.BLOCK_LETTERS), "society": ""}
    addr.update({"locality": name, "city": city, "state": L.CITY_STATE[city], "pin": pin,
                 "landmark": rng.choice(landmarks), "road": rng.choice(roads)})
    return addr


def make_person(rng: random.Random, pid: str, city: str, *, name: Optional[str] = None,
                gender: Optional[str] = None, born_before: Optional[date] = None,
                born_after: Optional[date] = None, locality: Optional[str] = None) -> Person:
    if name is None:
        gender = gender or rng.choice("MF")
        first = rng.choice(L.FIRST_MALE if gender == "M" else L.FIRST_FEMALE)
        name = f"{first} {rng.choice(L.SURNAMES)}"
    gender = gender or guess_gender(rng, name)
    surname = name.split()[-1]
    married = gender == "F" and rng.random() < 0.55
    relation = "W/O" if married else ("S/O" if gender == "M" else "D/O")
    relative = f"{rng.choice(L.FIRST_MALE)} {surname}"
    hi = born_before or date(2004, 1, 1)
    lo = born_after or date(1950, 1, 1)
    if lo >= hi:
        lo = hi - timedelta(days=3650)
    dob = lo + timedelta(days=rng.randint(0, (hi - lo).days))
    p = Person(pid=pid, name=name, gender=gender, relation=relation, relative=relative, dob=dob,
               mobile=_mobile(rng), email=_email(rng, name, dob), addr=make_address(rng, city, locality))
    if rng.random() < 0.15:
        p.alt_mobile = _mobile(rng)
    return p


# ----------------------------------------------------------------------
# How each agency writes a name
# ----------------------------------------------------------------------
def spelling_variant(rng: random.Random, name: str) -> str:
    """A transliteration a different clerk would produce, or the name unchanged."""
    tokens = name.split()
    pairs = list(L.NAME_SPELLINGS)
    rng.shuffle(pairs)
    for a, b in pairs:
        for x, y in ((a, b), (b, a)):
            if x in tokens:
                return " ".join(y if t == x else t for t in tokens)
    rules = [("aa", "a"), ("ee", "i"), ("oo", "u"), ("v", "w"), ("sh", "s"), ("th", "t"),
             ("ph", "f"), ("ksh", "x"), ("y", "i")]
    rng.shuffle(rules)
    for a, b in rules:
        for i, t in enumerate(tokens):
            idx = t.lower().find(a, 1)
            if idx > 0:
                tokens[i] = t[:idx] + b + t[idx + len(a):]
                return " ".join(tokens)
    return name


def police_name(rng: random.Random, name: str) -> str:
    """As a complainant spells it aloud to the duty officer."""
    r = rng.random()
    if r < 0.35:
        return spelling_variant(rng, name)
    if r < 0.45:
        return name.upper()
    return name


# ----------------------------------------------------------------------
# How each agency writes an address
# ----------------------------------------------------------------------
def _locality_words(rng: random.Random, locality: str, abbreviate: bool) -> str:
    words = locality.split()
    out = []
    for w in words:
        if w in L.ROMAN and abbreviate and rng.random() < 0.7:
            out.append(rng.choice(["-" + L.ROMAN[w], L.ROMAN[w]]))
            continue
        variants = dict(L.ABBREVIATIONS).get(w)
        if abbreviate and variants and rng.random() < 0.6:
            out.append(rng.choice(variants))
        else:
            out.append(w)
    text = " ".join(out).replace(" -", "-")
    return text


def rto_address(a: Dict[str, str]) -> str:
    """Formal, complete and consistently punctuated, from the sale papers."""
    if a["kind"] == "Flat":
        head = f"Flat {a['house']}, Tower {a['block']}, {a['society']}"
    else:
        head = f"H.No. {a['house']}, Block {a['block']}"
    return f"{head}, {a['locality']}, {a['city']}, {a['state']} - {a['pin']}"


def insurer_address(rng: random.Random, a: Dict[str, str]) -> str:
    """Typed fast by a call-centre agent: abbreviations, aliases, stray PIN."""
    house = a["house"]
    if a["kind"] == "Flat":
        soc = a["society"]
        for word, variants in L.ABBREVIATIONS:
            if word in soc and rng.random() < 0.7:
                soc = soc.replace(word, rng.choice(variants))
        head = rng.choice([f"{house}/{a['block']} {soc}", f"Flt {house}, {a['block']}, {soc}",
                           f"{a['block']}-{house} {soc}"])
    else:
        head = rng.choice([f"{house}, {a['block']} Blk", f"{a['block']}-{house}", f"#{house} {a['block']} Block",
                           f"H No {house} Blk {a['block']}"])
    loc = _locality_words(rng, a["locality"], abbreviate=True)
    city = a["city"]
    if city in L.CITY_ALIASES and rng.random() < 0.5:
        city = rng.choice(L.CITY_ALIASES[city])
    pin = a["pin"]
    tail = rng.choice([f"{city} {pin}", f"{city}-{pin}", f"{city}", f"{city} - {pin}"])
    text = f"{head} {loc} {tail}" if rng.random() < 0.5 else f"{head}, {loc}, {tail}"
    return text.upper() if rng.random() < 0.25 else text


def police_address(rng: random.Random, a: Dict[str, str]) -> str:
    """Written by the duty officer: 'R/o', a landmark, usually no PIN."""
    if a["kind"] == "Flat":
        head = f"Flat No. {a['house']}, {a['society']}"
    else:
        head = rng.choice([f"H. No. {a['house']}, {a['block']}-Block", f"House No. {a['house']}, Block {a['block']}",
                           f"H.No.{a['house']}/{a['block']}"])
    near = rng.choice(["near", "Near", "nr.", "opp.", "behind"])
    loc = _locality_words(rng, a["locality"], abbreviate=rng.random() < 0.3)
    city = "Delhi" if a["city"] == "New Delhi" else a["city"]
    if rng.random() < 0.2 and a["city"] in L.CITY_ALIASES:
        city = rng.choice(L.CITY_ALIASES[a["city"]])
    text = f"R/o {head}, {near} {a['landmark']}, {loc}, {city}"
    if rng.random() < 0.2:
        text += f" - {a['pin']}"
    return text


# ----------------------------------------------------------------------
# Phones, dates of birth
# ----------------------------------------------------------------------
def insurer_phone(rng: random.Random, mobile: str) -> str:
    return rng.choice([f"+91-{mobile[:5]} {mobile[5:]}", f"+91{mobile}", f"0{mobile}",
                       f"{mobile[:5]}-{mobile[5:]}", mobile])


def police_phone(rng: random.Random, mobile: str) -> str:
    return rng.choice([mobile, mobile, f"{mobile[:5]}-{mobile[5:]}", f"Mob. {mobile}"])


def normalise_phone(text) -> Optional[str]:
    """The last ten digits of an Indian mobile number, or None."""
    if not text:
        return None
    digits = re.sub(r"\D", "", str(text))
    if len(digits) < 10:
        return None
    digits = digits[-10:]
    return digits if digits[0] in "6789" else None


def insurer_dob(rng: random.Random, dob: date) -> Optional[date]:
    r = rng.random()
    if r < 0.05:
        return None
    if r < 0.09 and dob.day <= 12 and dob.day != dob.month:
        return date(dob.year, dob.day, dob.month)       # day and month typed the wrong way round
    return dob
