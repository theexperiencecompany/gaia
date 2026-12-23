"use client";

import Image from "next/image";
import FAQAccordion from "@/components/seo/FAQAccordion";
import ChatDemo from "@/features/landing/components/demo/founders-demo/ChatDemo";
import SectionHeader from "@/features/landing/components/demo/founders-demo/SectionHeader";
import { SalesSlackDemo } from "@/features/landing/components/demo/sales-demo/SalesSlackDemo";
import { SalesWorkflowsDemo } from "@/features/landing/components/demo/sales-demo/SalesWorkflowsDemo";
import {
  FOLLOW_UP_MESSAGES,
  MEETING_PREP_MESSAGES,
  PIPELINE_BRIEF_MESSAGES,
  SALES_PROACTIVE_MESSAGES,
} from "@/features/landing/components/demo/sales-demo/salesDemoConstants";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { PersonaHero } from "@/features/landing/components/sections/PersonaHero";
import { SALES_FAQS } from "@/features/landing/data/personaFaqs";

const SlackIcon = () => (
  <Image
    src="/images/icons/slack.svg"
    width={14}
    height={14}
    alt=""
    className="opacity-70"
  />
);

export default function SalesClient() {
  return (
    <div className="w-full">
      <PersonaHero
        audience="For Sales"
        title="You&apos;re paid to close deals."
        titleSecondLine="Not to update your CRM."
      >
        GAIA monitors your pipeline around the clock, spots deals about to go
        cold, and drafts follow-ups before you remember to check. Your CRM stays
        current without you touching it.
      </PersonaHero>

      {/* Section 1 — Proactive AI */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Proactive AI"
          headline="GAIA watches your pipeline while you sell."
          description="Stop losing deals because you forgot to follow up. GAIA monitors every open opportunity in your CRM, tracks email threads, and surfaces the deals that need your attention before they go cold."
          integrations={[
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "linkedin", label: "LinkedIn" },
            { id: "googlecalendar", label: "Calendar" },
            { id: "slack", label: "Slack" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={SALES_PROACTIVE_MESSAGES} minHeight={340} />
        </div>
      </section>

      {/* Section 2 — Pipeline Brief */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Pipeline Brief"
          headline="Know exactly which deals need you. Every morning."
          description="GAIA scans your HubSpot pipeline, email threads, and calendar before you start your day, then delivers one prioritized brief so you spend your first hour selling, not reviewing dashboards."
          integrations={[
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "googlecalendar", label: "Calendar" },
            { id: "linkedin", label: "LinkedIn" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={PIPELINE_BRIEF_MESSAGES} minHeight={380} />
        </div>
      </section>

      {/* Section 3 — Meeting Prep */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Meeting Prep"
          headline="Walk into every call prepared to close."
          description="You close, not scramble. Before each sales call, GAIA pulls your prospect's LinkedIn activity, recent email history, CRM context, and deal stage, and delivers a one-page brief so you walk in with an edge."
          integrations={[
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "linkedin", label: "LinkedIn" },
            { id: "googlecalendar", label: "Calendar" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={MEETING_PREP_MESSAGES} minHeight={420} />
        </div>
      </section>

      {/* Section 4 — Follow-Ups */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Follow-Ups"
          headline="No deal goes cold because you forgot."
          description="GAIA tracks every prospect interaction, spots deals going quiet, drafts personalized follow-ups, and queues them for your review. Your cadence never breaks."
          integrations={[
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "linkedin", label: "LinkedIn" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={FOLLOW_UP_MESSAGES} minHeight={380} />
        </div>
      </section>

      {/* Section 5 — Sales Ops (Slack) */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Sales Ops"
          labelIcon={<SlackIcon />}
          headline="Your whole pipeline. Answered in Slack."
          description="Ask @GAIA about any deal, any prospect, or your weekly quota in your Slack channel. It pulls from HubSpot, Gmail, and LinkedIn instantly, no CRM login required."
          integrations={[
            { id: "slack", label: "Slack" },
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "linkedin", label: "LinkedIn" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <SalesSlackDemo />
        </div>
      </section>

      {/* Section 6 — On Autopilot */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="On Autopilot"
          headline="Your pipeline review runs itself."
          description="Morning pipeline brief at 8am. Weekly deal reviews every Monday. Follow-up reminders on your cadence. Tell GAIA once, and it builds the workflow, connects HubSpot, Gmail, and Calendar, and runs every time. You never touch it again."
          integrations={[
            { id: "hubspot", label: "HubSpot" },
            { id: "gmail", label: "Gmail" },
            { id: "googlecalendar", label: "Calendar" },
            { id: "linkedin", label: "LinkedIn" },
            { id: "slack", label: "Slack" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <SalesWorkflowsDemo />
        </div>
      </section>

      {/* FAQ */}
      <section className="mx-auto w-full max-w-3xl px-6 py-20 sm:py-28">
        <h2 className="mb-2 text-center font-serif text-4xl font-normal text-ink-strong sm:text-5xl">
          Frequently asked questions
        </h2>
        <p className="mb-10 text-center text-ink-muted">
          Everything you need to know about GAIA for sales.
        </p>
        <FAQAccordion faqs={SALES_FAQS} />
      </section>

      <FinalSection />
    </div>
  );
}
