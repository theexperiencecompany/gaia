"use client";

import { Popover } from "@heroui/react";
import { Clock01Icon } from "@icons";
import { type ComponentProps, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { LaterTimes } from "@/features/tasks/components/asks/LaterTimes";
import type { Later } from "@/features/tasks/model/askWays.types";

/** Leaves an ask for later, once you said when. */
export function LaterMenu({
  later,
  ...button
}: { later: Later } & Pick<
  ComponentProps<typeof GaiaButton>,
  "size" | "className" | "isDisabled"
>) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <Popover isOpen={isOpen} onOpenChange={setIsOpen}>
      <GaiaButton variant="raised-ghost" {...button}>
        <Clock01Icon className="size-4.5" />
        Later
      </GaiaButton>
      <Popover.Content
        aria-label="When to ask you again"
        placement="top"
        offset={8}
        className={shapeVariants({ shape: "xl", className: "w-72" })}
      >
        <div className="@container">
          <LaterTimes
            later={{
              times: later.times,
              onPick: (time) => {
                setIsOpen(false);
                later.onPick(time);
              },
            }}
          />
        </div>
      </Popover.Content>
    </Popover>
  );
}
