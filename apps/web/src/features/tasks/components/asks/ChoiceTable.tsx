"use client";

import { Radio, RadioGroup } from "@heroui/react";
import type { AskOption } from "@shared/api/generated";

import { hairlineVariants } from "@/components/shared/controlVariants";
import { cn } from "@/lib/utils";

/** From this many short names on, two columns read quicker than one long one. */
const IN_COLUMNS_FROM = 5;
const SHORT_NAME_CHARS = 28;

/** The answers to pick from as rows, with what tells them apart in columns when that is known. */
export function ChoiceTable({
  options,
  picked,
  onPick,
  isSmall,
  isDisabled = false,
}: {
  options: AskOption[];
  picked?: string;
  /** Unset once they are only there to be read, with what was picked. */
  onPick?: (name: string) => void;
  /** Among the smaller words of a card in the list. */
  isSmall: boolean;
  /** Not to be picked from for now. */
  isDisabled?: boolean;
}) {
  const labels = [
    ...new Set(
      options.flatMap(({ facts = [] }) => facts.map((fact) => fact.label)),
    ),
  ];
  const isInColumns =
    labels.length === 0 &&
    options.length >= IN_COLUMNS_FROM &&
    options.every(({ name }) => name.length <= SHORT_NAME_CHARS);
  return (
    <div>
      {labels.length > 0 && (
        <div
          aria-hidden
          className="mb-1 grid auto-cols-fr grid-flow-col gap-4 border-b border-line-strong pb-2 pl-7 text-sm text-ink-muted @max-lg:hidden"
        >
          <span className="col-span-2" />
          {labels.map((label) => (
            <span key={label} title={label} className="truncate">
              {label}
            </span>
          ))}
        </div>
      )}
      <RadioGroup
        aria-label="Choices"
        value={picked ?? null}
        onChange={onPick}
        isDisabled={isDisabled}
        isReadOnly={!onPick}
        className={cn(
          "gap-0",
          isInColumns && "grid grid-cols-2 gap-x-6 @max-md:grid-cols-1",
        )}
      >
        {options.map(({ name, facts }) => (
          <Radio key={name} value={name} className="group m-0 w-full">
            <Radio.Content
              className={cn(
                "w-full items-start gap-0 leading-6 font-normal",
                isSmall ? "text-sm" : "text-base",
              )}
            >
              <span
                className={cn(
                  "-mx-2 flex min-w-0 flex-1 items-start gap-3 rounded-lg px-2 py-2 transition-colors group-data-[selected=true]:bg-tint",
                  onPick && "group-hover:bg-tint",
                )}
              >
                <Radio.Control
                  className={hairlineVariants({
                    tone: "strong",
                    className: "mt-1",
                  })}
                >
                  <Radio.Indicator />
                </Radio.Control>
                <span className="grid min-w-0 flex-1 auto-cols-fr grid-flow-col gap-x-4 @max-lg:flex @max-lg:flex-wrap">
                  <span className="col-span-2 font-medium text-ink wrap-anywhere @max-lg:w-full">
                    {name}
                  </span>
                  {labels.map((label) => (
                    <span key={label} className="text-ink-body wrap-anywhere">
                      <span className="sr-only @max-lg:not-sr-only @max-lg:text-ink-muted">
                        {label}{" "}
                      </span>
                      {facts?.find((fact) => fact.label === label)?.value ??
                        "Not known"}
                    </span>
                  ))}
                </span>
              </span>
            </Radio.Content>
          </Radio>
        ))}
      </RadioGroup>
    </div>
  );
}
