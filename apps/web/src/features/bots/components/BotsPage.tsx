"use client";

import Image from "next/image";
import Link from "next/link";
import { LinkButton } from "@/components/shared/LinkButton";
import { PageGaia } from "@/components/shared/PageGaia";
import CopyButton from "@/components/ui/CopyButton";
import type { BotConfig } from "../constants";
import { useBotCards } from "../hooks/useBotCards";
import { BOT_PLATFORM_REACH } from "../pageContent";
import BotsGuide from "./BotsGuide";

function BotRow({
  id,
  icon,
  name,
  description,
  primaryAction,
  secondaryAction,
  setupCommand,
}: Readonly<BotConfig>) {
  return (
    <li className="flex flex-col gap-5 py-7 lg:flex-row lg:items-center lg:gap-6">
      <Image
        src={icon}
        alt=""
        width={256}
        height={256}
        className="size-14 shrink-0 object-contain"
      />
      <div className="flex-1">
        <h2 className="text-xl font-semibold text-ink-strong">{name}</h2>
        <p className="mt-1 max-w-xl text-pretty text-ink-muted">
          {description}
        </p>
        <p className="mt-1 max-w-xl text-pretty text-ink-muted">
          {BOT_PLATFORM_REACH[id]}
        </p>
        {setupCommand && (
          <div className="mt-4 flex max-w-xl flex-col gap-2">
            <p className="text-sm text-ink-muted">
              Not set up on this instance. On the server, run:
            </p>
            <div className="flex w-full items-center gap-2 rounded-lg bg-tint py-1 pr-1 pl-3 text-ink">
              <code className="min-w-0 flex-1 truncate font-mono text-xs">
                {setupCommand}
              </code>
              <CopyButton textToCopy={setupCommand} variant="ghost" />
            </div>
          </div>
        )}
      </div>
      <div className="flex shrink-0 flex-wrap gap-2 lg:justify-end">
        {secondaryAction && (
          <LinkButton
            href={secondaryAction.href}
            target={secondaryAction.external ? "_blank" : "_self"}
            rel={secondaryAction.external ? "noopener noreferrer" : undefined}
            variant="default-soft"
          >
            {secondaryAction.label}
          </LinkButton>
        )}
        {primaryAction && (
          <LinkButton
            href={primaryAction.href}
            target={primaryAction.external ? "_blank" : "_self"}
            rel={primaryAction.external ? "noopener noreferrer" : undefined}
            variant="primary"
          >
            {primaryAction.label}
          </LinkButton>
        )}
      </div>
    </li>
  );
}

export default function BotsPage() {
  const bots = useBotCards();
  return (
    <div className="relative flex min-h-screen w-full flex-col items-center">
      <section className="relative z-10 flex w-full max-w-5xl flex-col items-center gap-3 px-6 pb-8 pt-24 sm:pt-32">
        <PageGaia pose="chats" />
        <div className="flex flex-col items-center gap-3">
          <h1 className="title-page mt-2 text-center">
            Your AI, Where You Already Work
          </h1>
          <p className="max-w-xl text-center text-lg text-ink-muted">
            Chat, delegate tasks, and get answers, right inside Discord,
            Telegram, Slack, WhatsApp, or iMessage.
          </p>
          <Link
            href="/ai-assistant-whatsapp-telegram-imessage"
            className="text-balance text-center text-sm text-ink-muted underline underline-offset-4 hover:text-ink"
          >
            What GAIA can do on WhatsApp, Telegram and iMessage
          </Link>
        </div>
      </section>

      <section className="relative z-10 mx-auto flex w-full max-w-6xl flex-col gap-4 px-3 pb-16 pt-4 sm:px-6">
        <ul className="divide-y divide-line rounded-[2.75rem] bg-panel px-6 py-2 sm:px-10">
          {bots.map((bot) => (
            <BotRow key={bot.id} {...bot} />
          ))}
        </ul>
        <BotsGuide />
      </section>
    </div>
  );
}
