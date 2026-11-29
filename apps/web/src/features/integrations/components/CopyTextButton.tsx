import { CheckmarkCircle02Icon, Copy01Icon } from "@icons";
import { useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { copyWithFeedback } from "@/lib/clipboard";

const COPIED_FEEDBACK_MS = 1800;

interface CopyTextButtonProps {
  text: string;
  /** What the button's accessible name says it copies. */
  label: string;
}

/** An icon button that copies text, and shows a check for a moment once it landed. */
export function CopyTextButton({ text, label }: CopyTextButtonProps) {
  const [copied, setCopied] = useState(false);
  const reset = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (reset.current) clearTimeout(reset.current);
    },
    [],
  );
  const copy = () => {
    void copyWithFeedback(text).then((landed) => {
      if (!landed) return;
      setCopied(true);
      if (reset.current) clearTimeout(reset.current);
      reset.current = setTimeout(() => setCopied(false), COPIED_FEEDBACK_MS);
    });
  };
  return (
    <GaiaButton
      isIconOnly
      size="sm"
      variant="ghost"
      tone={copied ? "default" : "muted"}
      aria-label={copied ? "Copied" : label}
      onPress={copy}
    >
      {copied ? (
        <CheckmarkCircle02Icon className="size-4 text-success" />
      ) : (
        <Copy01Icon className="size-4" />
      )}
    </GaiaButton>
  );
}
