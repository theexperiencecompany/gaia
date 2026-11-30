"use client";

import { Modal } from "@heroui/react";
import { ComputerTerminal01Icon } from "@icons";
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

interface TerminalOutputProps {
  terminal: ConnectorTerminal;
  /** The command is still printing: the pane follows its newest line. */
  running?: boolean;
}

/** A command and what it printed, in a terminal-style pane; a failure is said in words above it. */
function TerminalOutput({ terminal, running = false }: TerminalOutputProps) {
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
          <span className="text-zinc-500">(Exit {terminal.exit_code})</span>
        </p>
      )}
      <div className="relative">
        <div ref={followOutput} className={terminalVariants()}>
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
        <div className="absolute top-2 right-2">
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
      <Modal isOpen={isOpen} onOpenChange={setIsOpen}>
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
    </>
  );
}
