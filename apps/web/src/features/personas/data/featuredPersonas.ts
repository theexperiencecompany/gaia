/** Copy for the roles with a bespoke English /for page, shared by the HTML page and its markdown variant. */

import {
  AGENCY_FAQS,
  EM_FAQS,
  FOUNDERS_FAQS,
  PM_FAQS,
  SALES_FAQS,
  SOFTWARE_DEV_FAQS,
} from "@/features/landing/data/personaFaqs";

/** The English copy of a role that has its own bespoke /for page. */
export interface FeaturedPersona {
  readonly metaTitle: string;
  readonly metaDescription: string;
  readonly schemaDescription: string;
  readonly keywords: string[];
  readonly breadcrumbName: string;
  readonly faqs: { question: string; answer: string }[];
}

/** Roles whose English /for page is bespoke; the page and its markdown both read this copy. */
export const FEATURED_PERSONAS: Readonly<Record<string, FeaturedPersona>> = {
  "startup-founders": {
    metaTitle: "GAIA for Startup Founders: Your AI Chief of Staff",
    metaDescription:
      "GAIA connects to your email, Slack, calendar, CRM, and GitHub, then handles the operational work so you can focus on building. Save 8 to 12 hours a week.",
    schemaDescription:
      "GAIA connects to your email, Slack, calendar, CRM, GitHub, and the rest of your tools, then handles the operational work so you can focus on building.",
    keywords: [
      "AI for founders",
      "startup AI assistant",
      "AI chief of staff",
      "founder productivity",
      "investor update automation",
      "workflow automation for startups",
      "startup operations",
      "AI CRM assistant",
      "AI that writes investor updates automatically",
      "proactive AI assistant for startup founders",
      "automate morning briefing for founders",
      "startup operations automation without hiring",
      "best AI assistant for solo founders",
      "AI that monitors Slack for founders",
      "replace EA with AI startup",
      "AI for managing SaaS tool overload",
      "how to automate investor relations startup",
      "founder daily briefing automation",
      "AI personal assistant for entrepreneurs",
    ],
    breadcrumbName: "AI Assistant for Startup Founders",
    faqs: FOUNDERS_FAQS,
  },
  "software-developers": {
    metaTitle: "GAIA for Developers: AI Standups & GitHub Automation",
    metaDescription:
      "GAIA connects to GitHub, Linear, and Slack, then writes your standup, triages your PRs, and monitors production so you stay in deep work longer.",
    schemaDescription:
      "GAIA connects to GitHub, Linear, and Slack, then writes your standup, triages your PRs, and monitors production so you stay in deep work longer.",
    keywords: [
      "AI assistant for developers",
      "developer productivity tool",
      "GitHub automation",
      "automated standup generator",
      "Linear AI integration",
      "PR review automation",
      "coding workflow AI",
      "developer daily briefing",
      "AI standup generator for developers",
      "automate GitHub PR triage",
      "daily briefing for software engineers",
      "reduce context switching developer AI",
      "GitHub Linear Slack AI integration",
      "developer workflow automation 2025",
      "AI that writes standup reports automatically",
      "production incident monitoring AI developer",
      "deep work AI assistant developer",
    ],
    breadcrumbName: "AI Assistant for Software Developers",
    faqs: SOFTWARE_DEV_FAQS,
  },
  "sales-professionals": {
    metaTitle: "GAIA for Sales: AI CRM Monitor & Follow-Up Automation",
    metaDescription:
      "GAIA monitors your HubSpot pipeline, drafts follow-ups before deals go cold, and preps you for every call automatically. Spend more time selling.",
    schemaDescription:
      "GAIA monitors your HubSpot pipeline, drafts follow-ups before deals go cold, and preps you for every call automatically.",
    keywords: [
      "AI assistant for sales",
      "CRM automation AI",
      "sales follow-up automation",
      "HubSpot AI integration",
      "sales meeting prep tool",
      "pipeline management AI",
      "deal intelligence tool",
      "sales productivity automation",
      "AI that monitors HubSpot pipeline automatically",
      "prevent deals going cold AI",
      "automate sales follow-up emails AI",
      "AI sales meeting prep tool",
      "CRM AI assistant for sales reps",
      "sales pipeline monitoring automation",
      "HubSpot proactive AI assistant",
      "AI for closing more deals",
      "automatic CRM logging AI",
    ],
    breadcrumbName: "AI Assistant for Sales Professionals",
    faqs: SALES_FAQS,
  },
  "product-managers": {
    metaTitle: "GAIA for Product Managers: Auto Stakeholder Updates",
    metaDescription:
      "GAIA connects Linear, GitHub, Slack, and Notion, then handles stakeholder updates, feature triage, and sprint reporting so you can focus on product strategy.",
    schemaDescription:
      "GAIA connects Linear, GitHub, Slack, and Notion, then handles stakeholder updates, feature triage, and sprint reporting so you can focus on product strategy.",
    keywords: [
      "AI assistant for product managers",
      "PM productivity tool",
      "stakeholder update automation",
      "Linear AI integration",
      "feature request triage AI",
      "sprint reporting automation",
      "product brief generator",
      "roadmap management AI",
      "AI that writes stakeholder updates automatically",
      "automate sprint reports product manager",
      "feature request triage AI tool",
      "Linear GitHub AI integration PM",
      "sprint reporting automation 2025",
      "AI for product planning",
      "product manager workflow automation",
      "automated product brief generator",
    ],
    breadcrumbName: "AI Assistant for Product Managers",
    faqs: PM_FAQS,
  },
  "engineering-managers": {
    metaTitle: "GAIA for Engineering Managers: 1:1 Prep & Sprint Reports",
    metaDescription:
      "GAIA monitors GitHub, Linear, and Slack so you don't have to. It preps your 1:1s, builds sprint reports, and surfaces blockers automatically.",
    schemaDescription:
      "GAIA monitors GitHub, Linear, and Slack so you don't have to. It preps your 1:1s, builds sprint reports, and surfaces blockers automatically.",
    keywords: [
      "AI assistant for engineering managers",
      "EM productivity tool",
      "sprint reporting automation",
      "1:1 preparation AI",
      "GitHub team analytics",
      "PR cycle time tracking",
      "engineering leadership tool",
      "team velocity monitoring",
      "AI for engineering manager 1:1 prep",
      "automated sprint reporting engineering manager",
      "PR cycle time monitoring AI",
      "team velocity tracking automation",
      "GitHub analytics for engineering managers",
      "engineering team blocker detection AI",
      "AI for technical leadership",
      "engineering manager workflow automation",
    ],
    breadcrumbName: "AI Assistant for Engineering Managers",
    faqs: EM_FAQS,
  },
  "agency-owners": {
    metaTitle: "GAIA for Agency Owners: Automate Client Reports",
    metaDescription:
      "GAIA monitors every client project, writes your weekly status reports and keeps your pipeline active. Scale your agency without scaling your overhead.",
    schemaDescription:
      "GAIA monitors every client project, writes your weekly status reports, and keeps your pipeline active automatically.",
    keywords: [
      "AI assistant for agency owners",
      "agency management automation",
      "client reporting automation",
      "ClickUp AI integration",
      "Asana AI assistant",
      "agency portfolio management",
      "automated client reports",
      "digital agency productivity tool",
      "AI for digital agency client reporting",
      "automate agency status reports AI",
      "ClickUp Asana AI assistant agency",
      "client portfolio management AI",
      "scale agency without hiring AI",
      "automated client status updates agency",
      "AI for managing multiple clients",
      "agency project management automation",
    ],
    breadcrumbName: "AI Assistant for Agency Owners",
    faqs: AGENCY_FAQS,
  },
};
