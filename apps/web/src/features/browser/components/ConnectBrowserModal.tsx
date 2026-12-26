"use client";

import { Modal, Skeleton, Tabs } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useEffect, useState } from "react";
import { fillVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import CopyButton from "@/components/ui/CopyButton";
import { useWindowOrigin } from "@/hooks/ui/useWindowOrigin";
import { type ConnectRunner, SAVED_LOGIN_TTL_DAYS } from "../constants";
import { useImportToken } from "../hooks/useImportToken";
import {
  buildConnectCommand,
  connectApiOverride,
  connectRunnersFor,
  formatCountdown,
} from "../utils";

/** Countdown turns amber inside the last minute so the user acts before it dies. */
const EXPIRY_WARNING_SECONDS = 60;

/** Tab labels; curl comes first because it needs nothing installed. */
const RUNNER_TITLES: Record<ConnectRunner, string> = {
  curl: "curl",
  npx: "npx",
  pnpm: "pnpm",
  bun: "bun",
  source: "from source",
};

const FACTS: readonly string[] = [
  "Cookies only, never passwords. Your OS may ask permission once.",
  "It detects your browser and asks which sites to sync.",
  `Encrypted. Expires ${SAVED_LOGIN_TTL_DAYS} days after last use; forget any site here.`,
];

/** A tonal card on the dialog, per the dark-card contract. */
function Surface({
  label,
  children,
  glass = false,
}: Readonly<{
  label?: string;
  children: ReactNode;
  glass?: boolean;
}>) {
  return (
    <section
      className={surfaceVariants({
        tone: glass ? "panel" : "card",
        className: "flex flex-col gap-3",
      })}
    >
      {label && <p className="text-xs text-ink-faint">{label}</p>}
      {children}
    </section>
  );
}

/** One line, never wrapped: a long code scrolls sideways rather than breaking. */
function CommandBlock({ command }: Readonly<{ command: string }>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        pad: "none",
        className: "flex items-center gap-2 py-2 pr-2 pl-3",
      })}
    >
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-nowrap text-accent text-xs">
        {command}
      </code>
      <CopyButton textToCopy={command} />
    </div>
  );
}

function CodeStatus({
  text,
  action,
  onAction,
}: Readonly<{
  text: string;
  action: string;
  onAction: () => void;
}>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        className:
          "flex items-center justify-between gap-3 text-sm text-ink-muted",
      })}
    >
      <span>{text}</span>
      <GaiaButton size="sm" onPress={onAction} variant="primary">
        {action}
      </GaiaButton>
    </div>
  );
}

/** The code panel's one visible state: loading, failed, expired, or the command. */
function CommandPanel({
  command,
  runner,
  secondsLeft,
  isMinting,
  isExpired,
  error,
  onMint,
}: Readonly<{
  command: string | null;
  runner: ConnectRunner;
  secondsLeft: number;
  isMinting: boolean;
  isExpired: boolean;
  error: Error | null;
  onMint: () => void;
}>) {
  if (isMinting || (!command && !error && !isExpired)) {
    return <Skeleton className="h-10 w-full rounded-xl" />;
  }
  if (error) {
    return (
      <CodeStatus
        text="Couldn't get a code."
        action="Try again"
        onAction={onMint}
      />
    );
  }
  if (isExpired || !command) {
    return (
      <CodeStatus text="Code expired." action="New code" onAction={onMint} />
    );
  }
  const warning = secondsLeft <= EXPIRY_WARNING_SECONDS;
  return (
    <>
      <CommandBlock command={command} />
      <p className={`text-xs ${warning ? "text-warning" : "text-ink-faint"}`}>
        {runner === "source" ? "Run from the repo root. " : ""}
        Expires in {formatCountdown(secondsLeft)}
      </p>
    </>
  );
}

function FactsList() {
  return (
    <ul className="flex flex-col gap-2">
      {FACTS.map((fact) => (
        <li key={fact} className="flex items-center gap-2.5">
          <span className="size-1.5 shrink-0 rounded-full bg-ink-ghost" />
          <span className="text-xs text-ink-muted">{fact}</span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Rendered inside `<ModalContent>`, so it unmounts when the modal closes: a
 * fresh code is minted on every open and nothing needs resetting.
 */
function ConnectBrowserBody({ onClose }: Readonly<{ onClose: () => void }>) {
  const { token, secondsLeft, isExpired, isMinting, error, mint } =
    useImportToken();
  const [runner, setRunner] = useState<ConnectRunner>("curl");

  useEffect(() => {
    mint();
  }, [mint]);

  const apiBaseUrl = process.env.NEXT_PUBLIC_API_BASE_URL;
  // Empty on the server and during hydration, when no command can be built yet.
  const pageOrigin = useWindowOrigin();
  const apiOrigin =
    apiBaseUrl && pageOrigin
      ? connectApiOverride(apiBaseUrl, pageOrigin)
      : null;
  const runners = connectRunnersFor(apiOrigin);
  const command =
    token && apiBaseUrl && pageOrigin
      ? buildConnectCommand({ token, apiOrigin, runner })
      : null;

  return (
    <>
      <Modal.Header>
        <Modal.Heading>Import browser logins</Modal.Heading>
      </Modal.Header>
      <Modal.Body className="flex flex-col gap-3">
        <Surface label="Run in Terminal">
          <Tabs
            className={shapeVariants({ shape: "pill" })}
            selectedKey={runner}
            onSelectionChange={(key) => setRunner(key as ConnectRunner)}
          >
            <Tabs.List
              aria-label="How to run it"
              className={fillVariants({ fill: "panel" })}
            >
              {runners.map((r) => (
                <Tabs.Tab key={r} id={r}>
                  {RUNNER_TITLES[r]}
                </Tabs.Tab>
              ))}
            </Tabs.List>
          </Tabs>
          <CommandPanel
            command={command}
            runner={runner}
            secondsLeft={secondsLeft}
            isMinting={isMinting}
            isExpired={isExpired}
            error={error}
            onMint={mint}
          />
        </Surface>

        <Surface glass>
          <FactsList />
        </Surface>
      </Modal.Body>
      <Modal.Footer className="items-center justify-between">
        <p className="text-xs text-ink-faint">
          macOS or Linux, with Chromium browsers and Firefox.
        </p>
        <GaiaButton size="sm" onPress={onClose} variant="primary">
          Done
        </GaiaButton>
      </Modal.Footer>
    </>
  );
}

interface ConnectBrowserModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export function ConnectBrowserModal({
  isOpen,
  onClose,
}: Readonly<ConnectBrowserModalProps>) {
  return (
    <Modal isOpen={isOpen} onOpenChange={(open) => !open && onClose()}>
      <Modal.Backdrop>
        <Modal.Container size="lg">
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <ConnectBrowserBody onClose={onClose} />
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
