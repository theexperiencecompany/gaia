import { Spinner } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { CliLoginApproval } from "@/features/integrations/components/CliLoginApproval";
import { ViewTerminalButton } from "@/features/integrations/components/ConnectorTerminal";
import { useCliLogin } from "@/features/integrations/hooks/useCliLogin";
import type { CliLoginState } from "@/features/integrations/types";
import { connectedAsLabel } from "@/utils/connectedAsLabel";

const TIMED_OUT = "The sign-in timed out before it was approved.";
const LIVE_PHASES: ReadonlySet<string> = new Set([
  "starting",
  "waiting",
  "completing",
]);

interface StatusRowProps {
  children: ReactNode;
  /** The quiet action at the row's end. */
  action?: ReactNode;
}

/** A status on the left and its quiet action on the right, so neither needs a row of its own. */
function StatusRow({ children, action }: StatusRowProps) {
  return (
    <div className="flex w-full min-w-0 items-center justify-between gap-2 text-xs text-zinc-400">
      {children}
      {action}
    </div>
  );
}

function Progress({ label, action }: { label: string; action?: ReactNode }) {
  return (
    <StatusRow action={action}>
      <span className="flex items-center gap-2">
        <Spinner size="sm" />
        {label}
      </span>
    </StatusRow>
  );
}

interface EndedProps {
  message: string;
  onRetry: () => void;
  terminalButton?: ReactNode;
}

function Ended({ message, onRetry, terminalButton }: EndedProps) {
  return (
    <div className="flex w-full flex-col items-start gap-2">
      <p role="alert" className="text-xs text-danger">
        {message}
      </p>
      <div className="flex items-center gap-1">
        <GaiaButton variant="primary" onPress={onRetry}>
          Try again
        </GaiaButton>
        {terminalButton}
      </div>
    </div>
  );
}

interface CliLoginPhaseProps {
  login: CliLoginState | null | undefined;
  integrationName: string;
  cli: ReturnType<typeof useCliLogin>;
  terminalButton: ReactNode;
}

function CliLoginPhase({
  login,
  integrationName,
  cli,
  terminalButton,
}: CliLoginPhaseProps) {
  switch (login?.phase) {
    case undefined:
    case "cancelled":
      return (
        <div className="flex flex-col items-start gap-2">
          <GaiaButton variant="primary" onPress={cli.start}>
            Sign in with {integrationName}
          </GaiaButton>
          <span className="text-xs text-zinc-500">
            Signs in through {integrationName}'s own login
          </span>
        </div>
      );
    case "starting":
      return <Progress label="Starting the sign-in…" />;
    case "waiting":
      return (
        <CliLoginApproval
          integrationName={integrationName}
          login={login}
          onSubmitCode={(code) => cli.submitCode(login.sessionId, code)}
          isSubmittingCode={cli.isSubmittingCode}
          codeError={cli.codeError}
          onCancel={cli.cancel}
          isCancelling={cli.isCancelling}
          terminalButton={terminalButton}
        />
      );
    case "completing":
      return <Progress label="Checking the sign-in…" action={terminalButton} />;
    case "connected":
      return (
        <StatusRow action={terminalButton}>
          <span className="flex min-w-0 items-center gap-2 text-zinc-300">
            <CheckmarkCircle02Icon className="size-4 shrink-0 text-success" />
            <TruncatedText>
              {connectedAsLabel(login.accountLabel)}
            </TruncatedText>
          </span>
        </StatusRow>
      );
    case "failed":
      return (
        <Ended
          message={login.error}
          onRetry={cli.start}
          terminalButton={terminalButton}
        />
      );
    case "timed_out":
      return (
        <Ended
          message={TIMED_OUT}
          onRetry={cli.start}
          terminalButton={terminalButton}
        />
      );
  }
}

interface CliLoginFlowProps {
  integrationId: string;
  integrationName: string;
  onSignedIn: (accountLabel: string) => void;
}

/** A connector's CLI sign-in, phase by phase: start it, approve it in the browser, and GAIA keeps the login. */
export function CliLoginFlow({
  integrationId,
  integrationName,
  onSignedIn,
}: CliLoginFlowProps) {
  const cli = useCliLogin(integrationId, onSignedIn);
  if (cli.isStarting) {
    return <Progress label="Starting the sign-in…" />;
  }
  if (cli.startError)
    return <Ended message={cli.startError} onRetry={cli.start} />;

  const { login } = cli;
  const terminalButton = login?.terminal && (
    <ViewTerminalButton
      terminal={login.terminal}
      title={`Signing in to ${integrationName}`}
      running={LIVE_PHASES.has(login.phase)}
    />
  );
  return (
    <div className="flex w-full flex-col items-start gap-2">
      <CliLoginPhase
        login={login}
        integrationName={integrationName}
        cli={cli}
        terminalButton={terminalButton}
      />
    </div>
  );
}
