import {
  Accordion,
  accordionVariants,
  Box,
  Chip,
  Paragraph,
  Separator,
  ShimmerText,
  separatorVariants,
  Text,
  toneVariants,
} from "@card-kit";
import { useBrowserSurface } from "@card-kit/app";
import { AiWebBrowsingIcon, Alert01Icon, CheckmarkCircle02Icon } from "@icons";
import type {
  BrowserStepSnapshot,
  BrowserTaskSnapshot,
} from "../conversation/browser-cards.types";
import { BrowserStatusChip } from "./BrowserStatusChip";
import { BrowserStepRow } from "./BrowserStepRow";
import { HandoffPrompt } from "./HandoffPrompt";
import { RecapSlideshow } from "./RecapSlideshow";
import { surfaceVariants } from "./surface";
import { useBrowserTask } from "./useBrowserTask";

const accordionStyles = accordionVariants({ density: "compact" });

interface StepsAccordionProps {
  steps: BrowserStepSnapshot[];
  currentTask: string | undefined;
}

function StepsAccordion({ steps, currentTask }: Readonly<StepsAccordionProps>) {
  return (
    <Accordion>
      <Accordion.Item id="steps">
        <Accordion.Heading>
          <Accordion.Trigger className={accordionStyles.trigger()}>
            {/* flex-1 holds the row to the card: on a phone a row is as wide as its text. */}
            <Box className="flex min-w-0 flex-1 items-center gap-2">
              <Text className="shrink-0 text-sm font-medium text-ink-body">
                Steps
              </Text>
              <Chip size="sm" variant="soft" className="h-5 bg-control">
                <Chip.Label
                  className={toneVariants({
                    tone: "body",
                    className: "px-1.5 text-xs",
                  })}
                >
                  {steps.length}
                </Chip.Label>
              </Chip>
              {currentTask && (
                <Box className="min-w-0 flex-1 truncate text-xs">
                  <ShimmerText text={currentTask} />
                </Box>
              )}
            </Box>
            <Accordion.Indicator className={accordionStyles.indicator()} />
          </Accordion.Trigger>
        </Accordion.Heading>
        <Accordion.Panel>
          <Box className="space-y-2 pt-1 pb-2">
            {steps.map((step) => (
              <BrowserStepRow key={step.index} step={step} />
            ))}
          </Box>
        </Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  );
}

/** The runner's summary is written for the agent, whose reply retells it, so the card gives only the outcome. */
function ResultFooter({ isSuccess }: Readonly<{ isSuccess: boolean }>) {
  return (
    <>
      <Separator
        className={separatorVariants({ surface: "raised", className: "my-3" })}
      />
      <Box className="flex items-start gap-2.5">
        {isSuccess ? (
          <CheckmarkCircle02Icon className="mt-px size-4 shrink-0 text-success" />
        ) : (
          <Alert01Icon className="mt-px size-4 shrink-0 text-ink-faint" />
        )}
        <Paragraph className="text-sm leading-snug text-ink">
          {isSuccess ? "Complete" : "Didn't finish"}
        </Paragraph>
      </Box>
    </>
  );
}

interface BrowserTaskCardProps {
  data: BrowserTaskSnapshot[];
  /** When the server last emitted to this card: which of two cards on one browser is later. */
  emittedAt: string | null | undefined;
}

export function BrowserTaskCard({
  data,
  emittedAt,
}: Readonly<BrowserTaskCardProps>) {
  const task = useBrowserTask(data, emittedAt);
  const { session, steps, pendingHandoff, result, phase, currentTask } = task;
  const { surface, panel, preview } = useBrowserSurface(task);
  const shots = steps.flatMap(({ index, screenshot, goal }) =>
    screenshot ? [{ index, url: screenshot, caption: goal }] : [],
  );

  return (
    <Box className={surfaceVariants({ className: "w-full max-w-lg" })}>
      {panel}
      <Box className="flex items-center gap-2">
        <AiWebBrowsingIcon className="size-4 text-ink-muted" />
        <Text className="text-sm font-semibold text-ink">Browser</Text>
        <Box className="ml-auto">
          <BrowserStatusChip phase={phase} />
        </Box>
      </Box>

      {session?.task && (
        <Paragraph className="mt-1 line-clamp-1 text-sm leading-snug text-ink-faint">
          {session.task}
        </Paragraph>
      )}

      <Box className="mt-3 space-y-3">
        {preview}
        {/* The live view is gone once the run ends, so its captured steps replay instead. */}
        {result && <RecapSlideshow shots={shots} />}
        {steps.length > 0 && (
          <StepsAccordion steps={steps} currentTask={currentTask} />
        )}
        {pendingHandoff && (
          <HandoffPrompt
            key={pendingHandoff.handoff_id}
            handoff={pendingHandoff}
            surface={surface}
          />
        )}
      </Box>

      {result && <ResultFooter isSuccess={result.success} />}
    </Box>
  );
}
