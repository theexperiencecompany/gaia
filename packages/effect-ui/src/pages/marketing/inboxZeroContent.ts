import type { Integration, PersonaSEOProps } from "./longTailSections";

/**
 * `/inbox-zero-ai` copy, lifted verbatim from
 * `apps/web/src/app/[locale]/(landing)/inbox-zero-ai/InboxZeroAiClient.tsx`.
 * The React client keeps its arrays module-local; the port renders the same
 * strings, so a copy change has to land in both files.
 */

export const INBOX_ZERO_INTEGRATIONS: readonly Integration[] = [
  { id: "gmail", label: "Gmail", src: "/images/icons/gmail.webp" },
  {
    id: "google-calendar",
    label: "Calendar",
    src: "/images/icons/googlecalendar.webp",
  },
  { id: "slack", label: "Slack", src: "/images/icons/slack.svg" },
  { id: "todoist", label: "Todoist", src: "/images/icons/todoist.svg" },
  { id: "notion", label: "Notion", src: "/images/icons/notion.webp" },
];

export const INBOX_ZERO_WORKS_WITH: readonly Integration[] = [
  { id: "gmail", label: "Gmail", src: "/images/icons/gmail.webp" },
  {
    id: "google-calendar",
    label: "Google Calendar",
    src: "/images/icons/googlecalendar.webp",
  },
  { id: "todoist", label: "Todoist", src: "/images/icons/todoist.svg" },
  { id: "notion", label: "Notion", src: "/images/icons/notion.webp" },
  { id: "slack", label: "Slack", src: "/images/icons/slack.svg" },
];

export const INBOX_ZERO_FAQS = [
  {
    question: "Does GAIA read my emails?",
    answer:
      "Yes. That's how it triages them. GAIA reads the subject, sender, and body of each email to classify urgency and draft replies. On the self-hosted tier, this processing happens entirely on your own server. On the cloud tier, emails are processed securely and never used to improve our services. To generate responses, email content is shared with third-party AI model providers as described in our Privacy Policy.",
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
    text: "Authorize GAIA to access your Gmail via Google OAuth. This takes under 2 minutes and uses the official Google API, with no password sharing and no third-party scraping.",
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

export const INBOX_ZERO_PAIN_POINTS = [
  "The average knowledge worker checks email 77 times per day and spends 2.5 hours in their inbox.",
  "GTD frameworks and zero-inbox methodologies work briefly. Then life gets busy, the inbox refills, and the guilt accumulates.",
  "Gmail filters and rules help with known patterns, but they can't read context or tell the difference between an urgent customer reply and a newsletter from the same domain.",
  "Traditional email tools don't draft responses, create tasks, or understand the difference between noise and signal.",
];

export const INBOX_ZERO_FOUR_THINGS = [
  {
    number: "01",
    headline: "Triages by urgency",
    description:
      "GAIA reads each email and classifies it: Urgent (needs your reply today), Normal (can wait), or Noise (newsletters, notifications, auto-responses). You see what needs you, nothing else.",
  },
  {
    number: "02",
    headline: "Drafts replies",
    description:
      "For emails that need a response, GAIA writes a draft in your voice using the full thread context. You review, edit if needed, and send, or reject and write your own. You stay in control.",
  },
  {
    number: "03",
    headline: "Converts emails to tasks",
    description:
      'Spotted an email with an action item? GAIA creates a task in your connected task manager (Todoist, Linear, etc.) automatically. "Review the Q2 proposal by Friday" becomes a real task, not a buried email.',
  },
  {
    number: "04",
    headline: "Archives or labels automatically",
    description:
      "Newsletters, order confirmations, Slack notifications, SaaS receipts: GAIA identifies these and moves them out of your inbox. They're still findable via search, just not cluttering your view.",
  },
];

export const INBOX_ZERO_BEFORE = [
  "847 unread emails, 12 tabs open",
  "90 minutes in inbox every morning",
  "Missed follow-ups, slipped deadlines",
  "Important emails buried in newsletters",
  "Action items scattered across threads",
  "Anxiety about what you might be missing",
];

export const INBOX_ZERO_AFTER = [
  "Morning briefing: 5 emails that need you",
  "8 minutes in inbox, replies already drafted",
  "Follow-ups tracked automatically",
  "Noise archived, important items flagged",
  "Action items in your task manager",
  "Inbox zero by 10am, every day",
];

export const INBOX_ZERO_PERSONA: PersonaSEOProps = {
  persona: "Email Power Users",
  stats: [
    { value: "2.5h", label: "avg daily email time" },
    { value: "8min", label: "with GAIA" },
    { value: "77x", label: "avg daily email checks" },
    { value: "inbox zero", label: "by 10am" },
  ],
  painPoints: [
    "Spending 2.5+ hours per day in your inbox just to stay on top of it",
    "Missing important emails buried under newsletters and notifications",
    "Forgetting to follow up and letting conversations go cold",
    "Manually turning emails into tasks instead of having it happen automatically",
    "No consistent system that holds up when you get busy",
  ],
  features: INBOX_ZERO_FOUR_THINGS.map((thing) => ({
    title: thing.headline,
    description: thing.description,
  })),
  faqs: INBOX_ZERO_FAQS,
  relatedRoles: [
    {
      href: "/ai-chief-of-staff",
      label: "AI Chief of Staff",
      description:
        "Go beyond email: see how GAIA manages your entire workday proactively.",
    },
    {
      href: "/for/startup-founders",
      label: "GAIA for Founders",
      description:
        "How founders specifically use GAIA to manage their operational overhead at scale.",
    },
    {
      href: "/open-source-ai-assistant",
      label: "Open Source & Self-Host",
      description:
        "Run GAIA on your own servers with full privacy. Source-available and free to self-host for personal use.",
    },
  ],
};
