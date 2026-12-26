"use client";

import { InputGroup } from "@heroui/react";
import { ArrowUp02Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { cn } from "@/lib/utils";

/** Words to GAIA from inside a task: an answer to its question, a change, a question of yours. */
export function MessageField({
  label,
  size = "md",
  onSend,
}: {
  label: string;
  /** lg is for a thumb. */
  size?: "md" | "lg";
  /** Settles false when the words did not get through, and they stay to be sent again. */
  onSend: (text: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  const isLarge = size === "lg";
  const send = async () => {
    const said = text.trim();
    if (!said) return;
    setText("");
    if (!(await onSend(said))) setText(said);
  };
  return (
    <InputGroup
      className={inputVariants({
        variant: "sunken",
        className: shapeVariants({
          shape: isLarge ? "xl" : "default",
          className: cn(
            "h-auto w-full items-center",
            isLarge ? "min-h-12" : "min-h-10",
          ),
        }),
      })}
    >
      <InputGroup.TextArea
        aria-label={label}
        value={text}
        rows={1}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter" || event.shiftKey) return;
          if (event.nativeEvent.isComposing) return;
          // Command and Enter says yes to the ask, unless there are words here to send first.
          if (!text.trim() && (event.metaKey || event.ctrlKey)) return;
          event.preventDefault();
          void send();
        }}
        placeholder={label}
        className={inputVariants({
          placeholder: "muted",
          className: toneVariants({
            tone: "strong",
            className: cn(
              "field-sizing-content max-h-40 min-h-0 resize-none",
              // Safari zooms the page into a field set smaller than this.
              isLarge ? "text-base" : "text-sm leading-5",
            ),
          }),
        })}
      />
      {/* Its place is kept, so the words do not move when it comes. */}
      <InputGroup.Suffix
        className={cn(
          "self-end transition-opacity duration-150",
          isLarge ? "h-12" : "h-10",
          !text.trim() && "opacity-0",
        )}
      >
        <GaiaButton
          isIconOnly
          size="sm"
          variant="primary"
          aria-label="Send"
          isDisabled={!text.trim()}
          onPress={() => void send()}
          className="size-7 min-w-7"
        >
          <ArrowUp02Icon className="size-4" />
        </GaiaButton>
      </InputGroup.Suffix>
    </InputGroup>
  );
}
