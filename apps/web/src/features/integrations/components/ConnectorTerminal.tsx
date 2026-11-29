"use client";

import { Chip, Modal } from "@heroui/react";
import { ComputerTerminal01Icon } from "@icons";
import type { ConnectorTerminal } from "@shared/api/generated";
import { useState } from "react";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import CopyButton from "@/components/ui/CopyButton";

/** What a terminal copies: the command line, then what it printed. */
function terminalText({ command, stdout, stderr }: ConnectorTerminal): string {
  return [`$ ${command}`, stdout, stderr].filter(Boolean).join("\n");
}

function ExitStatus({
  exitCode,
  running,
}: {
  exitCode: number | null;
  running: boolean;
}) {
  if (exitCode === null) {
    return running ? (
      <Chip size="sm" variant="soft">
        Running
      </Chip>
    ) : null;
  }
  return (
    <Chip
      size="sm"
      variant="soft"
      color={exitCode === 0 ? "success" : "danger"}
    >
      Exit {exitCode}
    </Chip>
  );
}

interface TerminalOutputProps {
  terminal: ConnectorTerminal;
  /** The command is still printing: the pane follows its newest line. */
  running?: boolean;
}

/** A command and what it printed, in a terminal-style pane. */
export function TerminalOutput({
  terminal,
  running = false,
}: TerminalOutputProps) {
  // Runs on every render, so the pane follows output as it grows.
  const followOutput = (pane: HTMLDivElement | null) => {
    if (running && pane) pane.scrollTop = pane.scrollHeight;
  };

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-2xl bg-zinc-900 p-3">
      <div className="flex items-center justify-between gap-2">
        <ExitStatus exitCode={terminal.exit_code} running={running} />
        <CopyButton
          textToCopy={terminalText(terminal)}
          label="Copy output"
          variant="ghost"
        />
      </div>
      <div
        ref={followOutput}
        className="max-h-[60vh] overflow-auto font-mono text-xs leading-relaxed"
      >
        <p className="break-all whitespace-pre-wrap text-zinc-400">
          $ {terminal.command}
        </p>
        {terminal.stdout && (
          <pre className="break-all whitespace-pre-wrap text-zinc-200">
            {terminal.stdout}
          </pre>
        )}
        {terminal.stderr && (
          <pre className="break-all whitespace-pre-wrap text-danger">
            {terminal.stderr}
          </pre>
        )}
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
        className="self-start"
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
