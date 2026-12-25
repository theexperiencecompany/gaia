"use client";

import { InputGroup } from "@heroui/react";
import { ArrowUp02Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";

/** One line to GAIA from inside a task: an answer to its question, or a question of yours. */
export function MessageField({
  label,
  size = "md",
  onSend,
}: {
  label: string;
  /** lg is for a thumb. */
  size?: "md" | "lg";
  onSend: (text: string) => void;
}) {
  const [text, setText] = useState("");
  const send = () => {
    if (!text.trim()) return;
    onSend(text.trim());
    setText("");
  };
  return (
    <InputGroup
      className={inputVariants({
        variant: "sunken",
        shape: size === "lg" ? "pill" : "default",
        className: cn(
          "w-full",
          size === "lg" ? "h-12 min-h-12" : "h-10 min-h-10",
        ),
      })}
    >
      <InputGroup.Input
        aria-label={label}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => event.key === "Enter" && send()}
        placeholder={label}
        className={inputVariants({
          placeholder: "faint",
          className: toneVariants({
            tone: "strong",
            // Safari zooms the page into a field set smaller than this.
            className: size === "lg" ? "text-base" : "text-sm",
          }),
        })}
      />
      <InputGroup.Suffix>
        <GaiaButton
          isIconOnly
          size="sm"
          shape="pill"
          variant="primary"
          aria-label="Send"
          isDisabled={!text.trim()}
          onPress={send}
          className="size-7 min-w-7"
        >
          <ArrowUp02Icon className="size-4 text-on-bright" />
        </GaiaButton>
      </InputGroup.Suffix>
    </InputGroup>
  );
}
