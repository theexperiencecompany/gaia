import { useState } from "react";
import { TextInput, View } from "react-native";
import { cn } from "@/lib/utils";
import { Text } from "./elements";

interface FieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  error?: string;
  isMultiline?: boolean;
  /** Return on a one-line field. */
  onSubmit?: () => void;
  maxLength?: number;
  /** Opens the keyboard as the field appears. */
  isFocusedAtOnce?: boolean;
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
  maxLength,
  isFocusedAtOnce = false,
  className,
}: FieldProps) {
  const [isFocused, setIsFocused] = useState(false);
  return (
    <View className={cn("gap-1", className)}>
      <View
        className={cn(
          "rounded-2xl border bg-zinc-800 px-4 py-2.5",
          error
            ? "border-danger"
            : isFocused
              ? "border-accent"
              : "border-transparent",
        )}
      >
        <Text className="text-xs text-zinc-400">{label}</Text>
        <TextInput
          accessibilityLabel={label}
          className={cn(
            "p-0 text-base text-zinc-100",
            isMultiline && "min-h-32",
          )}
          style={{ fontFamily: "Inter_400Regular" }}
          value={value}
          onChangeText={onChange}
          placeholder={placeholder}
          placeholderTextColor="#71717a"
          multiline={isMultiline}
          textAlignVertical={isMultiline ? "top" : "center"}
          submitBehavior={isMultiline ? "newline" : "submit"}
          onSubmitEditing={onSubmit}
          maxLength={maxLength}
          autoFocus={isFocusedAtOnce}
          onFocus={() => setIsFocused(true)}
          onBlur={() => setIsFocused(false)}
        />
      </View>
      {error ? <Text className="px-1 text-xs text-danger">{error}</Text> : null}
    </View>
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
  isDisabled = false,
  className,
}: TextEntryProps) {
  return (
    <TextInput
      accessibilityLabel={label}
      className={cn(
        "h-9 min-w-36 shrink rounded-xl bg-zinc-700/40 px-3 py-0 text-sm text-zinc-100",
        isDisabled && "opacity-50",
        className,
      )}
      style={{ fontFamily: "Inter_400Regular" }}
      value={value}
      onChangeText={onChange}
      placeholder={placeholder}
      placeholderTextColor="#a1a1aa"
      editable={!isDisabled}
      secureTextEntry={isSecret}
      autoCorrect={false}
      autoCapitalize="none"
      returnKeyType="done"
    />
  );
}
