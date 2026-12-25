import { useState } from "react";
import { TextInput, View } from "react-native";
import { useHold } from "@/lib/holds";
import { cn } from "@/lib/utils";
import { useColors } from "@/ui/theme";
import { Text } from "./elements";

/** Words typed into a field are kept nowhere else until they are sent. */
function useTyped(value: string, onChange: (value: string) => void) {
  const [isTyped, setIsTyped] = useState(false);
  useHold(isTyped && value !== "");
  return (text: string) => {
    setIsTyped(true);
    onChange(text);
  };
}

interface FieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  error?: string;
  isMultiline?: boolean;
  /** A key or a password: hidden as it is typed, and left as it is. */
  isSecret?: boolean;
  /** Return on a one-line field. */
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
  isSecret = false,
  onSubmit,
  className,
}: FieldProps) {
  const colors = useColors();
  const [isFocused, setIsFocused] = useState(false);
  const type = useTyped(value, onChange);
  return (
    <View className={cn("gap-1", className)}>
      <View
        className={cn(
          "rounded-2xl border bg-input px-4 py-2.5",
          error
            ? "border-danger"
            : isFocused
              ? "border-accent"
              : "border-transparent",
        )}
      >
        <Text className="text-xs text-ink-muted">{label}</Text>
        <TextInput
          accessibilityLabel={label}
          className={cn("p-0 text-base text-ink", isMultiline && "min-h-32")}
          style={{ fontFamily: "Inter_400Regular" }}
          value={value}
          onChangeText={type}
          placeholder={placeholder}
          placeholderTextColor={colors.textMuted}
          multiline={isMultiline}
          secureTextEntry={isSecret}
          autoCorrect={!isSecret}
          autoCapitalize={isSecret ? "none" : "sentences"}
          textAlignVertical={isMultiline ? "top" : "center"}
          submitBehavior={isMultiline ? "newline" : "submit"}
          onSubmitEditing={onSubmit}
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
  const colors = useColors();
  const type = useTyped(value, onChange);
  return (
    <TextInput
      accessibilityLabel={label}
      className={cn(
        "h-9 min-w-36 shrink rounded-xl bg-tint px-3 py-0 text-sm text-ink",
        isDisabled && "opacity-50",
        className,
      )}
      style={{ fontFamily: "Inter_400Regular" }}
      value={value}
      onChangeText={type}
      placeholder={placeholder}
      placeholderTextColor={colors.textSecondary}
      editable={!isDisabled}
      secureTextEntry={isSecret}
      autoCorrect={false}
      autoCapitalize="none"
      returnKeyType="done"
    />
  );
}
