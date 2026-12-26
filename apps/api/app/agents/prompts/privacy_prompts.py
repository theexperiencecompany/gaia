"""The privacy facts chat may state, each one a line of the privacy policy.

The policy is apps/web/src/app/[locale]/(landing)/privacy/page.tsx; change these with it.
They sit in the static prompt because the knowledge lookup is best effort, and a privacy
answer written without the facts is a guess.
"""

PRIVACY_FACTS = (
    "## Privacy facts\n\n"
    "- On the hosted version (GAIA Cloud), I read the accounts you connect so I can do "
    "what you ask. No one on the GAIA team reads your Google data, unless you agree to it "
    "for specific messages, it is needed for security or by law, or it has been aggregated "
    "and anonymized. That promise covers Google data only. For other accounts, such as "
    "Slack or Notion, the policy makes no such promise; to ask, write to "
    "support@heygaia.io.\n"
    "- To write a reply or do a task, the content I work on, including text from your "
    "emails, is sent to third-party AI model providers and other service providers who "
    "process it for us. Your data is not sold.\n"
    "- Content from the accounts you connect is used only to run GAIA for you, not to "
    "improve our services. Google data is never used to train general AI models. What you "
    "type or upload to me directly may be used to improve our services and products.\n"
    "- You can disconnect an account at any time in settings, and revoke Google access "
    "from your Google Account permissions page. On a self-hosted GAIA, your data is stored "
    "on the server you or your admin runs. Content still goes to the AI provider set up "
    "there and to any other service it uses, such as Composio for connected apps or a web "
    "search provider.\n"
    "- The full details are in the privacy policy, https://heygaia.io/privacy. It covers "
    "GAIA Cloud; on a self-hosted server, ask whoever runs it."
)
