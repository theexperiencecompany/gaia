"use client";

import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import { AppIcon } from "../../tasks/AppIcon";
import { GaiaMark, TaskIconTile } from "../../tasks/TaskIconTile";
import type { Template } from "../templateModel";

export interface CollectionData {
  id: string;
  title: string;
  templates: Template[];
  apps: string[];
}

/** Each area's light: a hue it is recognised by, used only as glow, never as text. */
const GLOW: Record<string, string> = {
  work: "from-sky-500/35 via-sky-500/10",
  personal: "from-amber-400/30 via-rose-400/10",
  school: "from-violet-500/35 via-fuchsia-500/10",
};

/** What GAIA would actually send you from each area, as the message itself. */
const OUTCOME: Record<string, { line: string; detail: string }> = {
  work: {
    line: "Your inbox is sorted.",
    detail: "3 need a reply. Your 2 PM is prepped.",
  },
  personal: {
    line: "Rent is due Friday.",
    detail: "Groceries for this week's meals are listed.",
  },
  school: {
    line: "Exam in 12 days.",
    detail: "Your revision pack is ready in Notion.",
  },
};

function Tile({
  onOpen,
  label,
  children,
}: {
  onOpen: () => void;
  label: string;
  children: ReactNode;
}) {
  return (
    <GaiaButton
      variant="card"
      shape="card"
      inset="none"
      aria-label={label}
      onPress={onOpen}
      className="h-full w-full min-w-0 overflow-hidden text-left"
    >
      <span className="relative flex h-72 w-full min-w-0 flex-col whitespace-normal">
        {children}
      </span>
    </GaiaButton>
  );
}

function Name({ title, count }: { title: string; count: number }) {
  return (
    <span className="relative mt-auto block px-6 pb-6">
      <span className="block text-[22px] font-semibold tracking-[-0.02em] text-white">
        {title}
      </span>
      <span className="block text-[13px] text-zinc-400">
        {count} automations
      </span>
    </span>
  );
}

/** A. Glow: the area's colour as light from above, its apps floating in it on glass. */
export function GlowTile({
  data,
  onOpen,
}: {
  data: CollectionData;
  onOpen: () => void;
}) {
  return (
    <Tile onOpen={onOpen} label={data.title}>
      <span
        className={cn(
          "absolute inset-0 bg-gradient-to-b to-transparent",
          GLOW[data.id],
        )}
      />
      <span className="relative flex flex-1 items-center justify-center gap-3">
        {(data.apps.length > 0 ? data.apps.slice(0, 4) : ["gaia"]).map(
          (id, index) => (
            <span
              key={id}
              className={cn(
                "flex size-14 items-center justify-center rounded-2xl bg-white/10 shadow-lg shadow-black/30 backdrop-blur-md",
                index % 2 === 1 && "-translate-y-3",
              )}
            >
              {id === "gaia" ? (
                <GaiaMark size={28} />
              ) : (
                <AppIcon id={id} size={28} />
              )}
            </span>
          ),
        )}
      </span>
      <Name title={data.title} count={data.templates.length} />
    </Tile>
  );
}

/** B. Outcome: the message GAIA would send you from this part of life, before anything else. */
export function OutcomeTile({
  data,
  onOpen,
}: {
  data: CollectionData;
  onOpen: () => void;
}) {
  const outcome = OUTCOME[data.id];
  return (
    <Tile onOpen={onOpen} label={data.title}>
      <span
        className={cn(
          "absolute inset-0 bg-gradient-to-br to-transparent opacity-60",
          GLOW[data.id],
        )}
      />
      <span className="relative flex flex-1 items-center px-6">
        <span className="flex w-full items-start gap-3 rounded-2xl bg-zinc-950/70 p-4 shadow-xl shadow-black/40 backdrop-blur">
          <span className="mt-0.5 shrink-0">
            <GaiaMark size={22} />
          </span>
          <span className="min-w-0">
            <span className="block text-[15px] font-medium text-zinc-50">
              {outcome.line}
            </span>
            <span className="block text-[13px] leading-5 text-zinc-400">
              {outcome.detail}
            </span>
          </span>
        </span>
      </span>
      <Name title={data.title} count={data.templates.length} />
    </Tile>
  );
}

/** C. Stack: its first three automations, fanned like cards in a hand. */
export function StackTile({
  data,
  onOpen,
}: {
  data: CollectionData;
  onOpen: () => void;
}) {
  const fan = [
    "-rotate-[8deg] translate-y-3 opacity-80",
    "z-10 -translate-y-1",
    "rotate-[8deg] translate-y-3 opacity-80",
  ];
  return (
    <Tile onOpen={onOpen} label={data.title}>
      <span className="relative flex flex-1 items-center justify-center">
        {data.templates.slice(0, 3).map((template, index) => (
          <span
            key={template.data.id}
            className={cn(
              "-mx-3 flex w-32 shrink-0 flex-col gap-2 rounded-2xl bg-zinc-700 p-3 shadow-xl shadow-black/50",
              fan[index],
            )}
          >
            <TaskIconTile icon={template.icon} size={24} />
            <span className="line-clamp-2 text-xs font-medium leading-4 text-zinc-100">
              {template.data.title}
            </span>
          </span>
        ))}
      </span>
      <Name title={data.title} count={data.templates.length} />
    </Tile>
  );
}

/** D. Type: the area's name set huge and cropped, lit by its colour, apps tucked in a corner. */
export function TypeTile({
  data,
  onOpen,
}: {
  data: CollectionData;
  onOpen: () => void;
}) {
  return (
    <Tile onOpen={onOpen} label={data.title}>
      <span
        className={cn(
          "absolute inset-0 bg-gradient-to-t to-transparent",
          GLOW[data.id],
        )}
      />
      <span className="relative flex justify-end gap-2 p-6">
        {data.apps.slice(0, 3).map((id) => (
          <AppIcon key={id} id={id} size={20} />
        ))}
      </span>
      <span className="relative px-6 text-[13px] text-zinc-300">
        {data.templates.length} automations
      </span>
      <span className="absolute -bottom-3 left-5 text-[64px] leading-none font-bold tracking-[-0.05em] text-white/90">
        {data.title}
      </span>
    </Tile>
  );
}
