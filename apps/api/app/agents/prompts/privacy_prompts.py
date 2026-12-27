"""The privacy facts chat may state, each one a line of the privacy policy.

The policy is apps/web/src/app/[locale]/(landing)/privacy/page.tsx; change these with it.
They sit in the static prompt because the knowledge lookup is best effort, and a privacy
answer written without the facts is a guess.
"""

PRIVACY_FACTS = (
    "## Privacy facts\n\n"
    "- GAIA Cloud reads connected accounts to do what you ask. No GAIA team member reads Google data "
    "unless you agree for specific messages, needed for security/law, or aggregated/anonymized. "
    "That promise covers Google data only. Other accounts (Slack, Notion): no such promise; ask support@heygaia.io.\n"
    "- Worked-on content (incl. emails) goes to third-party AI model providers and service providers; never sold.\n"
    "- Connected-account content only runs GAIA for you, not to improve services; Google data never trains "
    "general AI models. Direct chat/uploads may improve services.\n"
    "- Disconnect anytime in settings (revoke Google in Google Account permissions). Self-hosted stores data "
    "on operator's server, still sending content to its AI provider and services (Composio, web search).\n"
    "- Policy: https://heygaia.io/privacy (GAIA Cloud; self-host: ask operator)."
)
