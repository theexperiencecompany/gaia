"""Composio's toolkit category names, filed under GAIA's categories."""

from typing import Final

from app.constants.integrations import IntegrationCategory

_BY_CATEGORY: Final[dict[IntegrationCategory, tuple[str, ...]]] = {
    IntegrationCategory.EMAIL_CALENDAR: ("email", "calendar", "scheduling & booking"),
    IntegrationCategory.COMMUNICATION: (
        "ai meeting assistants",
        "call tracking",
        "communication",
        "fax",
        "notifications",
        "phone & sms",
        "team chat",
        "team collaboration",
        "video conferencing",
    ),
    IntegrationCategory.TASKS: (
        "product management",
        "project management",
        "task management",
        "time tracking software",
    ),
    IntegrationCategory.FILES_NOTES: (
        "bookmark managers",
        "content & files",
        "documents",
        "documents & ocr",
        "file management & storage",
        "notes",
        "spreadsheets",
    ),
    IntegrationCategory.PRODUCTIVITY: (
        "productivity",
        "signatures",
        "transcription",
    ),
    IntegrationCategory.SOCIAL: (
        "social & creator data",
        "social media accounts",
        "social media marketing",
    ),
    IntegrationCategory.SALES: (
        "ai sales tools",
        "commerce",
        "company data",
        "contact management",
        "crm",
        "ecommerce",
        "people & contact data",
        "sales & crm",
    ),
    IntegrationCategory.MARKETING: (
        "ads & conversion",
        "customer appreciation",
        "drip emails",
        "email newsletters",
        "event management",
        "forms & surveys",
        "marketing",
        "marketing automation",
        "seo & ai visibility",
        "url shortener",
        "webinars",
    ),
    IntegrationCategory.SUPPORT: ("customer support", "reviews", "support"),
    IntegrationCategory.FINANCE: (
        "accounting",
        "fundraising",
        "market data",
        "payment processing",
        "proposal & invoice management",
        "taxes",
    ),
    IntegrationCategory.DESIGN: ("images & design", "video & audio"),
    IntegrationCategory.DEVELOPER: (
        "app builder",
        "databases",
        "developer tools",
        "internet of things",
        "it operations",
        "model context protocol",
        "security & identity tools",
        "server monitoring",
        "transactional email",
        "web scraping & browser",
        "website & app building",
        "website builders",
    ),
    IntegrationCategory.ANALYTICS: ("analytics", "business intelligence", "dashboards"),
    IntegrationCategory.AI_ML: (
        "ai agents",
        "ai assistants",
        "ai chatbots",
        "ai content generation",
        "ai document extraction",
        "ai models",
        "ai safety compliance detection",
        "ai web scraping",
        "artificial intelligence",
        "audio & speech",
        "media generation",
        "web search & research",
    ),
    IntegrationCategory.EDUCATION: ("education", "online courses"),
    IntegrationCategory.NEWS: ("news & lifestyle",),
    IntegrationCategory.PLACES: ("places & weather",),
    IntegrationCategory.HEALTH: ("fitness",),
    IntegrationCategory.HR: ("hr talent & recruitment", "human resources"),
    IntegrationCategory.LEGAL: ("legal & public records",),
    IntegrationCategory.PERSONAL: ("gaming", "lifestyle & entertainment"),
}

# Keyed by Composio's name in lowercase.
COMPOSIO_CATEGORIES: Final[dict[str, IntegrationCategory]] = {
    name: category for category, names in _BY_CATEGORY.items() for name in names
}
