"use client";

import { TOOL_FIXTURES } from "@shared/chat/fixtures";
import type { JSX } from "react";
import ErrorBoundary from "@/components/shared/ErrorBoundary";
import { BASE_MESSAGE_SCHEMA } from "@/config/registries/baseMessageRegistry";
import ChatBubbleBot from "@/features/chat/components/bubbles/bot/ChatBubbleBot";
import ChatBubbleUser from "@/features/chat/components/bubbles/user/ChatBubbleUser";
import DummyComposer from "@/features/landing/components/demo/DummyComposer";
import { ThemeTweaker } from "@/features/theme-tweaker/ThemeTweaker";
import GalleryToolCard from "../tool-gallery/[tool]/GalleryToolCard";

const SENT_AT = "2026-12-22T09:30:00Z";
const noop = () => undefined;

const MARKDOWN_REPLY = [
  "Here's the short version. **Three things need you today**, and the rest can wait.",
  "",
  "1. Reply to Priya about the *Q1 budget*",
  "2. Approve the [launch checklist](https://heygaia.io)",
  "3. Move the 4pm call, because it overlaps with `design review`",
  "",
  "> The venue holds your booking until Friday.",
  "",
  "| Task | Owner | Due |",
  "| --- | --- | --- |",
  "| Budget reply | You | Today |",
  "| Checklist | Sam | Tomorrow |",
  "",
  "```python",
  "def remind(task: str) -> str:",
  '    return f"Don\'t forget: {task}"',
  "```",
].join("\n");

function Bot({
  id,
  text,
}: Readonly<{ id: string; text: string }>): JSX.Element {
  return (
    <ChatBubbleBot
      {...BASE_MESSAGE_SCHEMA}
      message_id={id}
      text={text}
      bubbles={[text]}
      date={SENT_AT}
      setOpenImage={noop}
      setImageData={noop}
    />
  );
}

/** A chat holding every message style and tool card, with the palette editable beside it. */
export default function SeededChat(): JSX.Element {
  return (
    <div className="flex h-screen bg-page">
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex-1 space-y-6 overflow-y-auto px-6 py-8">
          <div className="mx-auto max-w-3xl space-y-6">
            <ChatBubbleUser
              {...BASE_MESSAGE_SCHEMA}
              message_id="theme-user-1"
              text="What do I need to do today?"
              date={SENT_AT}
            />
            <Bot id="theme-bot-1" text={MARKDOWN_REPLY} />
            {TOOL_FIXTURES.map((fixture, index) => (
              <section
                key={`${fixture.toolName}-${fixture.label}`}
                data-fixture={fixture.label}
                className="space-y-4"
              >
                <ChatBubbleUser
                  {...BASE_MESSAGE_SCHEMA}
                  message_id={`theme-user-tool-${index}`}
                  text={`Show me ${fixture.label.toLowerCase()}`}
                  date={SENT_AT}
                />
                <ErrorBoundary>
                  <GalleryToolCard fixture={fixture} />
                </ErrorBoundary>
              </section>
            ))}
          </div>
        </div>
        <div className="mx-auto w-full max-w-3xl px-6 pb-6">
          <DummyComposer />
        </div>
      </div>
      <ThemeTweaker />
    </div>
  );
}
