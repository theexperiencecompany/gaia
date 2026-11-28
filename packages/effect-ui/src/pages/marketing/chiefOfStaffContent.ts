import type { Integration, PersonaSEOProps } from "./longTailSections";

/**
 * `/ai-chief-of-staff` copy, lifted verbatim from
 * `apps/web/src/app/[locale]/(landing)/ai-chief-of-staff/AiChiefOfStaffClient.tsx`.
 * The React client keeps its arrays module-local; the port renders the same
 * strings, so a copy change has to land in both files.
 *
 * The logo paths are the ones `getToolCategoryIcon` resolves for these ids
 * (`/images/icons/{file}` from the shared integration registry), inlined here
 * because the package cannot import the web app's icon config.
 */

export const CHIEF_OF_STAFF_INTEGRATIONS: readonly Integration[] = [
  { id: "gmail", label: "Gmail", src: "/images/icons/gmail.webp" },
  { id: "slack", label: "Slack", src: "/images/icons/slack.svg" },
  {
    id: "google-calendar",
    label: "Calendar",
    src: "/images/icons/googlecalendar.webp",
  },
  { id: "notion", label: "Notion", src: "/images/icons/notion.webp" },
  { id: "hubspot", label: "HubSpot", src: "/images/icons/hubspot.svg" },
];

export const CHIEF_OF_STAFF_FAQS = [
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
    question: "Can GAIA send me a daily briefing of my email and calendar?",
    answer:
      "Yes. GAIA writes a morning briefing at the time you choose: the emails that need you, today's meetings with context, and your open todos. It arrives in the web app or in your preferred chat app, such as WhatsApp, Telegram or Slack.",
  },
  {
    question: "How long does setup take?",
    answer:
      "Most people are fully configured in under 20 minutes. Connect Gmail and Google Calendar, set your briefing time, and GAIA starts working. Additional integrations (Slack, Notion, HubSpot, GitHub) each take 1-2 minutes to authorize.",
  },
  {
    question: "Is my email data private?",
    answer:
      "On the cloud tier, your data is processed with strict security controls, and content from your connected accounts is never used to improve our services. To generate responses, email content is shared with third-party AI model providers as described in our Privacy Policy. On the self-hosted tier, your email content never leaves your own infrastructure. GAIA processes everything locally using your own LLM API key.",
  },
];

export const CHIEF_OF_STAFF_CAPABILITIES = [
  {
    headline: "Reads your inbox at 7am",
    body: "Every morning, GAIA scans every email that arrived overnight and classifies each one: urgent reply needed, FYI only, or archive. You see what matters, nothing else.",
  },
  {
    headline: "Prepares your day's priorities",
    body: "GAIA cross-references your inbox, calendar, and task list to generate a ranked priority list. Not a dump of everything, just a focused view of what actually needs you today.",
  },
  {
    headline: "Drafts replies in your voice",
    body: "For emails that need a response, GAIA drafts a reply using context from the full thread and your past communication style. You review and send, or edit and send.",
  },
  {
    headline: "Schedules follow-ups automatically",
    body: "Tell GAIA to follow up in 3 days if no reply, and it will, without another thought from you. It tracks every open thread and surfaces the right ones at the right time.",
  },
  {
    headline: "Alerts you to urgent items",
    body: "GAIA monitors for signals that need immediate attention: a board member replied to a thread you missed, a contract deadline in 24 hours, a deal that went cold.",
  },
  {
    headline: "Delegates via natural language",
    body: "Tell GAIA what needs to happen in plain English, like 'schedule a 30-minute call with Alex next week, morning preferred,' and it handles the back-and-forth to make it happen.",
  },
];

export const CHIEF_OF_STAFF_WHO_ITS_FOR = [
  {
    title: "Founders and early-stage CEOs",
    description:
      "Managing investor relations, team ops, sales, and product all at once. GAIA handles the coordination layer.",
  },
  {
    title: "Executives at growth-stage companies",
    description:
      "Running departments, managing up, managing across. GAIA keeps your commitments tracked and your inbox under control.",
  },
  {
    title: "Senior ICs overwhelmed by coordination",
    description:
      "Staff engineers, principal PMs, senior designers who spend more time in email and meetings than doing deep work. GAIA reclaims their focus time.",
  },
];

export const CHIEF_OF_STAFF_DAY = [
  {
    time: "7:00 AM",
    label: "Morning Briefing",
    description:
      "GAIA scans your inbox, calendar, and Slack overnight. You wake up to a crisp summary: 3 emails that need a reply, your first meeting in 2 hours, and one deal that went quiet.",
  },
  {
    time: "9:30 AM",
    label: "Meeting Prep",
    description:
      "Before your investor call, GAIA pulls the last thread, the deck you sent, and the open questions from your notes. You walk in prepared, not scrambling.",
  },
  {
    time: "12:00 PM",
    label: "Inbox Triage",
    description:
      "GAIA has drafted replies to 6 emails. You review and send. The other 14 are labeled and archived. None of them needed you. You spend 8 minutes on email, not 90.",
  },
  {
    time: "3:00 PM",
    label: "Follow-Up Tracking",
    description:
      "GAIA flags a prospect who hasn't replied in 5 days and drafts a follow-up. It also reminds you that your CTO is waiting on a decision from last week's thread.",
  },
  {
    time: "6:00 PM",
    label: "End-of-Day Wrap",
    description:
      "GAIA sends your end-of-day summary: what got done, what's open, and what needs attention tomorrow. You close your laptop knowing nothing fell through the cracks.",
  },
];

export const CHIEF_OF_STAFF_PERSONA: PersonaSEOProps = {
  persona: "Founders & Executives",
  painPoints: [
    "Spending 2 to 4 hours a day on email triage, meeting prep, and follow-ups instead of high-leverage work.",
    "A senior chief of staff costs $150K to $300K per year, not justifiable until the company is much larger.",
    "Critical follow-ups fall through the cracks when you're context-switching across investor relations, team ops, and product.",
    "Morning scramble: no single view of what's urgent, what's on the calendar, and what needs a decision today.",
    "Manually updating the CRM, writing the investor update, scheduling back-and-forth: all work a system should handle.",
  ],
  features: CHIEF_OF_STAFF_CAPABILITIES.map((capability) => ({
    title: capability.headline,
    description: capability.body,
  })),
  stats: [
    { value: "70%", label: "operational work handled" },
    { value: "20min", label: "avg setup time" },
    { value: "24/7", label: "always on" },
    { value: "8-12h", label: "saved per week" },
  ],
  faqs: CHIEF_OF_STAFF_FAQS,
  relatedRoles: [
    {
      href: "/for/startup-founders",
      label: "GAIA for Founders",
      description:
        "See how GAIA helps startup founders specifically: investor updates, team ops, pipeline management.",
    },
    {
      href: "/inbox-zero-ai",
      label: "Inbox Zero with AI",
      description:
        "Deep dive into GAIA's email triage capabilities: how it reaches inbox zero automatically.",
    },
    {
      href: "/best-ai-executive-assistant",
      label: "AI Executive Assistant Apps",
      description:
        "Shopping for an EA tool rather than a chief of staff? GAIA ranked against Copilot, Superhuman and more.",
    },
    {
      href: "/open-source-ai-assistant",
      label: "Open Source & Self-Host",
      description:
        "Run GAIA on your own infrastructure with full data control. Source-available and free for personal use.",
    },
  ],
};
