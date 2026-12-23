/** Use-case titles lead with the searched task and fit the snippet; descriptions say what runs, where and when. */
import type { Metadata } from "next";
import { describe, expect, it } from "vitest";

import { generateUseCaseMetadata } from "@/utils/seoUtils";
import {
  generateUseCaseDescription,
  generateUseCaseTitle,
} from "@/utils/useCaseMeta";
import { template } from "./fixtures/template";

const GMAIL = { id: "gmail", name: "Gmail" };
const CALENDAR = { id: "googlecalendar", name: "Google Calendar" };

const INBOX_TRIAGE = template({
  title: "Inbox Triage",
  summary:
    "Daily digest: triages the last day's emails and makes tasks for action items.",
  apps: [GMAIL],
  slug: "inbox-triage",
});

const MEETING_BRIEFING = template({
  title: "Meeting Briefing",
  summary: "Researches attendees and prepares a briefing before each meeting.",
  apps: [CALENDAR, GMAIL],
  trigger: {
    kind: "event",
    cron: null,
    trigger_name: "calendar_event_starting_soon",
  },
  slug: "meeting-briefing",
});

const LONG_TITLE = template({
  title:
    "Weekly Cross-Team Engineering Retrospective and Planning Digest for Leads",
  apps: [{ id: "github", name: "GitHub" }, CALENDAR],
});

/** The title as rendered: the /use-cases layout drops the root template, so only an absolute title is shown as built. */
function renderedTitle(metadataTitle: Metadata["title"]): string {
  if (
    metadataTitle &&
    typeof metadataTitle === "object" &&
    "absolute" in metadataTitle
  ) {
    return metadataTitle.absolute;
  }
  throw new Error(`use-case title is not absolute: ${String(metadataTitle)}`);
}

describe("generateUseCaseTitle", () => {
  it("leads with 'AI <task>' and names the apps it uses", () => {
    expect(generateUseCaseTitle(template())).toBe(
      "AI Rent Reminder: Automated Workflow",
    );
    expect(generateUseCaseTitle(INBOX_TRIAGE)).toBe(
      "AI Inbox Triage with Gmail",
    );
    expect(generateUseCaseTitle(MEETING_BRIEFING)).toBe(
      "AI Meeting Briefing with Google Calendar and Gmail",
    );
  });

  it("does not double an AI or Workflow already in the title", () => {
    const title = generateUseCaseTitle(
      template({ title: "AI Morning Workflow" }),
    );
    expect(title).toBe("AI Morning Workflow");
  });

  it("renders within 60 characters including the brand suffix", () => {
    for (const input of [
      template(),
      INBOX_TRIAGE,
      MEETING_BRIEFING,
      LONG_TITLE,
    ]) {
      const rendered = renderedTitle(generateUseCaseMetadata(input).title);
      expect(rendered.length, rendered).toBeLessThanOrEqual(60);
    }
    expect(renderedTitle(generateUseCaseMetadata(INBOX_TRIAGE).title)).toBe(
      "AI Inbox Triage with Gmail | GAIA",
    );
  });

  it("picks a longer candidate over one too short to describe the page", () => {
    const shortTitle = template({
      title: "Plan",
    });
    const rendered = renderedTitle(generateUseCaseMetadata(shortTitle).title);
    expect(rendered.length, rendered).toBeGreaterThanOrEqual(30);
    expect(rendered.length, rendered).toBeLessThanOrEqual(60);
  });

  it("trims a title too long for the snippet at a word, without the suffix", () => {
    const rendered = renderedTitle(generateUseCaseMetadata(LONG_TITLE).title);
    expect(rendered.length).toBeLessThanOrEqual(60);
    expect(rendered).not.toContain("| GAIA");
    expect(`AI ${LONG_TITLE.title}`.startsWith(rendered)).toBe(true);
  });
});

describe("generateUseCaseDescription", () => {
  it("adds the apps and when it runs to the short summary, within the snippet", () => {
    expect(generateUseCaseDescription(template())).toBe(
      "A heads-up three days before month-end, so rent is never late. Runs on a schedule. Add it to your GAIA from this page.",
    );
    expect(generateUseCaseDescription(MEETING_BRIEFING)).toContain(
      "A GAIA workflow using Google Calendar and Gmail.",
    );
    for (const input of [template(), INBOX_TRIAGE, MEETING_BRIEFING]) {
      const desc = generateUseCaseDescription(input);
      expect(desc.length, desc).toBeGreaterThanOrEqual(110);
      expect(desc.length, desc).toBeLessThanOrEqual(160);
    }
  });

  it("says one with nothing to start it runs when you need it", () => {
    expect(generateUseCaseDescription(template({ trigger: null }))).toContain(
      "Run it whenever you need it.",
    );
  });

  it("trims a summary longer than the snippet at a word with an ellipsis", () => {
    const desc = generateUseCaseDescription(
      template({ summary: "word ".repeat(60) }),
    );
    expect(desc.length).toBeLessThanOrEqual(160);
    expect(desc.endsWith("word…")).toBe(true);
  });
});
