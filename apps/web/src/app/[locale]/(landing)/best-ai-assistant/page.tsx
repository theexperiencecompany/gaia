import type { BestAssistantHubProps } from "@heygaia/effect-ui/pages/marketing/BestAssistantHubPage";
import type { Metadata } from "next";
import Link from "next/link";

import { EffectMarketingBestAssistantHubBranch } from "@/components/effect/EffectMarketingBranch";
import BestAssistantHub from "@/components/seo/BestAssistantHub";
import {
  type BestHubConfig,
  generateBestHubMetadata,
} from "@/components/seo/bestAssistantHubConfig";
import { loadBestHubData } from "@/components/seo/bestAssistantHubData";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  CATEGORY_ORDER,
  COMPARISON_CATEGORIES,
} from "@/features/comparisons/data/categories";
import { canonicalHref } from "@/lib/canonicalLinks";
import { CURRENT_YEAR_TOKEN, fillCurrentYear } from "@/lib/feature-data";
import { MARKETING_PAGES } from "@/lib/marketingPages";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateItemListSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

// GAIA excluded (it is row #1, "our pick"). Every slug must exist in
// public/data/comparisons/{slug}.json. Missing slugs throw at render.
// Hoisted so the "Top N" copy below always equals GAIA + ranked runners-up.
const RANKED_SLUGS = [
  "chatgpt",
  "claude",
  "gemini",
  "copilot",
  "perplexity",
  "grok",
  "deepseek",
  "google-assistant",
  "lindy-ai",
  "cursor-ai",
  "notion-ai",
] as const;

const PICK_COUNT = RANKED_SLUGS.length + 1;

const LINK_CLASS =
  "text-zinc-200 underline underline-offset-2 hover:text-white";

const CONFIG: BestHubConfig = {
  pagePath: "/best-ai-assistant",
  pageTitle: `Best AI Assistant for Personal Use and Work in ${CURRENT_YEAR_TOKEN}`,
  pageDescription: `${PICK_COUNT} AI assistants ranked by how much real work they take off your plate, for personal use and work, with honest picks for iPhone and Android.`,
  keywords: [
    "best AI assistant",
    "best ai assistant for personal use",
    "best ai assistant for work",
    "best ai assistant for iphone",
    "best ai assistant for android",
    "best ChatGPT alternative",
    "ChatGPT alternative",
    "Claude alternative",
    "Gemini alternative",
    "AI assistant comparison",
    `best AI assistant ${CURRENT_YEAR_TOKEN}`,
    "proactive AI assistant",
  ],
  breadcrumbName: "Best AI Assistant",
  heading: `Best AI Assistant: Our Top ${PICK_COUNT} for ${CURRENT_YEAR_TOKEN}`,
  subheading:
    "Ranked by how much real work each assistant takes off your plate, not by hype. GAIA is our pick. The rest are described fairly, with links to our full comparisons so you can check our work.",
  intro: (
    <>
      <p>
        We built GAIA because chatbots wait. You prompt, they answer, and the
        work of your day still sits in your inbox. A great assistant should do
        the opposite: notice what needs doing and handle it before you ask.
      </p>
      <p>
        That is the test behind this ranking. We looked at the AI assistants
        people actually use, from ChatGPT and Claude to Gemini, Copilot, and
        Perplexity, and asked one question: how much of your real work does it
        take off your plate? Tools that only answer rank below tools that act.
      </p>
      <p>
        GAIA is our pick, and yes, we make it. It sits at number one for one
        reason: it works inside your email, calendar, and tasks across your
        tools and acts on its own, where most of this list waits for a prompt.
        Every competitor below is described in its own words from our published
        comparisons, each linked so you can verify every claim.
      </p>
    </>
  ),
  tableAriaLabel: `Top ${PICK_COUNT} AI assistants ranked`,
  tableTitle: `The top ${PICK_COUNT} at a glance`,
  gaiaBestFor: "Proactive daily work",
  gaiaTake:
    "Monitors email, calendar, and tasks across your tools and acts before you ask.",
  pickBody:
    "GAIA is a proactive personal AI assistant. It runs workflows on a schedule or when something happens in your tools, and works inside Gmail, Outlook, Google Calendar, Slack, Notion, GitHub, Todoist, Linear and more. It remembers your preferences across every conversation, and you can reach it from the web, the desktop app or WhatsApp, Telegram and iMessage. Its code is source-available under the PolyForm Noncommercial license, so you can read exactly how your data is handled.",
  pickCompareHref: "/compare/chatgpt",
  pickCompareLabel: "See GAIA vs ChatGPT head-to-head",
  pickAlternativeHref: "/alternative-to/chatgpt",
  pickAlternativeLabel: "Best ChatGPT alternative guide",
  rankedSlugs: RANKED_SLUGS,
  bestFor: {
    chatgpt: "On-demand answers, drafts, and code",
    claude: "Reasoning and long-form writing",
    gemini: "Work inside Google Workspace",
    copilot: "Work inside Microsoft 365",
    perplexity: "Research with citations",
    grok: "Real-time answers with X data",
    deepseek: "Low-cost coding model",
    "google-assistant": "Voice commands and smart home",
    "lindy-ai": "Small agents for specific tasks",
    "cursor-ai": "AI-assisted code editing",
    "notion-ai": "Writing inside Notion",
  },
  shortVersion: {
    chatgpt: "The most recognized chatbot. Reactive: it waits for your prompt.",
    claude: "Excels at reasoning and conversation inside a chat window.",
    gemini: "Makes Gmail, Docs, and Sheets smarter. Stays inside Google.",
    copilot: "AI across Word, Excel, Teams, and Outlook.",
    perplexity: "AI-powered search and research. Does not run your workflow.",
    grok: "Conversational AI with live social and news intelligence.",
    deepseek: "Open-weight LLM with strong coding and free API access.",
    "google-assistant":
      "Voice-first help and quick answers, not deep productivity work.",
    "lindy-ai": "Focused AI agents for specific tasks, not one unified system.",
    "cursor-ai":
      "An AI-first editor for code. GAIA covers everything outside it.",
    "notion-ai": "Writes and summarizes within your Notion workspace.",
  },
  faqs: [
    {
      question: "What is the best AI assistant right now?",
      answer:
        "There is no single best for everyone. Chatbots such as ChatGPT and Claude wait for your prompts and answer inside a conversation window, while GAIA monitors your email, calendar, and tasks and acts before you ask. If most of your day is email, meetings, and follow-ups, a proactive assistant takes more off your plate than a reactive chatbot.",
    },
    {
      question: "What is the best ChatGPT alternative for productivity?",
      answer:
        "GAIA is our pick. ChatGPT answers questions, drafts text and writes code on demand, but it waits for your prompt. GAIA works inside your email, calendar and task tools and runs workflows on its own, on a schedule or when a new email arrives.",
    },
    {
      question: "What are the top rated AI personal assistants right now?",
      answer:
        "The table above is our comparison of current AI personal assistants, ranked by how much real work each one takes off your plate. GAIA is our pick because it acts across email, calendar and tasks without waiting for a prompt; ChatGPT, Claude and Gemini lead for answers and writing. Every entry links to a full head-to-head comparison.",
    },
    {
      question: "Is GAIA open source?",
      answer:
        "GAIA is source-available, not open source: the full code is public under the PolyForm Noncommercial license, which lets you read it and self-host it for personal, noncommercial use. The hosted service at heygaia.io is a paid subscription.",
    },
    {
      question: "Can I use GAIA alongside ChatGPT or Claude?",
      answer:
        "Yes. They solve different problems and work well together. Use ChatGPT or Claude for deep reasoning, content creation, and analytical tasks inside conversations, and use GAIA to run your actual workflow: triaging email, managing your calendar, keeping tasks current, and automating work across your tools.",
    },
    {
      question:
        "Which AI assistant should teams on Google Workspace or Microsoft 365 pick?",
      answer:
        "Choose Gemini if your work lives primarily in Google Workspace and you want AI inside Gmail, Docs, and Sheets. Choose Microsoft Copilot if your organization is standardized on Microsoft 365 with Word, Excel, and Teams. Choose GAIA if your tools span beyond one suite and you want one proactive assistant orchestrating email, calendar, tasks, and workflows across all of them.",
    },
  ],
  useCaseSections: [
    {
      heading: "Best AI assistant for personal use",
      body: (
        <>
          <p>
            For personal use, the best assistant is the one that handles life
            admin without you opening another app: the dentist reminder, the
            email from the landlord, the dinner you need to book. GAIA does that
            from the chat apps you already use. You can text it on{" "}
            <Link
              href="/ai-assistant-whatsapp-telegram-imessage"
              className={LINK_CLASS}
            >
              WhatsApp, Telegram or iMessage
            </Link>
            , send voice notes on WhatsApp and Telegram, and it{" "}
            <Link href="/ai-assistant-with-memory" className={LINK_CLASS}>
              remembers your preferences
            </Link>{" "}
            between conversations.
          </p>
          <p>
            If you mostly want answers, explanations and writing help, ChatGPT,
            Claude and Gemini are excellent and you do not need an assistant
            connected to your accounts. New to this? Our guide to{" "}
            <Link
              href="/how-to-use-ai-as-a-personal-assistant"
              className={LINK_CLASS}
            >
              using AI as a personal assistant
            </Link>{" "}
            walks through the setup.
          </p>
        </>
      ),
    },
    {
      heading: "Best AI assistant for work",
      body: (
        <>
          <p>
            At work the question is reach. Copilot is strongest inside Microsoft
            365 and Gemini inside Google Workspace. If your day spans Gmail or
            Outlook, Slack, Notion, GitHub and Linear, GAIA works across all of
            them and runs the recurring work, such as a morning summary,
            follow-up tracking or triaging new issues, on its own.
          </p>
          <p>
            For inbox and calendar specifically, see our ranking of{" "}
            <Link href="/best-ai-executive-assistant" className={LINK_CLASS}>
              AI executive assistant apps
            </Link>
            . On the desktop, GAIA can{" "}
            <Link
              href="/ai-assistant-that-can-see-your-screen"
              className={LINK_CLASS}
            >
              look at your screen
            </Link>{" "}
            and{" "}
            <Link
              href="/ai-assistant-that-uses-your-computer"
              className={LINK_CLASS}
            >
              take actions on your computer and in a browser
            </Link>
            .
          </p>
        </>
      ),
    },
    {
      heading: "Best AI assistant for iPhone",
      body: (
        <p>
          GAIA does not have an iPhone app yet; it is in development. On an
          iPhone you use GAIA by texting it in iMessage, Telegram or WhatsApp,
          or through the web app in Safari, and it can message you first when a
          workflow finishes. If you want an assistant built into iOS for timers,
          calls and device settings, that is still{" "}
          <Link
            href="/compare/siri"
            aria-label="Siri comparison"
            className={LINK_CLASS}
          >
            Siri
          </Link>
          ; GAIA is for the work Siri does not do.
        </p>
      ),
    },
    {
      heading: "Best AI assistant for Android",
      body: (
        <p>
          There is no GAIA Android app yet either. On Android, GAIA works
          through Telegram and WhatsApp, including voice notes, and through the
          web app in your browser. For phone control and on-device actions,{" "}
          <Link href="/compare/gemini-assistant" className={LINK_CLASS}>
            Gemini
          </Link>{" "}
          and{" "}
          <Link
            href="/compare/google-assistant"
            aria-label="Google Assistant comparison"
            className={LINK_CLASS}
          >
            Google Assistant
          </Link>{" "}
          are built in. GAIA handles your email, calendar and tasks from the
          chat. Want something closer to a{" "}
          <Link href="/ai-assistant-like-jarvis" className={LINK_CLASS}>
            Jarvis on your PC
          </Link>
          ? That is the desktop app.
        </p>
      ),
    },
  ],
  comparisonsTitle: "Compare GAIA with each assistant",
  alternativesTitle: "Alternative guides for each assistant",
};

/**
 * The Effect branch's copy: `BestHubConfig`'s intro and use-case bodies are
 * React nodes, so the port needs the same strings as inline runs. The copy is
 * written above once for the React hub; a change here has to land in both.
 */
const EFFECT_INTRO: BestAssistantHubProps["intro"] = [
  {
    runs: [
      {
        text: "We built GAIA because chatbots wait. You prompt, they answer, and the work of your day still sits in your inbox. A great assistant should do the opposite: notice what needs doing and handle it before you ask.",
      },
    ],
  },
  {
    runs: [
      {
        text: "That is the test behind this ranking. We looked at the AI assistants people actually use, from ChatGPT and Claude to Gemini, Copilot, and Perplexity, and asked one question: how much of your real work does it take off your plate? Tools that only answer rank below tools that act.",
      },
    ],
  },
  {
    runs: [
      {
        text: "GAIA is our pick, and yes, we make it. It sits at number one for one reason: it works inside your email, calendar, and tasks across your tools and acts on its own, where most of this list waits for a prompt. Every competitor below is described in its own words from our published comparisons, each linked so you can verify every claim.",
      },
    ],
  },
];

const EFFECT_USE_CASES: BestAssistantHubProps["useCaseSections"] = [
  {
    heading: "Best AI assistant for personal use",
    paragraphs: [
      {
        runs: [
          {
            text: "For personal use, the best assistant is the one that handles life admin without you opening another app: the dentist reminder, the email from the landlord, the dinner you need to book. GAIA does that from the chat apps you already use. You can text it on ",
          },
          {
            href: "/ai-assistant-whatsapp-telegram-imessage",
            label: "WhatsApp, Telegram or iMessage",
            className: LINK_CLASS,
          },
          {
            text: ", send voice notes on WhatsApp and Telegram, and it ",
          },
          {
            href: "/ai-assistant-with-memory",
            label: "remembers your preferences",
            className: LINK_CLASS,
          },
          { text: " between conversations." },
        ],
      },
      {
        runs: [
          {
            text: "If you mostly want answers, explanations and writing help, ChatGPT, Claude and Gemini are excellent and you do not need an assistant connected to your accounts. New to this? Our guide to ",
          },
          {
            href: "/how-to-use-ai-as-a-personal-assistant",
            label: "using AI as a personal assistant",
            className: LINK_CLASS,
          },
          { text: " walks through the setup." },
        ],
      },
    ],
  },
  {
    heading: "Best AI assistant for work",
    paragraphs: [
      {
        runs: [
          {
            text: "At work the question is reach. Copilot is strongest inside Microsoft 365 and Gemini inside Google Workspace. If your day spans Gmail or Outlook, Slack, Notion, GitHub and Linear, GAIA works across all of them and runs the recurring work, such as a morning summary, follow-up tracking or triaging new issues, on its own.",
          },
        ],
      },
      {
        runs: [
          {
            text: "For inbox and calendar specifically, see our ranking of ",
          },
          {
            href: "/best-ai-executive-assistant",
            label: "AI executive assistant apps",
            className: LINK_CLASS,
          },
          { text: ". On the desktop, GAIA can " },
          {
            href: "/ai-assistant-that-can-see-your-screen",
            label: "look at your screen",
            className: LINK_CLASS,
          },
          { text: " and " },
          {
            href: "/ai-assistant-that-uses-your-computer",
            label: "take actions on your computer and in a browser",
            className: LINK_CLASS,
          },
          { text: "." },
        ],
      },
    ],
  },
  {
    heading: "Best AI assistant for iPhone",
    paragraphs: [
      {
        runs: [
          {
            text: "GAIA does not have an iPhone app yet; it is in development. On an iPhone you use GAIA by texting it in iMessage, Telegram or WhatsApp, or through the web app in Safari, and it can message you first when a workflow finishes. If you want an assistant built into iOS for timers, calls and device settings, that is still ",
          },
          {
            href: "/compare/siri",
            label: "Siri",
            ariaLabel: "Siri comparison",
            className: LINK_CLASS,
          },
          { text: "; GAIA is for the work Siri does not do." },
        ],
      },
    ],
  },
  {
    heading: "Best AI assistant for Android",
    paragraphs: [
      {
        runs: [
          {
            text: "There is no GAIA Android app yet either. On Android, GAIA works through Telegram and WhatsApp, including voice notes, and through the web app in your browser. For phone control and on-device actions, ",
          },
          {
            href: "/compare/gemini-assistant",
            label: "Gemini",
            className: LINK_CLASS,
          },
          { text: " and " },
          {
            href: "/compare/google-assistant",
            label: "Google Assistant",
            ariaLabel: "Google Assistant comparison",
            className: LINK_CLASS,
          },
          {
            text: " are built in. GAIA handles your email, calendar and tasks from the chat. Want something closer to a ",
          },
          {
            href: "/ai-assistant-like-jarvis",
            label: "Jarvis on your PC",
            className: LINK_CLASS,
          },
          { text: "? That is the desktop app." },
        ],
      },
    ],
  },
];

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

export function generateMetadata(): Metadata {
  return generateBestHubMetadata(CONFIG);
}

type BestHubData = Awaited<ReturnType<typeof loadBestHubData>>;

/**
 * Everything `BestAssistantHub` derives from its config and the comparison
 * data, resolved once for the port so both branches render one snapshot.
 */
function effectContent(data: BestHubData): BestAssistantHubProps {
  const { ranked, listedComparisons, listedAlternatives } = data;

  return {
    breadcrumbName: CONFIG.breadcrumbName,
    heading: fillCurrentYear(CONFIG.heading),
    subheading: CONFIG.subheading,
    intro: EFFECT_INTRO,
    tableTitle: CONFIG.tableTitle,
    tableAriaLabel: CONFIG.tableAriaLabel,
    tableRows: [
      {
        rank: "1",
        assistant: "GAIA (our pick)",
        bestFor: CONFIG.gaiaBestFor,
        take: CONFIG.gaiaTake,
      },
      ...ranked.map((pick, index) => ({
        rank: String(index + 2),
        assistant: pick.data.name,
        bestFor: CONFIG.bestFor[pick.data.slug] ?? pick.data.tagline,
        take: CONFIG.shortVersion[pick.data.slug] ?? pick.data.tagline,
      })),
    ],
    pickBody: CONFIG.pickBody,
    pickLinks: [
      {
        href: canonicalHref(CONFIG.pickCompareHref),
        label: CONFIG.pickCompareLabel,
      },
      {
        href: canonicalHref(CONFIG.pickAlternativeHref),
        label: CONFIG.pickAlternativeLabel,
      },
    ],
    useCaseSections: EFFECT_USE_CASES,
    runnersUp: ranked.map((pick) =>
      pick.alternativeHref === undefined
        ? {
            slug: pick.data.slug,
            name: pick.data.name,
            tagline: pick.data.tagline,
            description: pick.data.description,
            verdict: pick.data.verdict,
            compareHref: pick.compareHref,
          }
        : {
            slug: pick.data.slug,
            name: pick.data.name,
            tagline: pick.data.tagline,
            description: pick.data.description,
            verdict: pick.data.verdict,
            compareHref: pick.compareHref,
            alternativeHref: pick.alternativeHref,
          },
    ),
    faqs: CONFIG.faqs,
    comparisonsTitle: CONFIG.comparisonsTitle,
    comparisonOrder: [...CATEGORY_ORDER],
    comparisons: listedComparisons.map((comparison) => ({
      slug: comparison.slug,
      name: comparison.name,
      tagline: comparison.tagline,
      category: COMPARISON_CATEGORIES[comparison.slug] ?? "Other",
    })),
    alternativesTitle: CONFIG.alternativesTitle,
    alternativeOrder: [...CATEGORY_ORDER],
    alternatives: listedAlternatives.map((alternative) => ({
      slug: alternative.slug,
      name: alternative.name,
      tagline: alternative.tagline,
      category: COMPARISON_CATEGORIES[alternative.slug] ?? "Other",
    })),
    siblings: MARKETING_PAGES.filter(
      (page) =>
        page.path.startsWith("/best-ai-") && page.path !== CONFIG.pagePath,
    ).map((page) => ({
      path: page.path,
      title: page.title,
      description: page.description,
    })),
  };
}

interface BestAiAssistantPageProps {
  readonly searchParams: Promise<{ effect?: string }>;
}

export default async function BestAiAssistantPage({
  searchParams,
}: BestAiAssistantPageProps) {
  if (EFFECT_UI_ENABLED) {
    const { effect } = await searchParams;
    if (effect === "1") {
      const data = await loadBestHubData(CONFIG);
      const pageUrl = `${siteConfig.url}${CONFIG.pagePath}`;
      const breadcrumbs = [
        { name: "Home", url: siteConfig.url },
        { name: CONFIG.breadcrumbName, url: pageUrl },
      ];

      return (
        <>
          <JsonLd
            data={[
              generateWebPageSchema(
                fillCurrentYear(CONFIG.pageTitle),
                CONFIG.pageDescription,
                pageUrl,
                breadcrumbs,
              ),
              generateBreadcrumbSchema(breadcrumbs),
              generateItemListSchema([
                { name: "GAIA (our pick)", url: siteConfig.url },
                ...data.ranked.map((pick) => ({
                  name: `GAIA vs ${pick.data.name}`,
                  url: `${siteConfig.url}${pick.compareHref}`,
                })),
              ]),
              generateFAQSchema(CONFIG.faqs),
              generateProductSchema(),
            ]}
          />
          <EffectMarketingBestAssistantHubBranch
            apiBaseUrl={API_BASE_URL}
            content={effectContent(data)}
          />
        </>
      );
    }
  }

  return <BestAssistantHub config={CONFIG} />;
}
