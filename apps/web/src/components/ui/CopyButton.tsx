"use client";

import type { ButtonProps } from "@heroui/react";
import { CheckmarkCircle01Icon, Copy01Icon } from "@icons";
import { useState } from "react";
import type { GaiaButtonVariant } from "@/components/shared/buttonVariants.types";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { copyWithFeedback } from "@/lib/clipboard";

interface CopyButtonProps {
  textToCopy: string;
  /** What the button's accessible name says it copies. */
  label?: string;
  variant?: GaiaButtonVariant;
  size?: ButtonProps["size"];
  className?: string;
  copied?: boolean; // Optional external copied state
  onCopy?: () => void; // Optional external copy handler
  onCopied?: () => void; // Called once the built-in copy has succeeded
}

export default function CopyButton({
  textToCopy,
  label = "Copy to clipboard",
  variant = "default-soft",
  size = "sm",
  className = "",
  copied: externalCopied,
  onCopy,
  onCopied,
}: Readonly<CopyButtonProps>) {
  const [internalCopied, setInternalCopied] = useState(false);

  // Use external copied state if provided, otherwise use internal
  const copied = externalCopied ?? internalCopied;

  const handleCopy = async () => {
    if (onCopy) {
      // If external handler provided, use it
      onCopy();
    } else {
      // Otherwise use internal logic
      if (!(await copyWithFeedback(textToCopy))) return;
      onCopied?.();
      setInternalCopied(true);
      setTimeout(() => setInternalCopied(false), 2000);
    }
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
        <CheckmarkCircle01Icon className="h-4 w-4" />
      ) : (
        <Copy01Icon className="h-4 w-4" />
      )}
    </GaiaButton>
  );
}
