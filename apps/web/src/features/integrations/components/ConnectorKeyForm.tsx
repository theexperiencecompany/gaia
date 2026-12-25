import { Form } from "@heroui/react";
import type { CredentialField } from "@shared/api/generated";
import { useEffect, useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { CredentialInput } from "@/features/integrations/components/CredentialInput";

/** Under stacked fields the button lines up with the card's other actions, or the modal's. */
const STACKED_BUTTON_PLACEMENT = { sm: "self-start", md: "self-end" } as const;

interface ConnectorKeyFormProps {
  fields: CredentialField[];
  submitLabel: string;
  isPending: boolean;
  /** Why the last try failed, shown under the fields. */
  error: string | null;
  /** The service rejected the key: its secrets clear, plain values stay. Any other failure keeps both. */
  isRefused: boolean;
  onSubmit: (values: Record<string, string>) => void;
  /** Told what is typed so far, for a card that shows where the credential will go. */
  onValuesChange?: (values: Record<string, string>) => void;
  /** sm is the chat card's: a lone field sits beside its button. md labels each field inside it. */
  size: "sm" | "md";
  autoFocus?: boolean;
}

/**
 * The fields a key method asks for, in order, and the button that connects once every
 * one is filled. The values live only here, so they leave with the form.
 */
export function ConnectorKeyForm({
  fields,
  submitLabel,
  isPending,
  error,
  isRefused,
  onSubmit,
  onValuesChange,
  size,
  autoFocus,
}: ConnectorKeyFormProps) {
  const [values, setValues] = useState<Record<string, string>>({});
  const firstField = useRef<HTMLElement | null>(null);
  const wasPending = useRef(false);
  useEffect(() => {
    if (wasPending.current && !isPending && isRefused) {
      setValues((current) =>
        Object.fromEntries(
          Object.entries(current).filter(
            ([name]) => fields.find((f) => f.name === name)?.input === "text",
          ),
        ),
      );
      firstField.current?.focus();
    }
    wasPending.current = isPending;
  }, [isPending, isRefused, fields]);

  const isComplete = fields.every((field) => values[field.name]?.trim());
  const isInline = size === "sm" && fields.length === 1;
  const button = (
    <GaiaButton
      type="submit"
      variant="primary"
      isPending={isPending}
      isDisabled={!isComplete}
    >
      {submitLabel}
    </GaiaButton>
  );

  return (
    <Form
      className="flex w-full flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (isComplete && !isPending) onSubmit(values);
      }}
    >
      <div
        className={
          isInline ? "flex w-full items-start gap-2" : "flex flex-col gap-2"
        }
      >
        {fields.map((field, index) => (
          <CredentialInput
            key={field.name}
            field={field}
            value={values[field.name] ?? ""}
            onChange={(value) => {
              const next = { ...values, [field.name]: value };
              setValues(next);
              onValuesChange?.(next);
            }}
            isInvalid={isRefused}
            isDisabled={isPending}
            size={size}
            isLabelHidden={isInline}
            autoFocus={autoFocus && index === 0}
            focusRef={
              index === 0
                ? (element) => {
                    firstField.current = element;
                  }
                : undefined
            }
          />
        ))}
        {isInline && button}
      </div>
      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
      {!isInline && (
        <div className={STACKED_BUTTON_PLACEMENT[size]}>{button}</div>
      )}
    </Form>
  );
}
