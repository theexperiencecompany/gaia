import { CheckmarkCircle02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import type { PageProps } from "@/features/landing/components/home/apps/pages";
import { cn } from "@/lib/utils";

interface FormProps extends PageProps {
  title: string;
  /** Three of them, which the pointer goes down. */
  fields: readonly (readonly [label: string, value: string])[];
  send: string;
  done: string;
  after: string;
}

/** Where the pointer goes, in pixels down the page: the rows, then the button. */
const FIRST_ROW = 86;
const ROW_HEIGHT = 52;
const ROWS = 3;
const BUTTON = 242;

function Pointer({ step }: Readonly<PageProps>) {
  const isOnButton = step >= ROWS;
  return (
    <div
      className={cn(
        "absolute flex items-start transition-[left,top,opacity] duration-600 ease-in-out",
        step > ROWS && "opacity-0",
      )}
      style={{
        left: isOnButton ? 130 : "55%",
        top: isOnButton ? BUTTON : FIRST_ROW + step * ROW_HEIGHT,
      }}
    >
      <svg width="22" height="24" viewBox="0 0 22 24" aria-hidden>
        <path
          d="M2 2 19 11.5 11 13.6 7.200 21Z"
          className="fill-accent stroke-page"
          strokeWidth="2"
          strokeLinejoin="round"
        />
      </svg>
      <span className="mt-4 rounded-full bg-accent px-2.5 py-0.5 text-sm font-medium text-accent-foreground">
        GAIA
      </span>
    </div>
  );
}

/** A website's form, filled in and sent by GAIA. */
export function Form({
  title,
  fields,
  send,
  done,
  after,
  step,
}: Readonly<FormProps>) {
  const isSent = step > ROWS;
  return (
    <>
      <div
        className={cn(
          "p-5 transition-opacity duration-500",
          isSent && "opacity-0",
        )}
      >
        <p className="text-lg font-semibold text-ink-strong">{title}</p>
        <div className="mt-3 space-y-2">
          {fields.map(([label, value], place) => (
            <p
              key={label}
              className={surfaceVariants({
                tone: "panel",
                size: "sm",
                pad: "none",
                className:
                  "flex h-11 items-center justify-between px-4 text-ink-muted",
              })}
            >
              {label}
              <span
                className={cn(
                  "overflow-hidden whitespace-nowrap text-ink transition-[max-width] duration-700 ease-linear",
                  step > place ? "max-w-44" : "max-w-0",
                )}
              >
                {value}
              </span>
            </p>
          ))}
        </div>
        <p
          className={cn(
            "mt-3 flex h-10 w-32 items-center justify-center rounded-full bg-contrast font-medium text-on-contrast transition-[scale] duration-200",
            step === ROWS && "scale-96",
          )}
        >
          {send}
        </p>
      </div>
      <div
        className={cn(
          "absolute inset-0 flex flex-col items-center justify-center transition-[opacity,scale] duration-500 ease-out",
          isSent ? "scale-100 opacity-100" : "scale-95 opacity-0",
        )}
      >
        <CheckmarkCircle02Icon className="size-11 text-success" />
        <p className="mt-4 text-2xl font-semibold tracking-[-0.02em] text-ink-strong">
          {done}
        </p>
        <p className="mt-1.5 text-ink-muted">{after}</p>
      </div>
      <Pointer step={step} />
    </>
  );
}
