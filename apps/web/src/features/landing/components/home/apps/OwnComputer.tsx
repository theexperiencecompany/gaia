"use client";

import {
  ArrowLeft02Icon,
  CheckmarkCircle02Icon,
  SquareLock02Icon,
} from "@icons";
import { type ReactNode, useRef } from "react";
import { Form } from "@/features/landing/components/home/apps/Form";
import type { PageProps } from "@/features/landing/components/home/apps/fileSteps";
import { Receipts } from "@/features/landing/components/home/apps/Receipts";
import { Slides } from "@/features/landing/components/home/apps/Slides";
import { Spending } from "@/features/landing/components/home/apps/Spending";
import { Swap } from "@/features/landing/components/home/Swap";
import { useExamples } from "@/features/landing/components/home/useExamples";
import { cn } from "@/lib/utils";

interface Job {
  /** What you texted. */
  ask: string;
  /** The website it opened, or the file it made. */
  name: string;
  isSite?: boolean;
  page: (step: PageProps["step"]) => ReactNode;
}

/** A website, then a file, and so on: both are the same computer. */
const JOBS: readonly Job[] = [
  {
    ask: "get my money back for that late flight",
    name: "Northline Air, claims",
    isSite: true,
    page: (step) => (
      <Form
        step={step}
        title="Claim for a delayed flight"
        fields={[
          ["Booking code", "QX7T2P"],
          ["Flight", "NL 482, 14 June"],
          ["What happened", "5 hours late"],
        ]}
        send="Send claim"
        done="$312 on its way"
        after="Claim accepted, paid by Friday"
      />
    ),
  },
  {
    ask: "make me slides for monday",
    name: "Monday.pptx",
    page: (step) => <Slides step={step} />,
  },
  {
    ask: "get us a stand at the autumn fair",
    name: "Autumn Trade Fair",
    isSite: true,
    page: (step) => (
      <Form
        step={step}
        title="Apply for a stand"
        fields={[
          ["Company", "Olive and Oak"],
          ["Stand", "3 by 3 metres"],
          ["What you sell", "Tableware"],
        ]}
        send="Apply"
        done="You're in"
        after="Stand B14, by the entrance"
      />
    ),
  },
  {
    ask: "where did our money go this year?",
    name: "Spending.pdf",
    page: (step) => <Spending step={step} />,
  },
  {
    ask: "put my lisbon trip through expenses",
    name: "Company expenses",
    isSite: true,
    page: (step) => (
      <Form
        step={step}
        title="New expense report"
        fields={[
          ["Trip", "Lisbon, 3 days"],
          ["Receipts", "14 attached"],
          ["Total", "$1,184.20"],
        ]}
        send="Submit"
        done="Filed"
        after="All 14 receipts matched"
      />
    ),
  },
  {
    ask: "put all these receipts in one sheet",
    name: "Receipts.xlsx",
    page: (step) => <Receipts step={step} />,
  },
];
const STEPS = 4;

interface BarProps {
  job: Job;
  isReady: boolean;
}

/** The top of the window: an address, or a file's name. */
function Bar({ job: { name, isSite }, isReady }: Readonly<BarProps>) {
  if (isSite)
    return (
      <p className="flex h-full items-center gap-4 text-ink-faint">
        <ArrowLeft02Icon className="size-5 shrink-0" />
        <span className="flex h-7.5 flex-1 items-center justify-center gap-2 rounded-full bg-inset text-sm text-ink-muted">
          <SquareLock02Icon className="size-3.5" />
          {name}
        </span>
        <span className="w-5" />
      </p>
    );
  return (
    <p className="flex h-full items-center justify-between text-ink-strong">
      {name}
      <span
        className={cn(
          "flex items-center gap-1.5 text-sm text-ink-muted transition-opacity duration-300",
          !isReady && "opacity-0",
        )}
      >
        <CheckmarkCircle02Icon className="size-5 text-success" />
        Ready
      </span>
    </p>
  );
}

/** What it does where there is nothing to connect: a text from you, and the computer GAIA gets it done on. */
export function OwnComputer() {
  const ref = useRef<HTMLDivElement>(null);
  const {
    example: job,
    index,
    step,
  } = useExamples(ref, JOBS, { steps: STEPS, stepMs: 1050, restMs: 3000 });

  return (
    <div
      ref={ref}
      className="overflow-hidden rounded-5xl bg-panel lg:grid lg:grid-cols-[1fr_27rem] lg:pr-16"
    >
      <div className="flex flex-col justify-between gap-9 p-9 lg:pb-11">
        <p className="max-w-100 text-pretty title-tile text-ink-faint">
          <span className="text-ink-strong">Close your laptop.</span> GAIA has
          its own <span className="text-ink-strong">browser</span> and{" "}
          <span className="text-ink-strong">computer</span>, for any website and
          any file you need.
        </p>
        <Swap of={index}>
          <p className="imessage-bubble imessage-from-me w-fit self-start! copy-lead">
            {job.ask}
          </p>
        </Swap>
      </div>
      <div
        aria-hidden
        className="overflow-hidden rounded-t-3xl bg-card shadow-object max-lg:mx-3 lg:mt-9"
      >
        <Swap of={index}>
          <div className="h-11 px-5">
            <Bar job={job} isReady={step === STEPS} />
          </div>
          <div className="relative h-70 bg-page">{job.page(step)}</div>
        </Swap>
      </div>
    </div>
  );
}
