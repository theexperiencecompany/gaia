import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  FeatureDetailMessage,
  FeatureDetailPageNoDeps,
  type FeatureDetailProps,
} from "../src/pages/marketing/FeatureDetailPage";

/**
 * `/features/email` is the first slug whose demo is ported, so this is the
 * page the pixel gate compares. The tests pin the settled hero (wallpaper,
 * eyebrow colour, CTA), the four sections, the email transcript's resting
 * rows, the related cards and the accordion's first-open state.
 */

const PROPS: FeatureDetailProps = {
  category: "Productivity",
  categoryColor: { icon: "#22c55e", bg: "rgba(34,197,94,0.12)" },
  title: "Email",
  headline: "Inbox zero, with AI doing the work.",
  subheadline:
    "GAIA reads your inbox, summarizes threads, drafts replies in your tone, and handles bulk operations, so you spend minutes on email, not hours.",
  benefits: [
    {
      icon: "FilterIcon",
      title: "AI triage",
      description:
        "GAIA scans, flags important emails, and summarizes threads so you know what needs attention.",
    },
    {
      icon: "Edit01Icon",
      title: "Tone-matched drafts",
      description:
        "Tell GAIA what to say; it writes it in your style with length and formality controls.",
    },
    {
      icon: "CheckListIcon",
      title: "Bulk operations",
      description:
        "Mark, archive, star, and delete dozens of emails through a single conversation instruction.",
    },
  ],
  howItWorks: [
    {
      number: "01",
      title: "Connect Gmail with one-click OAuth",
      description:
        "GAIA requests read and send permissions. No API keys or manual config required.",
    },
    {
      number: "02",
      title: "Ask GAIA to triage, summarize, or respond",
      description:
        "Describe what to do: 'summarize my unread emails' or 'reply to John saying I'll follow up Friday.'",
    },
    {
      number: "03",
      title: "Review drafts and approve before sending",
      description:
        "GAIA shows the draft inline. Confirm, edit, or discard before anything is sent.",
    },
  ],
  useCases: [
    {
      title: "Inbox zero on a Monday morning",
      description:
        "Ask GAIA to summarize all unread emails, flag the urgent ones, and archive everything older than 7 days. Done in under two minutes.",
    },
    {
      title: "Bulk reply to event RSVPs",
      description:
        "Ask GAIA to reply 'yes' to all pending calendar invites from this week. It reads each thread, drafts the response, and sends after a single confirmation.",
    },
    {
      title: "Follow-up reminders from sent emails",
      description:
        "Ask GAIA to scan sent mail for emails with no reply in over 5 days and create follow-up tasks for each one.",
    },
  ],
  faqs: [
    {
      question: "Does GAIA work with multiple Gmail accounts?",
      answer:
        "Yes. Connect multiple Gmail accounts and GAIA treats them as separate inboxes, drafting and sending from the correct account.",
    },
    {
      question: "Can GAIA send emails without my approval?",
      answer:
        "Not by default. GAIA drafts and shows a preview first. Auto-send can be enabled per workflow for specific automated use cases.",
    },
  ],
  related: [
    {
      slug: "calendar",
      title: "Calendar",
      tagline: "Schedule, reschedule, and prep for meetings with AI",
      icon: "Calendar02Icon",
      iconColor: "#22c55e",
      iconBg: "rgba(34,197,94,0.12)",
    },
    {
      slug: "todos",
      title: "Tasks & Todos",
      tagline: "Smart task management that understands natural language",
      icon: "CheckListIcon",
      iconColor: "#22c55e",
      iconBg: "rgba(34,197,94,0.12)",
    },
    {
      slug: "proactive-ai",
      title: "Proactive AI",
      tagline: "Briefings and actions delivered before you even ask",
      icon: "Notification01Icon",
      iconColor: "#a855f7",
      iconBg: "rgba(168,85,247,0.12)",
    },
  ],
  demoComponent: "email",
  hero: {
    src: "/images/wallpapers/bands_gradient_1.webp",
    width: 1536,
    height: 1024,
  },
};

it.effect(
  "the page starts with the first answer open and asks for nothing",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(FeatureDetailPageNoDeps, PROPS);

      assert.strictEqual(
        story.model.openQuestion,
        PROPS.faqs?.[0]?.question ?? null,
      );
      assert.deepStrictEqual(story.queryInfo, []);
    }),
);

it.effect("resting render: the hero, its wallpaper, back link and CTA", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FeatureDetailPageNoDeps, PROPS);

    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.webp"))
      .toHaveAttribute("width", "1536");
    scene
      .expect(Locator.attr("src", "/images/wallpapers/bands_gradient_1.webp"))
      .toHaveAttribute("class", /absolute inset-0 h-full w-full object-cover/);

    scene
      .expect(HtmlLocator.role("link", { name: /All features/ }))
      .toHaveAttribute("href", "/features");
    scene
      .expect(
        Locator.attr(
          "class",
          "text-xs uppercase tracking-widest mb-4 font-medium",
        ),
      )
      .toHaveAttribute("style", "color:#22c55e");
    scene
      .expect(HtmlLocator.role("heading", { level: 1 }))
      .toHaveText("Inbox zero, with AI doing the work.");
    scene
      .expect(
        Locator.text(
          "GAIA reads your inbox, summarizes threads, drafts replies in your tone, and handles bulk operations, so you spend minutes on email, not hours.",
        ),
      )
      .toExist();

    scene
      .expect(HtmlLocator.role("link", { name: "Get started" }))
      .toHaveAttribute("href", "/signup");
    scene
      .expect(HtmlLocator.role("button", { name: "Get started" }))
      .toHaveAttribute("style", /linear-gradient\(to bottom, #444, #000\)/);
  }),
);

it.effect("resting render: the settled email transcript", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(FeatureDetailPageNoDeps, PROPS);

    scene
      .expect(
        Locator.attr(
          "class",
          "flex h-full flex-col overflow-hidden rounded-3xl bg-zinc-900 p-3 sm:p-5 text-left",
        ),
      )
      .toHaveAttribute("style", "min-height:280px");

    scene
      .expect(
        Locator.text(
          "Summarize my top 3 unread emails and draft a reply to the most urgent one",
        ),
      )
      .toHaveAttribute(
        "class",
        "imessage-bubble imessage-from-me select-none text-sm",
      );
    scene.expect(Locator.text("Used 2 tools")).toExist();
    scene.expect(Locator.text("Top 3 unread emails")).toExist();
    scene.expect(Locator.text("Sequoia Capital")).toExist();
    scene.expect(Locator.text("Urgent")).toHaveCount(2);
    scene
      .expect(
        Locator.text(
          "The most urgent is from Sequoia: they want to schedule a Series A call next week. I've drafted a reply for you.",
        ),
      )
      .toHaveAttribute(
        "class",
        "imessage-bubble imessage-from-them text-white",
      );
    scene.expect(Locator.text("Draft reply ready to send")).toExist();
    scene
      .expect(Locator.text("sarah.chen@sequoiacap.com"))
      .toHaveAttribute("class", "text-sm text-zinc-200");

    // The transparent "thinking" row is gone once the transcript settles.
    scene.expect(Locator.attr("aria-label", "Thinking")).toHaveCount(0);
    // The page's only images: hero, the gmail logo in each tool row and card
    // header, and the bot avatar.
    scene.expect(Locator.tag("img")).toHaveCount(1 + 2 + 2 + 1);
  }),
);

it.effect(
  "resting render: capabilities, steps, use cases and related cards",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(FeatureDetailPageNoDeps, PROPS);

      scene
        .expect(
          HtmlLocator.role("heading", {
            level: 2,
            name: "Key capabilities",
          }),
        )
        .toHaveText("Key capabilities");
      scene.expect(Locator.text("What makes Email powerful.")).toExist();
      scene
        .expect(
          Locator.attr(
            "class",
            "rounded-xl p-2 w-9 h-9 mb-4 flex items-center justify-center",
          ),
        )
        .toHaveCount(6);
      scene
        .expect(Locator.attr("style", "background:rgba(34,197,94,0.12)"))
        .toHaveCount(5);

      scene
        .expect(
          HtmlLocator.role("heading", { name: "Three steps to get started." }),
        )
        .toExist();
      scene
        .expect(Locator.text("01"))
        .toHaveAttribute("class", "text-4xl font-mono text-zinc-700");

      scene
        .expect(HtmlLocator.role("heading", { name: "How teams use this." }))
        .toExist();
      scene.expect(Locator.text("Inbox zero on a Monday morning")).toExist();

      scene
        .expect(
          HtmlLocator.role("link", {
            name: /Calendar Schedule, reschedule/,
          }),
        )
        .toHaveAttribute("href", "/features/calendar");
      scene
        .expect(HtmlLocator.role("link", { name: /Proactive AI Briefings/ }))
        .toHaveAttribute("href", "/features/proactive-ai");
      scene
        .expect(Locator.text("Combine these with Email for more power."))
        .toExist();
    }),
);

it.effect(
  "resting render: the FAQ's first answer is open, the rest closed",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(FeatureDetailPageNoDeps, PROPS);

      scene
        .expect(
          HtmlLocator.role("button", {
            name: /Does GAIA work with multiple Gmail accounts/,
          }),
        )
        .toHaveAttribute("aria-expanded", "true");
      scene
        .expect(
          Locator.text(
            "Yes. Connect multiple Gmail accounts and GAIA treats them as separate inboxes, drafting and sending from the correct account.",
          ),
        )
        .toExist();
      scene
        .expect(
          HtmlLocator.role("button", {
            name: /Can GAIA send emails without my approval/,
          }),
        )
        .toHaveAttribute("aria-expanded", "false");
      scene.expect(Locator.attr("data-slot", "content")).toHaveCount(2);
    }),
);

it.effect("the accordion closes the open answer and opens another", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(FeatureDetailPageNoDeps, PROPS);

    story.send(
      FeatureDetailMessage.PressedQuestion({
        question: PROPS.faqs?.[0]?.question ?? "",
      }),
    );
    assert.strictEqual(story.model.openQuestion, null);

    story.send(
      FeatureDetailMessage.PressedQuestion({
        question: PROPS.faqs?.[1]?.question ?? "",
      }),
    );
    assert.strictEqual(
      story.model.openQuestion,
      PROPS.faqs?.[1]?.question ?? null,
    );
    story.expectNone();
  }),
);
