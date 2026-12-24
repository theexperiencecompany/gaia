import {
  FieldError,
  Form,
  Input,
  Label,
  Spinner,
  TextField,
} from "@heroui/react";
import { SquareArrowUpRight02Icon } from "@icons";
import type { CliLoginWaiting } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import CopyButton from "@/components/ui/CopyButton";

interface CodeBackFormProps {
  integrationName: string;
  error: string | null;
  isPending: boolean;
  onSubmit: (code: string) => void;
}

/** The code the provider shows after approval, for GAIA to type back into the CLI; kept on a refusal. */
function CodeBackForm({
  integrationName,
  error,
  isPending,
  onSubmit,
}: CodeBackFormProps) {
  const [code, setCode] = useState("");
  return (
    <Form
      className="flex w-full flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (code.trim() && !isPending) onSubmit(code.trim());
      }}
    >
      <TextField
        className="w-full"
        name="code"
        value={code}
        onChange={setCode}
        isRequired
        isInvalid={!!error}
        isDisabled={isPending}
      >
        <Label>Paste the code {integrationName} shows after you approve</Label>
        <Input autoComplete="off" spellCheck={false} className="font-mono" />
        {error && <FieldError>{error}</FieldError>}
      </TextField>
      <GaiaButton
        type="submit"
        variant="primary"
        isPending={isPending}
        isDisabled={!code.trim()}
        className="self-start"
      >
        Submit
      </GaiaButton>
    </Form>
  );
}

interface CliLoginApprovalProps {
  integrationName: string;
  login: CliLoginWaiting;
  onSubmitCode: (code: string) => void;
  isSubmittingCode: boolean;
  /** Why the last code was refused: the request's own failure, else the CLI's. */
  codeError: string | null;
  onCancel: () => void;
  isCancelling: boolean;
  /** The terminal entry point, grouped with Cancel as the step's quiet actions. */
  terminalButton?: ReactNode;
}

/** The sign-in waiting on the user: one primary way to approve, the code for that page, then status beside the quiet actions. */
export function CliLoginApproval({
  integrationName,
  login,
  onSubmitCode,
  isSubmittingCode,
  codeError,
  onCancel,
  isCancelling,
  terminalButton,
}: CliLoginApprovalProps) {
  return (
    <div className="flex w-full flex-col gap-3">
      <LinkButton
        href={login.verificationUrl}
        target="_blank"
        rel="noreferrer"
        variant="primary"
        fullWidth
      >
        Open the sign-in page
        <SquareArrowUpRight02Icon className="size-4" />
      </LinkButton>
      {login.userCode && (
        <div
          className={surfaceVariants({
            tone: "inset",
            size: "sm",
            className: "flex flex-col gap-1.5",
          })}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-2xl font-semibold tracking-widest text-ink">
              {login.userCode}
            </span>
            <CopyButton
              textToCopy={login.userCode}
              label="Copy code"
              variant="ghost"
            />
          </div>
          <p className="text-xs text-ink-muted">
            Enter this code there, then approve.
          </p>
        </div>
      )}
      {login.needsCode && (
        <CodeBackForm
          integrationName={integrationName}
          error={codeError ?? login.codeError ?? null}
          isPending={isSubmittingCode}
          onSubmit={onSubmitCode}
        />
      )}
      <div className="flex items-center justify-between gap-2">
        {login.needsCode ? (
          <span />
        ) : (
          <span className="flex items-center gap-2 text-xs text-ink-muted">
            <Spinner size="sm" />
            Waiting for you to approve
          </span>
        )}
        <div className="flex items-center">
          <GaiaButton
            variant="text"
            size="sm"
            tone="muted"
            isPending={isCancelling}
            onPress={onCancel}
          >
            Cancel
          </GaiaButton>
          {terminalButton}
        </div>
      </div>
    </div>
  );
}
