import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field } from "@/components/card-kit/field";

interface KeyFieldProps {
  name: string;
  /** What the button does with the key. */
  label: string;
  isConnecting: boolean;
  failure: string | null;
  onSubmit: (key: string) => void;
}

/** Asks for the API key an integration signs in with. It is kept nowhere on the phone. */
export function KeyField({
  name,
  label,
  isConnecting,
  failure,
  onSubmit,
}: KeyFieldProps) {
  const [key, setKey] = useState("");
  const typed = key.trim();
  const submit = () => {
    if (typed && !isConnecting) onSubmit(typed);
  };
  return (
    <View className="gap-3">
      <Text className="text-sm text-ink-muted">
        {`${name} signs in with an API key. You'll find it in your ${name} account.`}
      </Text>
      <Field
        label="API key or token"
        value={key}
        onChange={setKey}
        onSubmit={submit}
        error={failure ?? undefined}
        isSecret
      />
      <Button isDisabled={!typed} isPending={isConnecting} onPress={submit}>
        <Text>{label}</Text>
      </Button>
    </View>
  );
}
