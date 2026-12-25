"use client";

import { Radio, RadioGroup } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";

/** The answers a question offers, to pick one before the card goes. */
export function DeckChoices({
  choices,
  picked,
  onPick,
}: {
  choices: string[];
  picked?: string;
  onPick: (choice: string) => void;
}) {
  return (
    <RadioGroup
      aria-label="Choices"
      value={picked ?? null}
      onChange={onPick}
      className="gap-3"
    >
      {choices.map((choice) => (
        <Radio
          key={choice}
          value={choice}
          className={surfaceVariants({ className: "w-full" })}
        >
          <Radio.Content className="w-full items-center gap-3 text-base leading-5 font-normal">
            <Radio.Control>
              <Radio.Indicator />
            </Radio.Control>
            <span className="text-ink">{choice}</span>
          </Radio.Content>
        </Radio>
      ))}
    </RadioGroup>
  );
}
