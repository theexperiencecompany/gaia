import { Input, InputGroup, Label, TextArea, TextField } from "@heroui/react";
import { KeyIcon, Upload01Icon } from "@icons";
import type { CredentialField, FieldInput } from "@shared/api/generated";
import { FileTrigger } from "react-aria-components";
import { inputVariants } from "@/components/shared/controlVariants";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";

const FILE_FIELD_ROWS = 4;

interface CredentialInputProps {
  field: CredentialField;
  value: string;
  onChange: (value: string) => void;
  isInvalid: boolean;
  isDisabled: boolean;
  /** sm is the chat card's compact field; md labels it inside the field. */
  size: "sm" | "md";
  /** A lone sm field names itself with its placeholder; its label is for screen readers only. */
  isLabelHidden: boolean;
  autoFocus?: boolean;
  focusRef?: (element: HTMLElement | null) => void;
}

function placeholderFor(
  field: CredentialField,
  isLabelHidden: boolean,
): string | undefined {
  if (field.placeholder) return field.placeholder;
  // The field's only name, beside its button on a phone-width card: the label alone fits.
  if (isLabelHidden) return field.label;
  if (field.input === "file") return `Paste your ${field.label}, or upload it`;
  return field.input === "text" ? undefined : `Paste your ${field.label}`;
}

interface ControlProps {
  input: FieldInput;
  placeholder: string | undefined;
  autoFocus?: boolean;
  focusRef?: (element: HTMLElement | null) => void;
}

/** The control inside the field: a masked input with a key, a plain input, or a textarea for a file. */
function FieldControl({
  input,
  placeholder,
  autoFocus,
  focusRef,
}: ControlProps) {
  switch (input) {
    case "file":
      return (
        <TextArea
          ref={focusRef}
          rows={FILE_FIELD_ROWS}
          placeholder={placeholder}
          autoFocus={autoFocus}
          spellCheck={false}
          className="font-mono text-xs"
        />
      );
    case "text":
      return (
        <Input
          ref={focusRef}
          placeholder={placeholder}
          autoComplete="off"
          autoFocus={autoFocus}
        />
      );
    case "secret":
      return (
        <InputGroup>
          <InputGroup.Prefix>
            <KeyIcon width={16} height={16} />
          </InputGroup.Prefix>
          <InputGroup.Input
            ref={focusRef}
            placeholder={placeholder}
            autoComplete="off"
            autoFocus={autoFocus}
          />
        </InputGroup>
      );
  }
}

/** One value a key method asks for: a secret, a plain value, or a whole file pasted or uploaded. */
export function CredentialInput({
  field,
  value,
  onChange,
  isInvalid,
  isDisabled,
  size,
  isLabelHidden,
  autoFocus,
  focusRef,
}: CredentialInputProps) {
  const input = field.input ?? "secret";
  const textField = (
    <TextField
      className={
        size === "sm"
          ? inputVariants({ size: "sm", className: "w-full min-w-0 flex-1" })
          : fieldVariants({
              labelPlacement: "inside",
              className: "w-full min-w-0 flex-1",
            })
      }
      name={field.name}
      type={input === "secret" ? "password" : "text"}
      value={value}
      onChange={onChange}
      isRequired
      isInvalid={isInvalid}
      isDisabled={isDisabled}
    >
      <Label className={isLabelHidden ? "sr-only" : undefined}>
        {field.label}
      </Label>
      <FieldControl
        input={input}
        placeholder={placeholderFor(field, isLabelHidden)}
        autoFocus={autoFocus}
        focusRef={focusRef}
      />
    </TextField>
  );
  if (input !== "file") return textField;
  return (
    <div className="flex w-full flex-col items-end gap-1.5">
      {textField}
      <FileTrigger
        onSelect={(files) => {
          const file = files?.[0];
          if (file) void file.text().then(onChange);
        }}
      >
        <GaiaButton
          size="sm"
          variant="ghost"
          tone="muted"
          isDisabled={isDisabled}
        >
          <Upload01Icon className="size-3.5" />
          Upload {field.label}
        </GaiaButton>
      </FileTrigger>
    </div>
  );
}
