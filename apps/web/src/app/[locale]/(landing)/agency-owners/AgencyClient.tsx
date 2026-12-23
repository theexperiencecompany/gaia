"use client";

import Image from "next/image";
import FAQAccordion from "@/components/seo/FAQAccordion";
import { AgencySlackDemo } from "@/features/landing/components/demo/agency-demo/AgencySlackDemo";
import { AgencyWorkflowsDemo } from "@/features/landing/components/demo/agency-demo/AgencyWorkflowsDemo";
import {
  AGENCY_PROACTIVE_MESSAGES,
  BD_PIPELINE_MESSAGES,
  CLIENT_REPORT_MESSAGES,
  PORTFOLIO_BRIEF_MESSAGES,
} from "@/features/landing/components/demo/agency-demo/agencyDemoConstants";
import ChatDemo from "@/features/landing/components/demo/founders-demo/ChatDemo";
import SectionHeader from "@/features/landing/components/demo/founders-demo/SectionHeader";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { PersonaHero } from "@/features/landing/components/sections/PersonaHero";
import { AGENCY_FAQS } from "@/features/landing/data/personaFaqs";

const SlackIcon = () => (
  <Image
    src="/images/icons/slack.svg"
    width={14}
    height={14}
    alt=""
    className="opacity-70"
  />
);

export default function AgencyClient() {
  return (
    <div className="w-full">
      <PersonaHero
        audience="For Agency Owners"
        title="Run 10 clients"
        titleSecondLine="without losing your mind."
      >
        GAIA monitors your client portfolio, writes the status reports, and
        keeps your pipeline moving, while you focus on the work that actually
        grows the agency.
      </PersonaHero>

      {/* Section 1: Proactive AI */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Proactive AI"
          headline="GAIA runs your operations. You run your agency."
          description="Client updates, project blockers, overdue invoices, and new business leads: GAIA monitors it all across your portfolio. It surfaces what needs a decision and handles everything else, so you spend your week doing billable work, not chasing status."
          integrations={[
            { id: "gmail", label: "Gmail" },
            { id: "slack", label: "Slack" },
            { id: "clickup", label: "ClickUp" },
            { id: "asana", label: "Asana" },
            { id: "hubspot", label: "HubSpot" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={AGENCY_PROACTIVE_MESSAGES} />
        </div>
      </section>

      {/* Section 2: Portfolio Brief */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Portfolio Brief"
          headline="Every client, at a glance. Every morning."
          description="GAIA scans your project management tools, email, and calendar across every active engagement, then delivers one daily brief with portfolio health, upcoming deadlines, and at-risk projects. No dashboard surfing, no status Slack messages."
          integrations={[
            { id: "clickup", label: "ClickUp" },
            { id: "asana", label: "Asana" },
            { id: "gmail", label: "Gmail" },
            { id: "googlecalendar", label: "Calendar" },
            { id: "slack", label: "Slack" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={PORTFOLIO_BRIEF_MESSAGES} />
        </div>
      </section>

      {/* Section 3: Client Reports */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Client Reports"
          headline="Reports that write themselves. On schedule."
          description="Every week, GAIA pulls project progress from ClickUp or Asana, compiles the key metrics, and drafts the client status report in your agency's format. Consistent, professional, every time."
          integrations={[
            { id: "clickup", label: "ClickUp" },
            { id: "asana", label: "Asana" },
            { id: "gmail", label: "Gmail" },
            { id: "googlesheets", label: "Sheets" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={CLIENT_REPORT_MESSAGES} />
        </div>
      </section>

      {/* Section 4: Business Development */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Business Development"
          headline="Your pipeline doesn't stop when delivery gets busy."
          description="GAIA triages inbound leads, researches prospects from LinkedIn and Perplexity, and drafts initial responses, so your new business development keeps moving even during your heaviest delivery weeks."
          integrations={[
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "linkedin", label: "LinkedIn" },
            { id: "perplexity", label: "Perplexity" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={BD_PIPELINE_MESSAGES} />
        </div>
      </section>

      {/* Section 5: Ops in Slack */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Ops in Slack"
          labelIcon={<SlackIcon />}
          headline="Your whole agency. Answered in Slack."
          description="Ask @GAIA about any client, any project status, or any deadline from your Slack channel. It answers from ClickUp, Asana, Gmail, and HubSpot instantly. No tool-switching, no chasing updates."
          integrations={[
            { id: "slack", label: "Slack" },
            { id: "clickup", label: "ClickUp" },
            { id: "asana", label: "Asana" },
            { id: "gmail", label: "Gmail" },
            { id: "hubspot", label: "HubSpot" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <AgencySlackDemo />
        </div>
      </section>

      {/* Section 6: On Autopilot */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="On Autopilot"
          headline="Tell GAIA once. It runs your agency every week."
          description="Weekly client reports every Friday. Portfolio brief every Monday morning. BD pipeline review every Thursday. Tell GAIA once: it connects ClickUp, Gmail, and your sheets, and delivers every time. You never build another status email from scratch."
          integrations={[
            { id: "clickup", label: "ClickUp" },
            { id: "gmail", label: "Gmail" },
            { id: "googlesheets", label: "Sheets" },
            { id: "slack", label: "Slack" },
            { id: "hubspot", label: "HubSpot" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <AgencyWorkflowsDemo />
        </div>
      </section>

      {/* FAQ */}
      <section className="mx-auto w-full max-w-3xl px-6 py-20 sm:py-28">
        <h2 className="mb-2 text-center font-serif text-4xl font-normal text-ink-strong sm:text-5xl">
          Frequently asked questions
        </h2>
        <p className="mb-10 text-center text-ink-muted">
          Everything you need to know about GAIA for agency owners.
        </p>
        <FAQAccordion faqs={AGENCY_FAQS} />
      </section>

      <FinalSection />
    </div>
  );
}
