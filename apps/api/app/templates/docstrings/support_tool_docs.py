"""Docstrings for support-related LangChain tools."""

CREATE_SUPPORT_TICKET = """
Create a support ticket draft for user review and submission.

Shows a card in GAIA's own apps that the user edits and submits. In a chat app (WhatsApp, Telegram,
Slack, Discord, iMessage) there is no card to submit: use send_support_request there.

SUPPORT REQUEST TYPES:
• SUPPORT - Technical issues, bugs, account problems, general help
• FEATURE - Feature requests, enhancement suggestions, new functionality

USAGE:
When users express need for help, have issues, want to report bugs, request features,
or need to contact support, use this tool to prepare a support ticket draft.

EXAMPLES:
• "I'm having trouble with my account" → ticket_type: "support"
• "Can you add a dark mode feature?" → ticket_type: "feature"
• "The app keeps crashing" → ticket_type: "support"
• "I'd like to request a new integration" → ticket_type: "feature"

PROCESS:
1. Determines the appropriate type based on user request
2. Prepares support ticket data with user information
3. Streams the data to frontend for user review and editing
4. User can modify details and submit via the UI
5. Final submission generates ticket ID and sends email notifications

USAGE RULES:
• Make sure to use plain text only, no markdown formatting
• NEVER call this tool multiple times in one request
• Draft your message and title comprehensively to include all necessary information
• One tool call should contain complete details for the entire support request

The user will see a review card where they can edit the ticket details before
submitting to the support team.

Args:
    ticket_type: "support" for technical issues/help, "feature" for enhancement requests
    title: Brief, descriptive title of the issue or request (1-200 characters)
    description: Detailed explanation of the issue, steps to reproduce, or feature details (10-5000 characters). Use plain text only, no markdown formatting.

Returns:
    String confirmation that the support ticket draft has been prepared for review
"""

SEND_SUPPORT_REQUEST = """
Send a support or feature request to GAIA's team for the user, from any chat app.

Use it on WhatsApp, Telegram, Slack, Discord or iMessage, once they want the team to know: they said
so, or said yes when you offered. In GAIA's own apps use create_support_ticket, which they check first.

Write it so the team can act without asking: what they tried, what happened instead, when, and what
the timeline shows about why. Read the timeline first when something failed. One request per issue,
plain text. It emails the team and the user, so never send the same thing twice.
"""

#: What the draft tool answers where its card cannot be submitted.
NO_CARD_HERE = (
    "Nothing was drafted: this chat app cannot show the card to submit. "
    "Call send_support_request with the same details to send it for them."
)
