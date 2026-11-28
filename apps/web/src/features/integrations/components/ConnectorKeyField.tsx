import { FieldError, InputGroup, Label, TextField } from "@heroui/react";
import { KeyIcon } from "@icons";
import type { ConnectorCardInfo } from "@shared/api/generated";
import type { ReactNode, Ref } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { ConnectorKeyInfo } from "@/features/integrations/components/ConnectorKeyInfo";

const DEFAULT_KEY_LABEL = "API token";

/** The connect button's label: a connector's key is checked against its service before it is saved. */
export function keyActionLabel(
  connector: ConnectorCardInfo | null | undefined,
  isPending: boolean,
  idleLabel: string,
): string {
  return isPending && connector ? "Verifying…" : idleLabel;
}

interface ConnectorKeyFieldProps {
  connector: ConnectorCardInfo | null | undefined;
  value: string;
  onChange: (value: string) => void;
  error?: string | null;
  isDisabled?: boolean;
  autoFocus?: boolean;
  inputRef?: Ref<HTMLInputElement>;
  /** sm is the chat card's one-line field, its label for screen readers only; md labels it inside the field. */
  size: "sm" | "md";
  /** Rendered beside the field, such as the card's connect button. */
  action?: ReactNode;
}

/** The key or token entry for a bearer integration: the field, its error and, for a connector, where the key goes. */
export function ConnectorKeyField({
  connector,
  value,
  onChange,
  error,
  isDisabled,
  autoFocus,
  inputRef,
  size,
  action,
}: ConnectorKeyFieldProps) {
  const keyLabel = connector?.keyLabel ?? DEFAULT_KEY_LABEL;
  return (
    <div className="flex w-full flex-col gap-2.5">
      <div className="flex w-full items-start gap-2">
        <TextField
          className={
            size === "sm"
              ? inputVariants({ size: "sm", className: "min-w-0 flex-1" })
              : fieldVariants({
                  labelPlacement: "inside",
                  className: "min-w-0 flex-1",
                })
          }
          name="bearerToken"
          type="password"
          value={value}
          onChange={onChange}
          isRequired
          isInvalid={!!error}
          isDisabled={isDisabled}
        >
          <Label className={size === "sm" ? "sr-only" : undefined}>
            {keyLabel}
          </Label>
          <InputGroup>
            <InputGroup.Prefix>
              <KeyIcon width={16} height={16} />
            </InputGroup.Prefix>
            <InputGroup.Input
              ref={inputRef}
              placeholder={`Paste your ${keyLabel}`}
              autoComplete="off"
              autoFocus={autoFocus}
            />
          </InputGroup>
          {error && <FieldError>{error}</FieldError>}
        </TextField>
        {action}
      </div>
      {connector && <ConnectorKeyInfo connector={connector} />}
    </div>
  );
}
