import { surfaceVariants } from "@shared/cards/surface";
import { AnimatePresence, useInView } from "motion/react";
import * as m from "motion/react-m";
import type { ReactNode } from "react";
import { useEffect, useRef, useState } from "react";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { DemoFinalCard } from "./DemoFinalCards";

const ease = [0.22, 1, 0.36, 1] as const;

export interface DemoWorkflowStep {
  id: string;
  label: string;
  detail: string;
  category: string;
}

interface WorkflowsDemoBaseProps {
  title: string;
  schedule: string;
  steps: DemoWorkflowStep[];
  fallbackIcon?: (isDone: boolean, isRunning: boolean) => ReactNode;
  /** The first step's icon loads eagerly where the demo sits in the first viewport. */
  eagerFirstIcon?: boolean;
}

function defaultFallbackIcon(isDone: boolean, isRunning: boolean) {
  let dotClass = "bg-ink-ghost";
  if (isDone) dotClass = "bg-success";
  else if (isRunning) dotClass = "animate-pulse bg-accent";
  return <div className={`h-2 w-2 rounded-full ${dotClass}`} />;
}

export function WorkflowsDemoBase({
  title,
  schedule,
  steps,
  fallbackIcon = defaultFallbackIcon,
  eagerFirstIcon = false,
}: Readonly<WorkflowsDemoBaseProps>) {
  const ref = useRef<HTMLDivElement>(null);
  const inView = useInView(ref, { once: true, amount: 0.3 });
  const [currentStep, setCurrentStep] = useState(1);
  const [done, setDone] = useState(false);
  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);

  useEffect(() => {
    if (!inView) return;

    steps.slice(1).forEach((_, i) => {
      timersRef.current.push(
        setTimeout(() => setCurrentStep(i + 2), (i + 1) * 500),
      );
    });
    timersRef.current.push(
      setTimeout(() => setDone(true), steps.length * 500 + 300),
    );

    const captured = timersRef.current;
    return () => {
      for (const t of captured) clearTimeout(t);
    };
  }, [inView, steps]);

  return (
    <div
      ref={ref}
      className={surfaceVariants({
        tone: "panel",
        size: "lg",
        className: "flex flex-col overflow-hidden text-left",
      })}
      style={{ maxHeight: 420 }}
    >
      <div className="min-h-0 flex-1 overflow-y-auto no-scrollbar">
        <div className={surfaceVariants({ tone: "raised", className: "mb-5" })}>
          <div className="mb-1.5 flex items-center justify-between">
            <span className="text-sm font-medium text-ink">{title}</span>
            <AnimatePresence mode="wait">
              {done ? (
                <m.div
                  key="done"
                  initial={{ opacity: 0, scale: 0.9 }}
                  animate={{ opacity: 1, scale: 1 }}
                  exit={{ opacity: 0 }}
                  className="flex items-center gap-1.5 rounded-full bg-success-soft px-2.5 py-1"
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-success" />
                  <span className="text-2xs font-medium text-success">
                    Completed
                  </span>
                </m.div>
              ) : (
                <m.div
                  key="running"
                  initial={{ opacity: 0, scale: 0.9 }}
                  animate={{ opacity: 1, scale: 1 }}
                  exit={{ opacity: 0 }}
                  className="flex items-center gap-1.5 rounded-full bg-accent-soft px-2.5 py-1"
                >
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" />
                  <span className="text-2xs font-medium text-accent">
                    Running
                  </span>
                </m.div>
              )}
            </AnimatePresence>
          </div>
          <span className="text-xs text-ink-faint">{schedule}</span>
        </div>

        <div className="space-y-2">
          {steps.map((step, i) => {
            const isVisible = currentStep > i;
            const isRunning = currentStep === i + 1 && !done;
            const isDone = currentStep > i + 1 || (done && currentStep > i);

            return (
              <AnimatePresence key={step.id}>
                {isVisible && (
                  <m.div
                    initial={{ opacity: 0, x: -10 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ duration: 0.3, ease }}
                    className={surfaceVariants({
                      tone: "raised",
                      size: "sm",
                      pad: "none",
                      className: "flex items-center gap-3 px-3 py-2.5",
                    })}
                  >
                    <div className="flex h-5.5 w-5.5 shrink-0 items-center justify-center">
                      {getToolCategoryIcon(step.category, {
                        width: 22,
                        height: 22,
                        showBackground: false,
                        loading:
                          eagerFirstIcon && i === 0 ? "eager" : undefined,
                      }) ?? fallbackIcon(isDone, isRunning)}
                    </div>
                    <span
                      className={`flex-1 text-sm ${isDone ? "text-ink-muted" : "text-ink"}`}
                    >
                      {step.label}
                    </span>
                    <span className="text-2xs text-ink-ghost">
                      {step.detail}
                    </span>
                    {isDone && (
                      <m.span
                        initial={{ opacity: 0 }}
                        animate={{ opacity: 1 }}
                        className="text-2xs font-medium text-success"
                      >
                        Done
                      </m.span>
                    )}
                    {isRunning && (
                      <span className="animate-pulse text-2xs font-medium text-accent">
                        Running
                      </span>
                    )}
                  </m.div>
                )}
              </AnimatePresence>
            );
          })}
        </div>

        <AnimatePresence>
          {done && (
            <m.div
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.5, ease, delay: 0.3 }}
              className="mt-4"
            >
              <DemoFinalCard type="briefing" />
            </m.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
}
