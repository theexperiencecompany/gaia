import {
  FieldError,
  Form,
  Input,
  Label,
  Spinner,
  TextField,
} from "@heroui/react";
import {
  CheckmarkCircle02Icon,
  Copy01Icon,
  SquareArrowUpRight02Icon,
} from "@icons";
import type { CliLoginWaiting } from "@shared/api/generated";
import { useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { copyWithFeedback } from "@/lib/clipboard";

const COPIED_FEEDBACK_MS = 1800;

function CopyCodeButton({ code }: { code: string }) {
  const [copied, setCopied] = useState(false);
  const reset = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (reset.current) clearTimeout(reset.current);
    },
    [],
  );
  const copy = () => {
    void copyWithFeedback(code).then((landed) => {
      if (!landed) return;
      setCopied(true);
      if (reset.current) clearTimeout(reset.current);
      reset.current = setTimeout(() => setCopied(false), COPIED_FEEDBACK_MS);
    });
  };
  return (
    <GaiaButton
      isIconOnly
      size="sm"
      variant="ghost"
      tone={copied ? "default" : "muted"}
      aria-label={copied ? "Copied" : "Copy code"}
      onPress={copy}
    >
      {copied ? (
        <CheckmarkCircle02Icon className="size-4 text-success" />
      ) : (
        <Copy01Icon className="size-4" />
      )}
    </GaiaButton>
  );
}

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
}

/** The sign-in waiting on the user: where to approve it, the code to enter there, and any code to bring back. */
export function CliLoginApproval({
  integrationName,
  login,
  onSubmitCode,
  isSubmittingCode,
  codeError,
  onCancel,
  isCancelling,
}: CliLoginApprovalProps) {
  return (
    <div className="flex w-full flex-col gap-3">
      <LinkButton
        href={login.verificationUrl}
        target="_blank"
        rel="noreferrer"
        variant="primary"
        size="lg"
        fullWidth
      >
        Open {integrationName}
        <SquareArrowUpRight02Icon className="size-4" />
      </LinkButton>
      {login.userCode && (
        <div className="flex flex-col gap-2 rounded-2xl bg-zinc-900 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-2xl font-semibold tracking-widest text-zinc-100">
              {login.userCode}
            </span>
            <CopyCodeButton code={login.userCode} />
          </div>
          <p className="text-xs text-zinc-400">
            Enter this code, then approve. GAIA finishes the rest.
          </p>
        </div>
      )}
      {login.needsCode ? (
        <CodeBackForm
          integrationName={integrationName}
          error={codeError ?? login.codeError ?? null}
          isPending={isSubmittingCode}
          onSubmit={onSubmitCode}
        />
      ) : (
        <>
          {!login.userCode && (
            <p className="text-xs text-zinc-400">
              Approve the sign-in there. GAIA finishes the rest.
            </p>
          )}
          <span className="flex items-center gap-2 text-xs text-zinc-400">
            <Spinner size="sm" />
            Waiting for you to approve
          </span>
        </>
      )}
      <GaiaButton
        variant="text"
        size="sm"
        tone="muted"
        className="self-start"
        isPending={isCancelling}
        onPress={onCancel}
      >
        Cancel
      </GaiaButton>
    </div>
  );
}
