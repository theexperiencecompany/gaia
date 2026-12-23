import * as Clipboard from "expo-clipboard";
import { useEffect, useState } from "react";
import { CheckmarkCircle01Icon, Copy01Icon } from "@/components/icons";
import { haptics } from "@/ui/haptics";
import { Button } from "./button";

const COPIED_SHOWN_MS = 2000;

interface CopyButtonProps {
  textToCopy: string;
  variant?: "ghost" | "default-soft";
}

export function CopyButton({
  textToCopy,
  variant = "default-soft",
}: CopyButtonProps) {
  const [isCopied, setIsCopied] = useState(false);
  useEffect(() => {
    if (!isCopied) return;
    const timer = setTimeout(() => setIsCopied(false), COPIED_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [isCopied]);

  const copy = async () => {
    await Clipboard.setStringAsync(textToCopy);
    haptics.tap();
    setIsCopied(true);
  };

  const Icon = isCopied ? CheckmarkCircle01Icon : Copy01Icon;
  return (
    <Button
      isIconOnly
      size="sm"
      variant={variant}
      onPress={() => void copy()}
      aria-label={isCopied ? "Copied" : "Copy"}
    >
      <Icon width={16} height={16} />
    </Button>
  );
}
