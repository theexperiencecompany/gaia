"use client";

import { Modal } from "@heroui/react";
import { ArrowExpand01Icon, ComputerTerminal01Icon } from "@icons";
import type { ConnectorTerminal } from "@shared/api/generated";
import { useState } from "react";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  terminalLineVariants,
  terminalVariants,
} from "@/components/shared/terminalVariants";
import CopyButton from "@/components/ui/CopyButton";

/** What a terminal copies: the command line, then what it printed. */
function terminalText({ command, stdout, stderr }: ConnectorTerminal): string {
  return [`$ ${command}`, stdout, stderr].filter(Boolean).join("\n");
}

// What fits the preview's height at its line height; a long single line wraps past it too.
const PREVIEW_LINES = 9;
const PREVIEW_CHARS = 700;

/** Whether a chat row can show this terminal whole. */
function fitsPreview(terminal: ConnectorTerminal): boolean {
  const text = terminalText(terminal).trimEnd();
  return (
    text.length <= PREVIEW_CHARS && text.split("\n").length <= PREVIEW_LINES
  );
}

interface TerminalOutputProps {
  terminal: ConnectorTerminal;
  /** The command is still printing: the pane follows its newest line. */
  running?: boolean;
  /** Set where only the first lines are shown: opens the whole output. */
  onExpand?: () => void;
}

/** A command and what it printed, in a terminal-style pane; a failure is said in words above it. */
function TerminalOutput({
  terminal,
  running = false,
  onExpand,
}: TerminalOutputProps) {
  // Runs on every render, so the pane follows output as it grows.
  const followOutput = (pane: HTMLDivElement | null) => {
    if (running && pane) pane.scrollTop = pane.scrollHeight;
  };
  const failed = terminal.exit_code !== null && terminal.exit_code !== 0;

  return (
    <div className="flex min-w-0 flex-col gap-2">
      {failed && (
        <p className="text-xs text-danger">
          The command failed.{" "}
          <span className="text-ink-faint">(Exit {terminal.exit_code})</span>
        </p>
      )}
      <div className="relative">
        <div
          ref={followOutput}
          className={terminalVariants({ size: onExpand ? "preview" : "full" })}
        >
          <p className={terminalLineVariants({ kind: "command" })}>
            $ {terminal.command}
          </p>
          {terminal.stdout && (
            <pre className={terminalLineVariants()}>{terminal.stdout}</pre>
          )}
          {terminal.stderr && (
            <pre className={terminalLineVariants({ kind: "error" })}>
              {terminal.stderr}
            </pre>
          )}
        </div>
        <div className="absolute top-2 right-2 flex">
          {onExpand && (
            <GaiaButton
              variant="ghost"
              size="sm"
              tone="muted"
              isIconOnly
              aria-label="Show the full output"
              onPress={onExpand}
            >
              <ArrowExpand01Icon className="size-4" />
            </GaiaButton>
          )}
          <CopyButton
            textToCopy={terminalText(terminal)}
            label="Copy output"
            variant="ghost"
          />
        </div>
      </div>
    </div>
  );
}

interface TerminalModalProps extends TerminalOutputProps {
  title: string;
  isOpen: boolean;
  onOpenChange: (isOpen: boolean) => void;
}

function TerminalModal({
  terminal,
  running,
  title,
  isOpen,
  onOpenChange,
}: TerminalModalProps) {
  return (
    <Modal isOpen={isOpen} onOpenChange={onOpenChange}>
      <Modal.Backdrop>
        <Modal.Container scroll="inside">
          <Modal.Dialog className={modalVariants({ size: "xl" })}>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>
              <Modal.Heading>{title}</Modal.Heading>
            </Modal.Header>
            <Modal.Body>
              <TerminalOutput terminal={terminal} running={running} />
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

/** A connector's command and output in place; output too long for a chat row opens whole in a modal. */
export function InlineTerminal({
  terminal,
  title,
}: {
  terminal: ConnectorTerminal;
  title: string;
}) {
  const [isOpen, setIsOpen] = useState(false);
  if (fitsPreview(terminal)) return <TerminalOutput terminal={terminal} />;
  return (
    <>
      <TerminalOutput terminal={terminal} onExpand={() => setIsOpen(true)} />
      <TerminalModal
        terminal={terminal}
        title={title}
        isOpen={isOpen}
        onOpenChange={setIsOpen}
      />
    </>
  );
}

interface ViewTerminalButtonProps {
  terminal: ConnectorTerminal;
  /** What the modal says the command was for, e.g. the connector's name. */
  title: string;
  running?: boolean;
}

/** A button that opens a connector's command and output in a terminal-style modal. */
export function ViewTerminalButton({
  terminal,
  title,
  running = false,
}: ViewTerminalButtonProps) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <>
      <GaiaButton
        variant="text"
        size="sm"
        tone="muted"
        onPress={() => setIsOpen(true)}
      >
        <ComputerTerminal01Icon className="size-4" />
        View terminal
      </GaiaButton>
      <TerminalModal
        terminal={terminal}
        running={running}
        title={title}
        isOpen={isOpen}
        onOpenChange={setIsOpen}
      />
    </>
  );
}
