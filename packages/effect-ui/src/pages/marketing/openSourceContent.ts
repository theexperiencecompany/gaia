import type {
  Integration,
  LongTailTableProps,
  PersonaSEOProps,
  TitledCard,
} from "./longTailSections";

/**
 * `/open-source-ai-assistant` copy, lifted verbatim from
 * `apps/web/src/app/[locale]/(landing)/open-source-ai-assistant/OpenSourceAIClient.tsx`
 * and the `openSourceContent.ts` module it imports. The React client keeps its
 * arrays module-local; the port renders the same strings, so a copy change has
 * to land in both files.
 */

export const OPEN_SOURCE_DIFFERENTIATORS: readonly TitledCard[] = [
  {
    title: "Source-Available",
    description:
      "The entire codebase (backend, frontend and agents) is public under the PolyForm Noncommercial license. Read it, fork it and self-host it for personal and noncommercial use.",
  },
  {
    title: "Self-Hostable via Docker",
    description:
      "One command, `gaia up`, installs Docker if it is missing, writes the configuration and starts the whole stack. Run it on a laptop, a home server or any VPS.",
  },
  {
    title: "Your Data in Your Databases",
    description:
      "Email context, calendar events, tasks, memories and conversation history are stored in databases you own. Analytics and error reporting stay off unless you add your own keys.",
  },
  {
    title: "No Vendor Lock-In",
    description:
      "Pick your LLM provider, add custom MCP servers, change agent behavior or connect internal systems. You own the deployment and the code that runs it.",
  },
];

export const OPEN_SOURCE_CHECKLIST = [
  "Triages your inbox: labels emails by urgency, drafts replies, archives noise",
  "Manages your calendar: schedules meetings, handles conflicts, sends invites",
  "Tracks your tasks: syncs with Todoist, Linear, GitHub Issues, and more",
  "Sends proactive briefings: your day's priorities each morning, without asking",
  "Connects your tools: Slack, Notion, HubSpot, GitHub, Google Workspace, plus any MCP server you add",
  "Runs automated workflows: recurring tasks, follow-ups, reports, on a schedule",
];

export const OPEN_SOURCE_REASONS = [
  {
    title: "Privacy",
    description:
      "Hosted assistants keep your email, calendar and work context on the vendor's servers. Self-hosted GAIA keeps it in your own databases; only the prompts for each request go to the LLM provider you chose, under your own account.",
  },
  {
    title: "Customization",
    description:
      "Need a custom integration with your internal tools? Want to change how the agent reasons about your tasks? You have the code. Modify anything for your own noncommercial use.",
  },
  {
    title: "No per-seat pricing",
    description:
      "Hosted assistants charge a subscription per user. For noncommercial use, self-hosted GAIA has no seat or usage fee of its own: you pay for your server and your LLM provider's usage. For-profit organizations self-host under an enterprise license.",
  },
  {
    title: "Auditability",
    description:
      "You can read every line of code that processes your data and see exactly which external services it calls. No black boxes, no undisclosed data sharing.",
  },
];

export const OPEN_SOURCE_FACTS: readonly TitledCard[] = [
  {
    title: "Open source vs source-available",
    description:
      "Open source licenses (MIT, Apache, GPL) allow any use, including commercial. GAIA's PolyForm Noncommercial license gives you the code, the right to modify it and the right to self-host it, but commercial use needs a separate license. For a personal assistant, the practical freedoms are the same.",
  },
  {
    title: "What stays on your server",
    description:
      "PostgreSQL, MongoDB, Redis, ChromaDB, RabbitMQ and per-user file storage all run in Docker on your machine, and memory embeddings are computed locally with no external API.",
  },
  {
    title: "What leaves your server",
    description:
      "Each request's prompt goes to your LLM provider (OpenAI or Google Gemini). Connected apps such as Gmail and Google Calendar are reached through Composio with your own key. Nothing is sent to GAIA's infrastructure.",
  },
  {
    title: "When GAIA is not the right fit",
    description:
      "If you need an assistant that runs fully offline on local models, or you want to resell or embed it commercially without a license, look elsewhere. GAIA needs a hosted LLM and is licensed for noncommercial use.",
  },
];

/** `ComparisonTable` over the five columns the client passes. */
export const OPEN_SOURCE_TABLE: LongTailTableProps = {
  ariaLabel: "Self-hosted GAIA vs hosted AI assistants",
  columns: [
    {
      label: "Feature",
      headerClassName: "text-zinc-500",
      cellClassName: "font-medium text-zinc-300",
    },
    {
      label: "GAIA",
      headerClassName: "text-primary",
      cellClassName: "text-emerald-400",
    },
    {
      label: "ChatGPT",
      headerClassName: "text-zinc-400",
      cellClassName: "text-zinc-400",
    },
    {
      label: "Copilot",
      headerClassName: "text-zinc-400",
      cellClassName: "text-zinc-400",
    },
    {
      label: "Notion AI",
      headerClassName: "text-zinc-400",
      cellClassName: "text-zinc-400",
    },
  ],
  rows: [
    {
      cells: [
        "Source code",
        "Public (PolyForm Noncommercial)",
        "Closed",
        "Closed",
        "Closed",
      ],
    },
    {
      cells: [
        "Self-hostable",
        "Yes, Docker via the GAIA CLI",
        "No",
        "No",
        "No",
      ],
    },
    {
      cells: [
        "Where your data is stored",
        "Databases on your server",
        "OpenAI's servers",
        "Microsoft's servers",
        "Notion's servers",
      ],
    },
    {
      cells: [
        "Free to self-host",
        "Yes, for noncommercial use",
        "No",
        "No",
        "No",
      ],
    },
    {
      cells: [
        "Bring your own LLM key",
        "Yes, OpenAI or Google Gemini",
        "No",
        "No",
        "No",
      ],
    },
    {
      cells: ["Modify the agent's code", "Yes", "No", "No", "No"],
    },
  ],
};

export const SELF_HOST_STEPS = [
  {
    name: "Install the GAIA CLI",
    text: "Run `curl -fsSL https://heygaia.io/install.sh | sh`. It sets up Node.js if needed and installs the `gaia` command.",
  },
  {
    name: "Run gaia up",
    text: "Run `gaia up`. It installs Docker if it is missing, downloads GAIA's setup files and images, writes the configuration, and starts every service: the API, worker, databases, and message broker. No Git needed.",
  },
  {
    name: "Finish setup in the browser",
    text: "Open the address `gaia up` prints, create the admin account, and paste your AI provider key. GAIA is running on your server.",
  },
];

export const OPEN_SOURCE_FAQS = [
  {
    question: "Is GAIA an open source AI assistant?",
    answer:
      "Not in the strict OSI sense. GAIA is source-available: the complete code is public on GitHub under the PolyForm Noncommercial license. You can read it, modify it and self-host it for personal and other noncommercial use. Commercial use needs a separate license, which is the main difference from an MIT or Apache project.",
  },
  {
    question: "Is GAIA really free to self-host?",
    answer:
      "Yes, for personal and other noncommercial use. You can deploy it on your own infrastructure with one command and use it indefinitely with no per-seat charge and no expiring trial. Your costs are the server you run it on and the usage on your own LLM provider account.",
  },
  {
    question: "Can I host an AI assistant on my own server?",
    answer:
      "Yes. Run `curl -fsSL https://heygaia.io/install.sh | sh` to install the GAIA CLI, then `gaia up`. It installs Docker if it is missing and starts the web app, the API and every database in Docker on your machine or VPS. Open the address it prints, create the admin account and paste your AI provider key.",
  },
  {
    question:
      "Is there an open source alternative to ChatGPT that manages email and calendar?",
    answer:
      "GAIA is the closest fit, with one caveat: it is source-available under the PolyForm Noncommercial license rather than OSI open source. You can read all of its code and self-host it for personal, noncommercial use, and it connects to Gmail, Outlook and Google Calendar to triage email, draft replies and manage your schedule. For-profit self-hosting needs an enterprise licence.",
  },
  {
    question:
      "What data does self-hosted GAIA store, and what leaves my server?",
    answer:
      "Conversations, memories, todos, workflows and files live in your own PostgreSQL, MongoDB, Redis and ChromaDB, and memory embeddings are computed locally. Three things do leave the server: prompts go to the LLM provider whose API key you configure, connected apps like Gmail are reached through Composio with your Composio key, and analytics or error reports go out only if you add your own PostHog or Sentry keys.",
  },
  {
    question: "Can self-hosted GAIA run a local LLM?",
    answer:
      "No. GAIA calls a hosted model through your own API key (OpenAI or Google Gemini), so it needs an internet connection and a provider account. If your requirement is a fully offline assistant on local models, GAIA is not the right fit today.",
  },
  {
    question: "Can I audit GAIA's code?",
    answer:
      "Yes. The full source is on GitHub at github.com/theexperiencecompany/gaia. The backend, frontend and agent logic are all publicly readable, so you can inspect exactly how your data is processed, stored and sent to the providers you configure.",
  },
  {
    question: "What are the system requirements to self-host GAIA?",
    answer:
      "A Linux server, macOS or Windows machine with at least 2 CPU cores, 8 GB of RAM and 10 GB of disk, plus Docker with Compose v2 (the installer sets Docker up for you on Ubuntu and Debian). You also need an API key for your LLM provider.",
  },
];

export const OPEN_SOURCE_INTEGRATIONS_DIFFERENTIATORS: readonly Integration[] =
  [
    { id: "github", label: "GitHub", src: "/images/icons/github.png" },
    { id: "notion", label: "Notion", src: "/images/icons/notion.webp" },
    { id: "slack", label: "Slack", src: "/images/icons/slack.svg" },
    { id: "gmail", label: "Gmail", src: "/images/icons/gmail.webp" },
    {
      id: "googlecalendar",
      label: "Calendar",
      src: "/images/icons/googlecalendar.webp",
    },
  ];

export const OPEN_SOURCE_INTEGRATIONS_CAPABILITIES: readonly Integration[] = [
  { id: "gmail", label: "Gmail", src: "/images/icons/gmail.webp" },
  {
    id: "googlecalendar",
    label: "Calendar",
    src: "/images/icons/googlecalendar.webp",
  },
  { id: "slack", label: "Slack", src: "/images/icons/slack.svg" },
  { id: "notion", label: "Notion", src: "/images/icons/notion.webp" },
  { id: "github", label: "GitHub", src: "/images/icons/github.png" },
];

export const OPEN_SOURCE_INTEGRATIONS_GITHUB: readonly Integration[] = [
  { id: "github", label: "GitHub", src: "/images/icons/github.png" },
];

export const OPEN_SOURCE_PERSONA: PersonaSEOProps = {
  persona: "Open Source Users",
  stats: [
    { value: "Public", label: "source on GitHub" },
    { value: "1 cmd", label: "gaia up" },
    { value: "1 click", label: "OAuth integrations" },
    { value: "free", label: "to self-host" },
  ],
  painPoints: [
    "Closed AI assistants send your sensitive emails and work context to corporate servers with no visibility into how it's used.",
    "Per-seat subscriptions make AI assistants expensive for teams and power users.",
    "You can't audit, modify, or trust a black-box AI system with your most sensitive professional data.",
    "Vendor lock-in means your workflows break the moment a service changes pricing, shuts down, or deprecates an API.",
    "No way to integrate internal tools, custom data sources, or proprietary systems with closed platforms.",
  ],
  features: OPEN_SOURCE_DIFFERENTIATORS,
  faqs: OPEN_SOURCE_FAQS,
  relatedRoles: [
    {
      href: "/ai-chief-of-staff",
      label: "AI Chief of Staff",
      description:
        "See how GAIA acts as your proactive AI chief of staff, managing your entire workday autonomously.",
    },
    {
      href: "/inbox-zero-ai",
      label: "Inbox Zero with AI",
      description:
        "How GAIA automatically triages your Gmail and reaches inbox zero every day.",
    },
    {
      href: "/compare",
      label: "GAIA vs Competitors",
      description:
        "See detailed head-to-head comparisons of GAIA against other AI and productivity tools.",
    },
  ],
};
