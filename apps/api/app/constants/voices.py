"""Curated ElevenLabs voice catalog for voice mode.

GAIA owns the catalog, so the picker lists without an upstream call. The ids are Voice Library
"Infinity" voices: synthesized by id, but the API refuses them on ElevenLabs' free plan.
"""

from typing import TypedDict


class VoiceCatalogEntry(TypedDict):
    """Static catalog row describing one ElevenLabs library voice."""

    voice_id: str
    name: str
    language: str
    accent: str
    country_code: str
    gender: str
    description: str


VOICE_CATALOG: list[VoiceCatalogEntry] = [
    {
        "voice_id": "OZ0L6eISlOejga3XjDFt",
        "name": "Talia",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Female",
        "description": "Warm soft guide",
    },
    {
        "voice_id": "WQP7cQUF5aAS6Axh5yaa",
        "name": "Elara",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Female",
        "description": "Crisp pro narrator",
    },
    {
        "voice_id": "g7LVvkPWALzPxOQbF6OE",
        "name": "Jade",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Female",
        "description": "Upbeat and natural",
    },
    {
        "voice_id": "QtY3JBOUKEB5xzrRfOKc",
        "name": "Maisie",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Female",
        "description": "Friendly casual neighbor",
    },
    {
        "voice_id": "BFd5oBc2DDna33pSi4Gf",
        "name": "Alicia",
        "language": "English",
        "accent": "British",
        "country_code": "GB",
        "gender": "Female",
        "description": "Polished global anchor",
    },
    {
        "voice_id": "22N9cF8z0o7y23njdyaY",
        "name": "Florence",
        "language": "English",
        "accent": "British",
        "country_code": "GB",
        "gender": "Female",
        "description": "Atmospheric storyteller",
    },
    {
        "voice_id": "7QN34D2r3hCNwbOYIeK0",
        "name": "Warren",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Effortless and cool",
    },
    {
        "voice_id": "l7kNoIfnJKPg7779LI2t",
        "name": "Eddie",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Natural and helpful",
    },
    {
        "voice_id": "AaOhDHYJ1XLZk74lXhdE",
        "name": "Caleb",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Trusted guide",
    },
    {
        "voice_id": "8dEUmyPMdDdK91vboYih",
        "name": "Sawyer",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Midnight storyteller",
    },
    {
        "voice_id": "FrS6cKLB1wg4WYgPa9GW",
        "name": "Wyatt",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Seasoned mentor",
    },
    {
        "voice_id": "ktkP7Nsj67dw2zcplQYt",
        "name": "Lawrence",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Bright and informative",
    },
    {
        "voice_id": "gOupLcAkjEnguROwi4oS",
        "name": "Darian",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Warm grounded storyteller",
    },
    {
        "voice_id": "10NkTYmU7tSz3Kkl3Lex",
        "name": "Kaelen",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Male",
        "description": "Amateur warrior",
    },
    {
        "voice_id": "6WwXjDDEMyNmFG95zycZ",
        "name": "Eldrin",
        "language": "English",
        "accent": "British",
        "country_code": "GB",
        "gender": "Male",
        "description": "Crisp British baritone",
    },
    {
        "voice_id": "fnYMz3F5gMEDGMWcH1ex",
        "name": "Finley",
        "language": "English",
        "accent": "British",
        "country_code": "GB",
        "gender": "Male",
        "description": "Articulate anchor",
    },
    {
        "voice_id": "jSuBIjxMKhqIfb0wCK1F",
        "name": "Baxter",
        "language": "English",
        "accent": "Australian",
        "country_code": "AU",
        "gender": "Male",
        "description": "Dry calm Aussie",
    },
    {
        "voice_id": "fs2OqxduwXgp9foh2xjK",
        "name": "Callum",
        "language": "English",
        "accent": "Transatlantic",
        "country_code": "US",
        "gender": "Male",
        "description": "Husky trickster",
    },
    {
        "voice_id": "dvbL7qkNGZY1IqPGZAjM",
        "name": "Elowen",
        "language": "English",
        "accent": "American",
        "country_code": "US",
        "gender": "Neutral",
        "description": "Upbeat modern narrator",
    },
]

VOICE_IDS: frozenset[str] = frozenset(v["voice_id"] for v in VOICE_CATALOG)

# Product default: Jade. Used when a user has never picked a voice:
# embedded in the session token and shown as selected in settings.
DEFAULT_VOICE_ID = "g7LVvkPWALzPxOQbF6OE"

# Users collection field holding the user's chosen ElevenLabs voice id.
SELECTED_VOICE_FIELD = "selected_voice_id"

# Users collection field holding the user's starred voice ids.
STARRED_VOICES_FIELD = "starred_voice_ids"

# Starred out of the box (until the user edits their stars): Eva, Jade, Lucy.
DEFAULT_STARRED_VOICE_IDS: list[str] = [
    "weA4Q36twV5kwSaTEL0Q",  # Eva - Futuristic Robot Helper
    "g7LVvkPWALzPxOQbF6OE",  # Jade
    "lcMyyd2HUfFzxdCaC4Ta",  # Lucy - Fresh & Casual
]

# Maps ElevenLabs accent labels to ISO country codes for the flag column.
# Account voices outside the curated catalog derive their flag from this;
# unmapped accents render without a flag.
ACCENT_TO_COUNTRY: dict[str, str] = {
    "american": "US",
    "british": "GB",
    "english": "GB",
    "australian": "AU",
    "irish": "IE",
    "scottish": "GB",
    "canadian": "CA",
    "swedish": "SE",
    "transatlantic": "US",
    "indian": "IN",
    "nigerian": "NG",
    "south african": "ZA",
    "new zealand": "NZ",
    "german": "DE",
    "french": "FR",
    "spanish": "ES",
    "italian": "IT",
    "japanese": "JP",
    "korean": "KR",
    "chinese": "CN",
    "brazilian": "BR",
    "mexican": "MX",
    "polish": "PL",
    "portuguese": "PT",
    "russian": "RU",
    "turkish": "TR",
    "arabic": "SA",
    "african american": "US",
    "argentine": "AR",
    "bhojpuri": "IN",
    "canary islands": "ES",
    "chilean": "CL",
    "colombian": "CO",
    "dominican": "DO",
    "gyeongsang": "KR",
    "istanbul": "TR",
    "kanto": "JP",
    "omani": "OM",
    "peninsular": "ES",
    "peruvian": "PE",
    "quebec": "CA",
    "received pronunciation": "GB",
    "saudi": "SA",
    "seoul": "KR",
    "swiss": "CH",
    "venezuelan": "VE",
    "welsh": "GB",
}

# ElevenLabs API endpoints and request tuning for resolving preview samples.
# Library voices are synthesized by id directly — no add-to-account endpoint.
ELEVENLABS_VOICES_URL = "https://api.elevenlabs.io/v1/voices"
ELEVENLABS_SHARED_VOICES_URL = "https://api.elevenlabs.io/v1/shared-voices"
ELEVENLABS_REQUEST_TIMEOUT_S = 10.0
# One page of featured library voices is plenty for the picker without
# ballooning the table; previews come straight off the library response.
SHARED_VOICES_PAGE_SIZE = 100

# The API category of ElevenLabs' Default voices, all of which expire on 2026-12-31.
ELEVENLABS_DEFAULT_VOICE_CATEGORY = "premade"

# Human names for ElevenLabs ISO-639 language labels.
LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "pl": "Polish",
    "hi": "Hindi",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "ar": "Arabic",
    "nl": "Dutch",
    "tr": "Turkish",
    "sv": "Swedish",
    "ru": "Russian",
    "id": "Indonesian",
    "ro": "Romanian",
    "vi": "Vietnamese",
    "cs": "Czech",
    "da": "Danish",
    "fi": "Finnish",
    "el": "Greek",
    "hu": "Hungarian",
    "no": "Norwegian",
    "sk": "Slovak",
    "uk": "Ukrainian",
    "ta": "Tamil",
}
