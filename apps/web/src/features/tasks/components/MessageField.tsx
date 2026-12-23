"use client";

import { InputGroup } from "@heroui/react";
import { ArrowUp02Icon } from "@icons";
import { useState } from "react";

import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";

/** One line to GAIA from inside a task: an answer to its question, or a question of yours. */
export function MessageField({
  label,
  onSend,
}: {
  label: string;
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
        className: "h-10 min-h-10 w-full",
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
          className: toneVariants({ tone: "white", className: "text-sm" }),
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
          <ArrowUp02Icon className="size-4 text-black" />
        </GaiaButton>
      </InputGroup.Suffix>
    </InputGroup>
  );
}
