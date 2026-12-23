import type { ReactNode } from "react";
import { Linking } from "react-native";
import { Press } from "./press";

interface ExternalLinkProps {
  href: string;
  /** Runs as the link opens, which it does either way. */
  onPress?: () => void;
  "aria-label"?: string;
  className?: string;
  children?: ReactNode;
}

export function ExternalLink({ href, onPress, ...props }: ExternalLinkProps) {
  return (
    <Press
      {...props}
      onPress={() => {
        onPress?.();
        void Linking.openURL(href);
      }}
    />
  );
}
