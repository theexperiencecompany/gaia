import { FieldError, Input, Label, TextArea, TextField } from "@heroui/react";
import { inputVariants } from "@/components/shared/controlVariants";
import { fieldVariants } from "@/components/shared/fieldVariants";

interface FieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  error?: string;
  isMultiline?: boolean;
  /** Enter in a one-line field. */
  onSubmit?: () => void;
  className?: string;
}

export function Field({
  label,
  value,
  onChange,
  placeholder,
  error,
  isMultiline = false,
  onSubmit,
  className,
}: Readonly<FieldProps>) {
  return (
    <TextField
      className={fieldVariants({
        labelPlacement: "inside",
        className: [inputVariants({ size: "sm" }), className],
      })}
      value={value}
      onChange={onChange}
      isInvalid={!!error}
    >
      <Label>{label}</Label>
      {isMultiline ? (
        <TextArea placeholder={placeholder} rows={5} />
      ) : (
        <Input
          placeholder={placeholder}
          onKeyDown={(event) => {
            // Enter that confirms an IME candidate is not a submit.
            if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
            event.preventDefault();
            onSubmit?.();
          }}
        />
      )}
      <FieldError>{error}</FieldError>
    </TextField>
  );
}

interface TextEntryProps {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  "aria-label"?: string;
  isSecret?: boolean;
  isDisabled?: boolean;
  className?: string;
}

/** A bare one-line field that sits in a row with its buttons. */
export function TextEntry({
  value,
  onChange,
  placeholder,
  "aria-label": label = placeholder,
  isSecret = false,
  isDisabled,
  className,
}: Readonly<TextEntryProps>) {
  return (
    <TextField
      className={inputVariants({ size: "sm", className })}
      value={value}
      onChange={onChange}
      isDisabled={isDisabled}
      aria-label={label}
      type={isSecret ? "password" : "text"}
    >
      <Input placeholder={placeholder} autoComplete="off" />
    </TextField>
  );
}
