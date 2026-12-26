"""What a user's own GAIA can look like, and the limits on its name.

The one list of skins and accessories: the API accepts them, the user_mascots checks admit them,
and the web draws them from its generated copy of these types. Adding one takes its art in the
web's look catalog and a migration that widens its check.
"""

from enum import StrEnum
from typing import Final

MASCOT_NAME_MAX_LENGTH: Final = 24
#: What an unrenamed GAIA is called.
MASCOT_DEFAULT_NAME: Final = "GAIA"


class MascotSkin(StrEnum):
    """The shell GAIA wears."""

    GAIA = "gaia"
    SNOW = "snow"
    GRAPHITE = "graphite"
    BLACK_GOLD = "black-gold"
    VIOLET = "violet"
    CORAL = "coral"
    SUNSHINE = "sunshine"
    MINT = "mint"
    ROSE = "rose"
    TITANIUM = "titanium"
    BURGUNDY = "burgundy"
    LIME = "lime"
    SAGE = "sage"
    EMERALD = "emerald"
    MIDNIGHT = "midnight"
    ULTRAVIOLET = "ultraviolet"
    LAVENDER = "lavender"
    CHERRY = "cherry"
    TEAL = "teal"
    SKY = "sky"
    ORCHID = "orchid"
    BUBBLEGUM = "bubblegum"
    SUN = "sun"
    MERCURY = "mercury"
    VENUS = "venus"
    EARTH = "earth"
    MOON = "moon"
    MARS = "mars"
    JUPITER = "jupiter"
    SATURN = "saturn"
    URANUS = "uranus"
    NEPTUNE = "neptune"
    EVENT_HORIZON = "event-horizon"
    NEBULA = "nebula"
    MAGMA = "magma"
    AGATE = "agate"
    DRAGON_SCALE = "dragon-scale"
    SAMURAI = "samurai"
    DEEP_SEA = "deep-sea"
    NEON_CITY = "neon-city"
    THERMAL = "thermal"
    STEALTH = "stealth"
    RACE_DAY = "race-day"
    ASTRONAUT = "astronaut"
    COMIC_PRINT = "comic-print"
    GUILLOCHE = "guilloche"
    DUNES = "dunes"
    KINTSUGI = "kintsugi"
    PORCELAIN = "porcelain"
    KOI_POND = "koi-pond"
    AURORA = "aurora"
    GOLDEN_HOUR = "golden-hour"
    GREAT_WAVE = "great-wave"
    CLEAR_SHELL = "clear-shell"
    DISCO = "disco"
    PEARL = "pearl"
    TERRAZZO = "terrazzo"
    CONTOUR_MAP = "contour-map"
    KNIT = "knit"
    STAINED_GLASS = "stained-glass"
    CHROME = "chrome"
    MOSS_GARDEN = "moss-garden"
    BLUEPRINT = "blueprint"


class MascotHeadwear(StrEnum):
    """What sits on its head."""

    FISHERMAN_BEANIE = "fisherman-beanie"
    BUCKET_HAT = "bucket-hat"
    DAD_CAP = "dad-cap"
    EXPERIENCE_CAP = "experience-cap"
    BERET = "beret"
    STRAW_HAT = "straw-hat"
    WESTERN_HAT = "western-hat"
    LAUREL = "laurel"
    CROWN = "crown"
    HOODIE = "hoodie"
    BEAR_HOOD = "bear-hood"
    CAT_HOOD = "cat-hood"
    GRAD_CAP = "grad-cap"
    SANTA = "santa"
    WIZARD = "wizard"
    FLOWER_CROWN = "flower-crown"
    ANTLERS = "antlers"
    PARTY_HAT = "party-hat"
    BOW = "bow"
    FLOWER = "flower"


class MascotEyewear(StrEnum):
    """What sits over its eyes."""

    WIRE_ROUNDS = "wire-rounds"
    THICK_FRAMES = "thick-frames"
    AVIATORS = "aviators"
    CAT_EYE = "cat-eye"
    SLIM_SHADES = "slim-shades"
    HEART_SHADES = "heart-shades"
    SKI_GOGGLES = "ski-goggles"
    CYBER_VISOR = "cyber-visor"
    PIXEL_SHADES = "pixel-shades"
    MONOCLE = "monocle"
    SHADES = "shades"


class MascotEarwear(StrEnum):
    """What sits on its ears."""

    STUDIO_HEADPHONES = "studio-headphones"
    RETRO_FOAM = "retro-foam"
    EARBUDS = "earbuds"
    RAM_HORNS = "ram-horns"
    FOX_EARS = "fox-ears"


class MascotNeckwear(StrEnum):
    """What hangs round its neck."""

    CHUNKY_SCARF = "chunky-scarf"
    BOW_TIE = "bow-tie"
    BANDANA = "bandana"
    PEARLS = "pearls"
    GOLD_CHAIN = "gold-chain"


class MascotCompanion(StrEnum):
    """What it carries on its back or keeps beside it."""

    NAPPING_CAT = "napping-cat"
    MINI_GAIA = "mini-gaia"
    ORIGAMI_CRANE = "origami-crane"
    LITTLE_BIRD = "little-bird"
    BUTTERFLIES = "butterflies"
    KOI_ORBIT = "koi-orbit"
    SATELLITE = "satellite"
    HALO = "halo"
    WINGS = "wings"
    CAPE = "cape"
    KATANA = "katana"
    THRUSTERS = "thrusters"
    FIREFLIES = "fireflies"


class MascotGag(StrEnum):
    """Something silly, worn on top of everything else."""

    TRAFFIC_CONE = "traffic-cone"
    RUBBER_DUCK = "rubber-duck"
    FRIED_EGG = "fried-egg"
    TINFOIL_HAT = "tinfoil-hat"
    COOKING_POT = "cooking-pot"
    PIGEON = "pigeon"
    OCTOPUS = "octopus"
    SILLY_DISGUISE = "silly-disguise"
    SPA_DAY = "spa-day"
    SLEEP_MASK = "sleep-mask"
    SNORKEL = "snorkel"
    THREE_D_GLASSES = "3d-glasses"
    GOOGLY_EYES = "googly-eyes"
    CONE_OF_SHAME = "cone-of-shame"
    FLAMINGO_FLOAT = "flamingo-float"
    TRAVEL_PILLOW = "travel-pillow"
    LOBSTER_BIB = "lobster-bib"
    RAIN_CLOUD = "rain-cloud"
    UFO = "ufo"
    OUT_OF_OFFICE = "out-of-office"
    PRICE_TAG = "price-tag"
    RACCOON = "raccoon"
    STICKY_NOTES = "sticky-notes"
    COFFEE_DRIP = "coffee-drip"
    NAME_BADGE = "name-badge"


class MascotEyeStyle(StrEnum):
    """How its eyes are drawn."""

    SMOOTH = "smooth"
    PIXEL = "pixel"


class MascotEyeColour(StrEnum):
    """What its eyes glow, in place of the colour its skin gives them."""

    WHITE = "white"
    BLUE = "blue"
    GREEN = "green"
    AMBER = "amber"
    RED = "red"
    PINK = "pink"
    VIOLET = "violet"
