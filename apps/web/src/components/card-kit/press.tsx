import Link from "next/link";
import type { ComponentProps } from "react";

type PressProps = Omit<ComponentProps<"button">, "onClick" | "type"> & {
  onPress?: () => void;
};

/** A pressable row or card whose whole layout is the card's own. */
export function Press({ onPress, ...props }: PressProps) {
  return <button type="button" onClick={onPress} {...props} />;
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
