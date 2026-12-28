"""Docstrings for subscription/billing LangChain tools."""

GET_SUBSCRIPTION_DETAILS = """
Read the user's real subscription state from the billing system.

Returns their plan (Pro, or none), whether the subscription is active, what they
pay and to whom, the billing cycle, when it renews, whether it is set to cancel at
the end of the period, and their recent charges.

USE THIS WHEN THE USER ASKS:
• "Am I on Pro?" / "Am I a paid user?" / "What plan am I on?"
• "How much am I paying?" / "When does my subscription renew?"
• "Did my payment go through?" / "Show me my billing history"
• Anything where you would otherwise guess at their plan or price

NEVER state a plan, price, renewal date, or charge you did not read from this
tool. Guessing about someone's money is how you tell a paying customer they have
no plan.

Someone who never paid has no billing history: that is a normal result, not an error.

Each charge has an id, for get_payment_details and save_invoice only: never show it to the user.

Returns:
    A readable summary of the plan, billing state, and recent charges
"""

CREATE_UPGRADE_LINK = """
Create a ready-to-pay checkout link that upgrades this user to GAIA Pro.

The link is personalised to the user, so their subscription is attributed to
their account the moment they pay. Give it to them directly: it works in chat,
on WhatsApp, Telegram, Slack and Discord, and does not require them to find the
web app and log in first.

USE THIS WHEN:
• The user asks to upgrade, subscribe, go Pro, or pay
• The user hit a usage limit and wants more capacity
• You are explaining that a feature needs Pro and they want it

BILLING CYCLE:
• "monthly" (default): billed every month
• "yearly": billed once a year, cheaper per month

Ask which they want only if they bring it up; otherwise send the monthly link and
mention yearly is cheaper if they prefer it.

DO NOT:
• Call this for a user who is already on Pro (the tool will tell you so); relay
  that instead of sending them a second checkout
• Invent a price. Read it from this tool's own output, which carries the live
  price and feature list; never quote a number you did not see
• Push the upgrade repeatedly. Offer it once, in context, and move on

Args:
    billing_cycle: "monthly" or "yearly"

In the phone app there is no link: the tool says what to tell them instead.

Returns:
    The checkout link and what it costs, or a note that they are already on Pro
"""

GET_PAYMENT_DETAILS = """
Read one charge in full: whether it went through, the bank's own reason when it did not, the card's
last four digits, and any refund and where it stands.

Use it for "why did my payment fail", "was I charged twice", "where is my refund". Get the charge's
id from get_subscription_details first. Tell them the bank's reason in plain words and what fixes it.
"""

SAVE_INVOICE = """
Save the PDF invoice of one charge into this chat's files, ready to attach to your reply.

Use it when they ask for an invoice or a receipt. Get the charge's id from get_subscription_details
first; for several charges, call it once for each. The reply must attach the path it returns.
"""

GET_BILLING_LINK = """
Get a link to the user's own billing page, where they change the card, download every invoice, cancel
or start again.

Use it whenever they want to change something about paying, cancelling included: you cannot do it for
them. Give the link as it is, only to them; it signs them in, so there is none in a group chat.
"""
