"use client";

import type { ButtonProps } from "@heroui/react";
import { CheckmarkCircle02Icon, Copy01Icon } from "@icons";
import { useEffect, useRef, useState } from "react";
import {
  GaiaButton,
  type GaiaButtonVariant,
} from "@/components/shared/GaiaButton";
import { copyWithFeedback } from "@/lib/clipboard";

const COPIED_FEEDBACK_MS = 2000;
const DEFAULT_LABEL = "Copy to clipboard";

interface CopyButtonProps {
  textToCopy: string;
  /** What the button's accessible name says it copies. */
  label?: string;
  variant?: GaiaButtonVariant;
  size?: ButtonProps["size"];
  className?: string;
  /** The caller's own copied state, for a page that also copies from somewhere else. */
  copied?: boolean;
  /** The caller's own copy handler, used in place of copying `textToCopy`. */
  onCopy?: () => void;
  /** Called once the built-in copy has succeeded. */
  onCopied?: () => void;
}

/** An icon button that copies text, and shows a check for a moment once it landed. */
export default function CopyButton({
  textToCopy,
  label = DEFAULT_LABEL,
  variant = "default-soft",
  size = "sm",
  className = "",
  copied: externalCopied,
  onCopy,
  onCopied,
}: CopyButtonProps) {
  const [internalCopied, setInternalCopied] = useState(false);
  const reset = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (reset.current) clearTimeout(reset.current);
    },
    [],
  );

  const copied = externalCopied ?? internalCopied;

  const handleCopy = async () => {
    if (onCopy) {
      onCopy();
      return;
    }
    if (!(await copyWithFeedback(textToCopy))) return;
    onCopied?.();
    setInternalCopied(true);
    if (reset.current) clearTimeout(reset.current);
    reset.current = setTimeout(
      () => setInternalCopied(false),
      COPIED_FEEDBACK_MS,
    );
  };

  return (
    <GaiaButton
      isIconOnly
      variant={variant}
      size={size}
      onPress={handleCopy}
      className={className}
      aria-label={copied ? "Copied" : label}
    >
      {copied ? (
        <CheckmarkCircle02Icon className="size-4 text-success" />
      ) : (
        <Copy01Icon className="size-4" />
      )}
    </GaiaButton>
  );
}
