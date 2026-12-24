import { ProgressBar as HeroProgressBar } from "@heroui/react";
import type { ComponentProps } from "react";

type ProgressBarProps = Pick<
  ComponentProps<typeof HeroProgressBar>,
  "value" | "color" | "className" | "aria-label"
>;

export function ProgressBar(props: Readonly<ProgressBarProps>) {
  return (
    <HeroProgressBar {...props}>
      <HeroProgressBar.Track>
        <HeroProgressBar.Fill />
      </HeroProgressBar.Track>
    </HeroProgressBar>
  );
}
