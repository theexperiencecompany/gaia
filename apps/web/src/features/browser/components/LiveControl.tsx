"use client";

import { Spinner } from "@heroui/react";
import { CursorInWindowIcon } from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";

/** Who holds the live browser right now, and what the user can do about it. */
export type LiveControlState =
  /** GAIA is driving: the edges glow and the user can stop it. */
  | { kind: "driving"; title: string; onStop: () => void }
  /** GAIA handed a step to the user: no glow, and the pill carries their actions. */
  | { kind: "waiting"; title: string; actions: ReactNode }
  /** Nothing to say: the run has ended or its state is unknown here. */
  | { kind: "none" };

const FADE = { duration: 0.35, ease: [0.25, 0.1, 0.25, 1] } as const;

/**
 * The live screen with who is in control laid over it: a soft blue glow on
 * its edges only while GAIA drives, and a floating pill at the bottom centre
 * that says who holds the browser and offers Stop (and, on the user's turn,
 * the step's own actions).
 */
export function LiveControl({
  control,
  children,
}: Readonly<{
  control: LiveControlState;
  children: ReactNode;
}>) {
  const driving = control.kind === "driving";
  return (
    <div className="relative">
      {children}
      <AnimatePresence>
        {driving && (
          <m.div
            key="glow"
            data-testid="live-driving-glow"
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 shadow-[inset_0_0_48px_8px_color-mix(in_oklab,var(--accent)_55%,transparent)] ring-2 ring-inset ring-accent/60"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={FADE}
          />
        )}
      </AnimatePresence>
      {control.kind !== "none" && (
        <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center px-3">
          <ControlPill control={control} />
        </div>
      )}
    </div>
  );
}

function ControlPill({
  control,
}: Readonly<{
  control: Exclude<LiveControlState, { kind: "none" }>;
}>) {
  const driving = control.kind === "driving";
  return (
    <m.div
      key={control.kind}
      role="status"
      className="pointer-events-auto flex max-w-full items-center gap-3 rounded-2xl bg-zinc-900/90 py-2 pr-2 pl-3.5 shadow-lg backdrop-blur-md"
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={FADE}
    >
      {driving ? (
        <Spinner size="sm" color="accent" className="shrink-0" />
      ) : (
        <CursorInWindowIcon className="size-5 shrink-0 text-warning" />
      )}
      <div className="min-w-0">
        <p
          title={control.title}
          className="truncate text-sm font-semibold text-zinc-100"
        >
          {control.title}
        </p>
        <p
          className={`text-xs font-medium ${driving ? "text-accent" : "text-warning"}`}
        >
          {driving ? "GAIA is in control" : "Your turn"}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        {driving ? (
          <GaiaButton
            size="sm"
            variant="danger-soft"
            className="font-semibold"
            onPress={control.onStop}
          >
            Stop
          </GaiaButton>
        ) : (
          control.actions
        )}
      </div>
    </m.div>
  );
}
