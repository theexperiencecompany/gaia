/** FAQ copy for landing pages that render their own page component instead of a data-driven template. */

export const AI_CHIEF_OF_STAFF_FAQS = [
  {
    question: "Can GAIA really replace a human chief of staff?",
    answer:
      "For most operational overhead (inbox triage, meeting prep, follow-up tracking, briefing generation, and routine delegation), yes. GAIA handles the administrative layer that occupies most of a chief of staff's calendar. It won't replace a strategic thought partner or someone who manages people, but for day-to-day operational work, it covers 70-80% of what founders and execs hire for.",
  },
  {
    question: "What does GAIA do automatically vs what do I need to ask?",
    answer:
      "GAIA sends your morning briefing automatically every day at your chosen time. It also runs scheduled workflows: daily summaries, weekly pipeline reviews, follow-up reminders. You ask GAIA for anything ad-hoc (drafting a reply, scheduling a meeting, pulling context on a deal) via natural language in chat or through the desktop app.",
  },
  {
    question: "How long does setup take?",
    answer:
      "Most people are fully configured in under 20 minutes. Connect Gmail and Google Calendar, set your briefing time, and GAIA starts working. Additional integrations (Slack, Notion, HubSpot, GitHub) each take 1-2 minutes to authorize.",
  },
  {
    question: "Is my email data private?",
    answer:
      "On the cloud tier, your data is processed with strict security controls, and content from your connected accounts is never used to improve our services. To generate responses, email content is shared with third-party AI model providers as described in our Privacy Policy. On the self-hosted tier, your data is stored on your own infrastructure, and the model provider you configure processes the email content it receives: a hosted provider receives the content it works on, while a local model keeps it on your own server.",
  },
];

export const INBOX_ZERO_FAQS = [
  {
    question: "How do I get to inbox zero with AI?",
    answer:
      "Let the AI do the first pass. Connect Gmail and GAIA labels each email by urgency, drafts replies to the ones that need you, turns requests into tasks and archives what needs nothing, so what is left in your inbox is only what needs your decision.",
  },
  {
    question: "Does GAIA read my emails?",
    answer:
      "Yes, that's how it triages them. GAIA reads the subject, sender, and body of each email to classify urgency and draft replies. On the cloud tier, emails are processed securely and never used to improve our services. On the self-hosted tier, email data is stored on your own infrastructure, and processing depends on the model provider you configure: a hosted provider receives the email content it processes, while a local model keeps it on your own server. To generate responses, email content is shared with third-party AI model providers as described in our Privacy Policy.",
  },
  {
    question: "Can I customize how GAIA triages my inbox?",
    answer:
      "Yes. You can define custom rules in natural language, for example, 'anything from my investors is always urgent' or 'newsletters go straight to archive.' GAIA learns your preferences over time and applies them consistently.",
  },
  {
    question: "Will GAIA accidentally delete important emails?",
    answer:
      "GAIA never deletes emails. It labels and archives, which means everything is still there, just organized. The archive operation in Gmail moves emails out of your inbox but keeps them fully accessible. You can always find an archived email via search.",
  },
  {
    question: "Does this work with Google Workspace?",
    answer:
      "Yes. GAIA connects to Gmail via the official Google OAuth integration and works with both personal Gmail accounts and Google Workspace (formerly G Suite) accounts. Enterprise Workspace accounts may require admin approval for the OAuth connection.",
  },
];

export const INBOX_ZERO_TRIAGE_STEPS = [
  {
    name: "Connect your Gmail account",
    text: "Authorize GAIA to access your Gmail via Google OAuth. This takes under 2 minutes and uses the official Google API, no password sharing, no third-party scraping.",
  },
  {
    name: "Set your triage preferences",
    text: "Tell GAIA in plain English which senders and topics are high priority, which are noise, and what your preferred reply style looks like. GAIA adapts to your preferences immediately.",
  },
  {
    name: "Wake up to an organized inbox",
    text: "GAIA runs your triage overnight (or in real-time during the day). You open your inbox to labeled, prioritized emails and drafted replies waiting for your approval.",
  },
];
