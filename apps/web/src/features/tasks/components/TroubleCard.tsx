"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { Input, Tooltip } from "@heroui/react";
import { ArrowUp02Icon, StopCircleIcon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { type ComponentType, type ReactNode, useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";

/** One line to GAIA, in the place the buttons were; Escape or leaving it empty brings them back. */
function AskLine({
  onSend,
  onClose,
}: {
  onSend: (text: string) => void;
  onClose: () => void;
}) {
  const [text, setText] = useState("");
  const send = () => {
    if (text.trim()) onSend(text.trim());
  };
  return (
    <div className="flex h-8 items-center gap-2">
      <Input
        autoFocus
        aria-label="Ask GAIA"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing) return;
          if (event.key === "Enter") send();
          if (event.key === "Escape") {
            event.stopPropagation();
            onClose();
          }
        }}
        onBlur={() => !text.trim() && onClose()}
        placeholder="Ask GAIA"
        className={inputVariants({
          variant: "inline",
          placeholder: "faint",
          className: toneVariants({
            tone: "strong",
            className: "h-8 min-w-0 flex-1 text-sm",
          }),
        })}
      />
      <GaiaButton
        isIconOnly
        size="sm"
        variant="quiet"
        tone="muted"
        hoverTone="ink"
        aria-label="Send"
        isDisabled={!text.trim()}
        onPress={send}
        className="size-7 min-w-7"
      >
        <ArrowUp02Icon className="size-4" />
      </GaiaButton>
    </div>
  );
}

/** Something keeping GAIA from a task: what, one short line about it, the fix, and a way to ask. */
export function TroubleCard({
  label,
  Icon,
  line,
  fix,
  onStop,
  onAsk,
}: {
  label: string;
  Icon: ComponentType<{ className?: string }>;
  line: string;
  /** The button that puts it right. */
  fix: ReactNode;
  onStop?: () => void;
  onAsk: (text: string) => void;
}) {
  const [isAsking, setIsAsking] = useState(false);
  return (
    <section className={surfaceVariants({ pad: "none", className: "p-3" })}>
      <p className="flex items-center gap-1.5 text-[13px] leading-5 font-medium text-warning">
        <Icon className="size-4 shrink-0" />
        <span title={label} className="truncate">
          {label}
        </span>
      </p>
      <p
        title={line}
        className="mt-0.5 line-clamp-2 text-[13px] leading-5 text-ink-muted"
      >
        {line}
      </p>
      <div className="mt-2.5">
        {isAsking ? (
          <AskLine onSend={onAsk} onClose={() => setIsAsking(false)} />
        ) : (
          <div className="flex h-8 items-center gap-1.5">
            {fix}
            {onStop && (
              <Tooltip delay={300}>
                <GaiaButton
                  isIconOnly
                  size="sm"
                  variant="quiet"
                  tone="muted"
                  hoverTone="ink"
                  aria-label="Stop"
                  onPress={onStop}
                >
                  <StopCircleIcon className="size-4" />
                </GaiaButton>
                <Tooltip.Content>Stop</Tooltip.Content>
              </Tooltip>
            )}
            <GaiaButton
              size="sm"
              variant="quiet"
              tone="muted"
              hoverTone="ink"
              onPress={() => setIsAsking(true)}
              className="ml-auto text-[13px]"
            >
              Ask GAIA
            </GaiaButton>
          </div>
        )}
      </div>
    </section>
  );
}
