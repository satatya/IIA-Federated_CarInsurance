"""
Vehicle catalog: makes, models, body types, colours, and how a roadside
camera's vehicle classifier tends to get them wrong.

Pure data and simple lookups. The similarity logic that uses it lives in
matching/context.py.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# (make, model, body type, trims, siblings a camera may confuse it with)
MODELS: List[Tuple[str, str, str, Tuple[str, ...], Tuple[str, ...]]] = [
    ("Maruti Suzuki", "Swift", "Hatchback", ("LXI", "VXI", "ZXI"), ("Dzire", "Baleno")),
    ("Maruti Suzuki", "Baleno", "Hatchback", ("Sigma", "Delta", "Zeta", "Alpha"), ("Glanza", "Swift")),
    ("Maruti Suzuki", "Dzire", "Sedan", ("LXI", "VXI", "ZXI"), ("Swift", "Amaze")),
    ("Maruti Suzuki", "WagonR", "Hatchback", ("LXI", "VXI"), ("Alto K10", "Tiago")),
    ("Maruti Suzuki", "Alto K10", "Hatchback", ("STD", "LXI", "VXI"), ("WagonR",)),
    ("Maruti Suzuki", "Brezza", "SUV", ("LXI", "VXI", "ZXI"), ("Venue", "Nexon")),
    ("Maruti Suzuki", "Ertiga", "SUV", ("VXI", "ZXI"), ("Innova Crysta",)),
    ("Hyundai", "Grand i10 Nios", "Hatchback", ("Era", "Magna", "Sportz"), ("i20",)),
    ("Hyundai", "i20", "Hatchback", ("Magna", "Sportz", "Asta"), ("Grand i10 Nios", "Baleno")),
    ("Hyundai", "Verna", "Sedan", ("S", "SX", "SX(O)"), ("City",)),
    ("Hyundai", "Creta", "SUV", ("E", "S", "SX"), ("Seltos",)),
    ("Hyundai", "Venue", "SUV", ("E", "S", "SX"), ("Sonet", "Brezza")),
    ("Tata", "Tiago", "Hatchback", ("XE", "XM", "XZ"), ("Tigor", "WagonR")),
    ("Tata", "Tigor", "Sedan", ("XE", "XM", "XZ"), ("Tiago",)),
    ("Tata", "Altroz", "Hatchback", ("XE", "XM", "XZ"), ("i20",)),
    ("Tata", "Nexon", "SUV", ("Smart", "Pure", "Creative"), ("Brezza", "Punch")),
    ("Tata", "Punch", "SUV", ("Pure", "Adventure", "Creative"), ("Nexon",)),
    ("Tata", "Harrier", "SUV", ("Smart", "Pure", "Fearless"), ("XUV700",)),
    ("Mahindra", "XUV700", "SUV", ("MX", "AX5", "AX7"), ("Harrier",)),
    ("Mahindra", "Scorpio-N", "SUV", ("Z4", "Z6", "Z8"), ("Bolero",)),
    ("Mahindra", "Thar", "SUV", ("AX", "LX"), ("Scorpio-N",)),
    ("Mahindra", "Bolero", "SUV", ("B4", "B6"), ("Scorpio-N",)),
    ("Honda", "City", "Sedan", ("V", "VX", "ZX"), ("Verna", "Amaze")),
    ("Honda", "Amaze", "Sedan", ("E", "S", "VX"), ("Dzire", "City")),
    ("Toyota", "Innova Crysta", "SUV", ("GX", "VX", "ZX"), ("Ertiga",)),
    ("Toyota", "Fortuner", "SUV", ("4x2", "4x4", "Legender"), ("Innova Crysta",)),
    ("Toyota", "Glanza", "Hatchback", ("E", "S", "G", "V"), ("Baleno",)),
    ("Kia", "Seltos", "SUV", ("HTE", "HTK", "HTX"), ("Creta",)),
    ("Kia", "Sonet", "SUV", ("HTE", "HTK", "GTX"), ("Venue",)),
    ("Hero", "Splendor Plus", "Motorcycle", ("Drum", "i3S"), ("Shine",)),
    ("Honda", "Activa 6G", "Motorcycle", ("STD", "DLX"), ("Jupiter",)),
    ("Honda", "Shine", "Motorcycle", ("Drum", "Disc"), ("Splendor Plus",)),
    ("TVS", "Jupiter", "Motorcycle", ("STD", "ZX"), ("Activa 6G",)),
    ("Bajaj", "Pulsar 150", "Motorcycle", ("Single Disc", "Twin Disc"), ("Classic 350",)),
    ("Royal Enfield", "Classic 350", "Motorcycle", ("Redditch", "Halcyon"), ("Pulsar 150",)),
    ("Tata", "Ace Gold", "Goods carrier", ("Petrol", "Diesel"), ("Bolero Pik-Up",)),
    ("Mahindra", "Bolero Pik-Up", "Goods carrier", ("1.3T", "1.7T"), ("Ace Gold",)),
    ("Ashok Leyland", "Dost", "Goods carrier", ("LS", "Plus"), ("Ace Gold",)),
    ("Tata", "Starbus", "Bus", ("Ultra", "Skool"), ("Viking",)),
    ("Ashok Leyland", "Viking", "Bus", ("City", "Staff"), ("Starbus",)),
    ("Eicher", "Skyline Pro", "Bus", ("3010", "6016"), ("Starbus",)),
]

# How common each body type is in the generated fleet.
BODY_MIX = {"Hatchback": 0.30, "SUV": 0.27, "Sedan": 0.13, "Motorcycle": 0.20,
            "Goods carrier": 0.06, "Bus": 0.04}

MAKE_ALIASES: Dict[str, Tuple[str, ...]] = {
    "Maruti Suzuki": ("MARUTI", "MARUTI SUZUKI", "MARUTI SUZUKI INDIA LTD", "MSIL", "SUZUKI"),
    "Hyundai": ("HYUNDAI", "HYUNDAI MOTOR INDIA", "HMIL"),
    "Tata": ("TATA", "TATA MOTORS", "TATA MOTORS LTD"),
    "Mahindra": ("MAHINDRA", "MAHINDRA & MAHINDRA", "M&M"),
    "Honda": ("HONDA", "HONDA CARS INDIA", "HONDA MOTORCYCLE & SCOOTER", "HMSI"),
    "Toyota": ("TOYOTA", "TOYOTA KIRLOSKAR", "TKM"),
    "Kia": ("KIA", "KIA INDIA", "KIA MOTORS"),
    "Hero": ("HERO", "HERO MOTOCORP"),
    "TVS": ("TVS", "TVS MOTOR"),
    "Bajaj": ("BAJAJ", "BAJAJ AUTO"),
    "Royal Enfield": ("ROYAL ENFIELD", "RE", "ENFIELD"),
    "Ashok Leyland": ("ASHOK LEYLAND", "ALL"),
    "Eicher": ("EICHER", "VE COMMERCIAL VEHICLES"),
}

COLOURS: Dict[str, Tuple[str, ...]] = {
    "WHITE": ("Pearl Arctic White", "Polar White", "Atlas White", "Taffeta White", "Super White"),
    "SILVER": ("Silky Silver", "Typhoon Silver", "Lunar Silver", "Sleek Silver"),
    "GREY": ("Magma Grey", "Titan Grey", "Granite Grey", "Daytona Grey"),
    "BLACK": ("Midnight Black", "Phantom Black", "Abyss Black", "Napoli Black"),
    "RED": ("Fire Red", "Solid Fire Red", "Flame Red", "Radiant Red"),
    "BLUE": ("Nexa Blue", "Starry Night Blue", "Arizona Blue", "Midnight Blue"),
    "BROWN": ("Autumn Brown", "Golden Brown", "Nutmeg Brown"),
    "ORANGE": ("Autumn Orange", "Lucent Orange"),
    "YELLOW": ("School Bus Yellow", "Sunburst Yellow"),
}

COLOUR_MIX = {"WHITE": 0.34, "SILVER": 0.15, "GREY": 0.15, "BLACK": 0.12, "RED": 0.09,
              "BLUE": 0.08, "BROWN": 0.03, "ORANGE": 0.02, "YELLOW": 0.02}

# P(camera reports column | true colour is row). Rows sum to 1 with "UNKNOWN".
CAMERA_COLOUR_CONFUSION: Dict[str, Dict[str, float]] = {
    "WHITE": {"WHITE": 0.86, "SILVER": 0.09, "GREY": 0.02, "UNKNOWN": 0.03},
    "SILVER": {"SILVER": 0.78, "WHITE": 0.07, "GREY": 0.12, "UNKNOWN": 0.03},
    "GREY": {"GREY": 0.78, "SILVER": 0.09, "BLACK": 0.10, "UNKNOWN": 0.03},
    "BLACK": {"BLACK": 0.86, "GREY": 0.08, "BLUE": 0.03, "UNKNOWN": 0.03},
    "RED": {"RED": 0.86, "ORANGE": 0.05, "BROWN": 0.06, "UNKNOWN": 0.03},
    "BLUE": {"BLUE": 0.84, "BLACK": 0.07, "GREY": 0.06, "UNKNOWN": 0.03},
    "BROWN": {"BROWN": 0.78, "RED": 0.08, "BLACK": 0.06, "ORANGE": 0.05, "UNKNOWN": 0.03},
    "ORANGE": {"ORANGE": 0.80, "RED": 0.10, "YELLOW": 0.07, "UNKNOWN": 0.03},
    "YELLOW": {"YELLOW": 0.85, "ORANGE": 0.10, "WHITE": 0.02, "UNKNOWN": 0.03},
}

# How the camera's make/model classifier errs.
CAMERA_MODEL_ERRORS = {"correct": 0.76, "sibling": 0.12, "same_make": 0.04,
                       "other_make": 0.03, "unknown": 0.05}
CAMERA_TYPE_ACCURACY = 0.93

_BY_MODEL = {m[1].upper(): m for m in MODELS}
_NORM = re.compile(r"[^A-Z0-9 ]+")


def _clean(text: str) -> str:
    return " ".join(_NORM.sub(" ", str(text).upper().replace("&", " & ")).split())


def model_entry(model: str):
    return _BY_MODEL.get(str(model or "").upper())


def models_of(make: str) -> List[str]:
    return [m[1] for m in MODELS if m[0] == make]


def canonical_make(text) -> Optional[str]:
    """Map any make spelling to its canonical name, or None."""
    if not text:
        return None
    t = _clean(text)
    best, best_len = None, 0
    for make, aliases in MAKE_ALIASES.items():
        for a in (make.upper(),) + aliases:
            a = _clean(a)
            if (t == a or t.startswith(a + " ") or f" {a} " in f" {t} ") and len(a) > best_len:
                best, best_len = make, len(a)
    return best


def colour_family(text) -> Optional[str]:
    """Paint name or plain colour word -> colour family, or None."""
    if not text:
        return None
    t = _clean(text)
    if t in COLOURS:
        return t
    for fam, paints in COLOURS.items():
        if t in (_clean(p) for p in paints):
            return fam
    words = t.split()
    for fam in COLOURS:
        if fam in words:
            return fam
    synonyms = {"GRAY": "GREY", "MAROON": "RED", "BEIGE": "BROWN", "GOLD": "BROWN",
                "OFFWHITE": "WHITE", "CREAM": "WHITE", "NAVY": "BLUE", "CHARCOAL": "GREY"}
    for w in words:
        if w in synonyms:
            return synonyms[w]
    return None
