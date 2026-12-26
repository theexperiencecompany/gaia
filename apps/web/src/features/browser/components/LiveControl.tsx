"use client";

import { Spinner } from "@heroui/react";
import { CursorInWindowIcon } from "@icons";
import { AnimatePresence, LazyMotion } from "motion/react";
import * as m from "motion/react-m";
import { type ReactNode, type RefObject, useRef } from "react";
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

/** The site has only the light motion bundle; dragging needs the full one. */
const loadDragFeatures = () =>
  import("./dragFeatures").then((features) => features.default);

/**
 * The live screen and who is in control of it: a soft blue glow on its edges only
 * while GAIA drives, and a bar that says who holds the browser and offers Stop (or,
 * on the user's turn, the step's own actions). On a desktop the bar floats over the
 * page and drags out of the way; docked, it sits under the page and covers nothing.
 */
export function LiveControl({
  control,
  docked = false,
  tools,
  children,
}: Readonly<{
  control: LiveControlState;
  /** Phone and tablet: the page fills the height left above the bar. */
  docked?: boolean;
  /** What else the docked bar offers, such as the phone's keyboard. */
  tools?: ReactNode;
  children: ReactNode;
}>) {
  const areaRef = useRef<HTMLDivElement>(null);
  const screen = (
    <>
      {children}
      <DrivingGlow visible={control.kind === "driving"} />
    </>
  );
  if (docked) {
    return (
      <div className="flex h-full min-h-0 flex-col">
        <div className="relative min-h-0 flex-1 overflow-hidden">{screen}</div>
        {(control.kind !== "none" || tools) && (
          <DockedBar control={control} tools={tools} />
        )}
      </div>
    );
  }
  return (
    <div ref={areaRef} className="relative">
      {screen}
      {control.kind !== "none" && (
        <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center px-3">
          <LazyMotion features={loadDragFeatures}>
            <FloatingBar
              key={control.kind}
              control={control}
              areaRef={areaRef}
            />
          </LazyMotion>
        </div>
      )}
    </div>
  );
}

function DrivingGlow({ visible }: Readonly<{ visible: boolean }>) {
  return (
    <AnimatePresence>
      {visible && (
        <m.div
          key="glow"
          data-testid="live-driving-glow"
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 inset-shadow-glow ring-2 ring-inset ring-accent"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={FADE}
        />
      )}
    </AnimatePresence>
  );
}

type HeldControl = Exclude<LiveControlState, { kind: "none" }>;

function FloatingBar({
  control,
  areaRef,
}: Readonly<{
  control: HeldControl;
  areaRef: RefObject<HTMLDivElement | null>;
}>) {
  return (
    <m.div
      role="status"
      drag
      dragConstraints={areaRef}
      dragElastic={0}
      dragMomentum={false}
      className="pointer-events-auto flex max-w-full cursor-grab touch-none items-center gap-3 rounded-2xl bg-glass py-2 pr-2 pl-3.5 backdrop-blur-md active:cursor-grabbing"
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={FADE}
    >
      <WhoHoldsIt control={control} />
      <div className="flex shrink-0 items-center gap-1.5">
        <ControlActions control={control} />
      </div>
    </m.div>
  );
}

function DockedBar({
  control,
  tools,
}: Readonly<{
  control: LiveControlState;
  tools: ReactNode;
}>) {
  const held = control.kind === "none" ? null : control;
  return (
    <div role="status" className="shrink-0 rounded-t-2xl bg-panel px-4 pt-3.5">
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-3">
          {held && <WhoHoldsIt control={held} />}
          <div className="ml-auto shrink-0">{tools}</div>
        </div>
        {held && <ControlActions control={held} />}
      </div>
      {/* Clears the phone's home bar. */}
      <div className="h-[max(1rem,env(safe-area-inset-bottom))]" />
    </div>
  );
}

function WhoHoldsIt({ control }: Readonly<{ control: HeldControl }>) {
  const driving = control.kind === "driving";
  return (
    <>
      {driving ? (
        <Spinner size="sm" color="accent" className="shrink-0" />
      ) : (
        <CursorInWindowIcon className="size-5 shrink-0 text-warning" />
      )}
      <div className="min-w-0 select-none">
        <p
          title={control.title}
          className="truncate text-sm font-semibold text-ink"
        >
          {control.title}
        </p>
        <p
          className={`text-xs font-medium ${driving ? "text-accent" : "text-warning"}`}
        >
          {driving ? "GAIA is in control" : "Your turn"}
        </p>
      </div>
    </>
  );
}

function ControlActions({ control }: Readonly<{ control: HeldControl }>) {
  if (control.kind === "waiting") return control.actions;
  return (
    <GaiaButton
      size="sm"
      variant="danger-soft"
      className="font-semibold"
      onPress={control.onStop}
    >
      Stop
    </GaiaButton>
  );
}
