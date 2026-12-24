"use client";

import Image from "next/image";
import FAQAccordion from "@/components/seo/FAQAccordion";
import ChatDemo from "@/features/landing/components/demo/founders-demo/ChatDemo";
import SectionHeader from "@/features/landing/components/demo/founders-demo/SectionHeader";
import { SoftwareDevSlackDemo } from "@/features/landing/components/demo/software-dev-demo/SoftwareDevSlackDemo";
import { SoftwareDevWorkflowsDemo } from "@/features/landing/components/demo/software-dev-demo/SoftwareDevWorkflowsDemo";
import {
  INCIDENT_MESSAGES,
  PR_MESSAGES,
  PROACTIVE_MESSAGES,
  STANDUP_MESSAGES,
} from "@/features/landing/components/demo/software-dev-demo/softwareDevDemoConstants";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { PersonaHero } from "@/features/landing/components/sections/PersonaHero";
import { SOFTWARE_DEV_FAQS } from "@/features/landing/data/personaFaqs";

const SlackIcon = () => (
  <Image
    src="/images/icons/slack.svg"
    width={14}
    height={14}
    alt=""
    className="opacity-70"
  />
);

export default function SoftwareDevClient() {
  return (
    <div className="w-full">
      <PersonaHero
        audience="For Developers"
        title="Ship code."
        titleSecondLine="Not status updates."
      >
        GAIA monitors GitHub, Linear, and Slack in the background, triages what
        needs you, handles the rest, and delivers your standup before your first
        commit.
      </PersonaHero>

      {/* Section 1: Proactive AI */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Proactive AI"
          headline="GAIA works while you ship."
          description="Stop losing deep work sessions to GitHub noise, stale tickets, and Slack threads you should have seen hours ago. GAIA runs silently in the background: it surfaces what actually matters, handles the rest, and reports back when you surface."
          integrations={[
            { id: "github", label: "GitHub" },
            { id: "linear", label: "Linear" },
            { id: "slack", label: "Slack" },
            { id: "gmail", label: "Gmail" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={PROACTIVE_MESSAGES} minHeight={340} />
        </div>
      </section>

      {/* Section 2: Daily Standup */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Daily Standup"
          headline="Your standup, written before your first commit."
          description="Every morning GAIA compiles your merged PRs, completed Linear tickets, and blocked work from GitHub and Slack, then formats it as a ready-to-post standup update. Just show up to standup."
          integrations={[
            { id: "github", label: "GitHub" },
            { id: "linear", label: "Linear" },
            { id: "slack", label: "Slack" },
            { id: "googlecalendar", label: "Calendar" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={STANDUP_MESSAGES} minHeight={380} />
        </div>
      </section>

      {/* Section 3: PR Review */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="PR Review"
          headline="No PR goes stale on your watch."
          description="GAIA tracks every open PR across your repositories, flags reviews going cold, and summarizes what changed, so you unblock your team in 2 minutes, not 20."
          integrations={[
            { id: "github", label: "GitHub" },
            { id: "slack", label: "Slack" },
            { id: "linear", label: "Linear" },
            { id: "notion", label: "Notion" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={PR_MESSAGES} minHeight={400} />
        </div>
      </section>

      {/* Section 4: Team Q&A */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Team Q&A"
          labelIcon={<SlackIcon />}
          headline="Your team gets answers in Slack. Without pulling you in."
          description="Ask @GAIA anything in your Slack channel and it answers from GitHub, Linear, Notion, and your docs, instantly. No DMs, no interruptions, no meetings about meetings."
          integrations={[
            { id: "slack", label: "Slack" },
            { id: "github", label: "GitHub" },
            { id: "linear", label: "Linear" },
            { id: "notion", label: "Notion" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <SoftwareDevSlackDemo />
        </div>
      </section>

      {/* Section 5: Incident Response */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="Incident Response"
          headline="First to know. Never the last to respond."
          description="GAIA monitors Sentry errors, GitHub alerts, and Datadog anomalies, then pages you in Slack the moment something breaks, with context already pulled so you can triage in seconds."
          integrations={[
            { id: "github", label: "GitHub" },
            { id: "slack", label: "Slack" },
            { id: "sentry", label: "Sentry" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <ChatDemo messages={INCIDENT_MESSAGES} minHeight={340} />
        </div>
      </section>

      {/* Section 6: On Autopilot */}
      <section className="flex flex-col items-center px-6 py-20 text-center sm:py-28">
        <SectionHeader
          label="On Autopilot"
          headline="Set it once. It ships while you sleep."
          description="Daily standup at 9am. Weekly sprint reports. PR review reminders every 24 hours. Tell GAIA once, and it builds the workflow, connects the tools, and runs every time. You never touch it again."
          integrations={[
            { id: "github", label: "GitHub" },
            { id: "linear", label: "Linear" },
            { id: "slack", label: "Slack" },
            { id: "googlecalendar", label: "Calendar" },
          ]}
        />
        <div className="w-full max-w-3xl">
          <SoftwareDevWorkflowsDemo />
        </div>
      </section>

      {/* FAQ */}
      <section className="mx-auto w-full max-w-3xl px-6 py-20 sm:py-28">
        <h2 className="mb-2 text-center font-serif text-4xl font-normal text-ink-strong sm:text-5xl">
          Frequently asked questions
        </h2>
        <p className="mb-10 text-center text-ink-muted">
          Everything you need to know about GAIA for developers.
        </p>
        <FAQAccordion faqs={SOFTWARE_DEV_FAQS} />
      </section>

      <FinalSection />
    </div>
  );
}
