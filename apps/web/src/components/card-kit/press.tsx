import Link from "next/link";
import type { ComponentProps, MouseEventHandler } from "react";
import { cn } from "@/lib/utils";

type PressProps = Omit<ComponentProps<"button">, "onClick" | "type"> & {
  onPress?: MouseEventHandler<HTMLButtonElement>;
};

/** A pressable row or card whose whole layout is its own; a control that looks like a button is a GaiaButton. */
export function Press({ onPress, className, ...props }: PressProps) {
  return (
    <button
      type="button"
      onClick={onPress}
      className={cn(
        "cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-accent",
        className,
      )}
      {...props}
    />
  );
}

type ExternalLinkProps = Omit<
  ComponentProps<typeof Link>,
  "onClick" | "href"
> & {
  href: string;
  /** Runs as the link opens, which it does either way. */
  onPress?: () => void;
};

/** Content that opens an address outside the app. */
export function ExternalLink({ onPress, ...props }: ExternalLinkProps) {
  return (
    <Link
      target="_blank"
      rel="noopener noreferrer"
      onClick={onPress}
      {...props}
    />
  );
}
