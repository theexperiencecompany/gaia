import { Spinner } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { CliLoginApproval } from "@/features/integrations/components/CliLoginApproval";
import { RunsCommand } from "@/features/integrations/components/ConnectorKeyInfo";
import { useCliLogin } from "@/features/integrations/hooks/useCliLogin";
import { connectedAsLabel } from "@/utils/connectedAsLabel";

const TIMED_OUT = "The sign-in timed out before it was approved.";

function Progress({ label }: { label: string }) {
  return (
    <span className="flex items-center gap-2 text-xs text-zinc-400">
      <Spinner size="sm" />
      {label}
    </span>
  );
}

function Ended({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex flex-col items-start gap-2">
      <p role="alert" className="text-xs text-danger">
        {message}
      </p>
      <GaiaButton variant="primary" onPress={onRetry}>
        Try again
      </GaiaButton>
    </div>
  );
}

interface CliLoginFlowProps {
  integrationId: string;
  integrationName: string;
  /** The login command GAIA runs for the user, as the method card names it. */
  command: string;
  onSignedIn: (accountLabel: string) => void;
}

/** A connector's CLI sign-in, phase by phase: start it, approve it in the browser, and GAIA keeps the login. */
export function CliLoginFlow({
  integrationId,
  integrationName,
  command,
  onSignedIn,
}: CliLoginFlowProps) {
  const cli = useCliLogin(integrationId, onSignedIn);
  const program = command.split(" ")[0];
  if (cli.isStarting) return <Progress label={`Starting ${program}…`} />;
  if (cli.startError)
    return <Ended message={cli.startError} onRetry={cli.start} />;

  const { login } = cli;
  switch (login?.phase) {
    case undefined:
    case "cancelled":
      return (
        <div className="flex flex-col items-start gap-2">
          <GaiaButton variant="primary" onPress={cli.start}>
            Sign in with {integrationName}
          </GaiaButton>
          <RunsCommand command={command} />
        </div>
      );
    case "starting":
      return <Progress label={`Starting ${program}…`} />;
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
        />
      );
    case "completing":
      return <Progress label="Checking the sign-in…" />;
    case "connected":
      return (
        <div className="flex min-w-0 items-center gap-2 text-xs text-zinc-300">
          <CheckmarkCircle02Icon className="size-4 shrink-0 text-success" />
          <TruncatedText>{connectedAsLabel(login.accountLabel)}</TruncatedText>
        </div>
      );
    case "failed":
      return <Ended message={login.error} onRetry={cli.start} />;
    case "timed_out":
      return <Ended message={TIMED_OUT} onRetry={cli.start} />;
  }
}
