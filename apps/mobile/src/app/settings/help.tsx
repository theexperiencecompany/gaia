import type { SupportRequestCreate } from "@gaia/shared/api/generated";
import { useMutation } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { useState } from "react";
import { toast } from "sonner-native";
import { supportApi } from "@/components/card-kit/app";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field } from "@/components/card-kit/field";
import { Tick02Icon } from "@/components/icons";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";

const REQUEST_TYPES = [
  { type: "support", label: "Get help" },
  { type: "feature", label: "Suggest a feature" },
] as const;

/** The API rejects a shorter description. */
const MIN_DESCRIPTION_LENGTH = 10;

export default function HelpRoute() {
  const router = useRouter();
  const [request, setRequest] = useState<SupportRequestCreate>({
    type: "support",
    title: "",
    description: "",
  });
  const { mutate, isPending } = useMutation({
    mutationFn: supportApi.submitRequest,
    onSuccess: () => {
      toast.success("Sent. We'll reply by email.");
      router.back();
    },
    onError: (error) =>
      toast.error("Couldn't send your message", {
        description: error.message,
      }),
  });
  const title = request.title.trim();
  const description = request.description.trim();

  return (
    <SettingsScreen title="Help and feedback">
      <SettingsGroup>
        {REQUEST_TYPES.map(({ type, label }) => (
          <SettingsRow
            key={type}
            label={label}
            trailing={
              request.type === type ? (
                <Tick02Icon size={18} className="text-accent" />
              ) : null
            }
            onPress={() => setRequest({ ...request, type })}
          />
        ))}
      </SettingsGroup>
      <Field
        label="Subject"
        value={request.title}
        onChange={(value) => setRequest({ ...request, title: value })}
      />
      <Field
        label="Details"
        value={request.description}
        onChange={(value) => setRequest({ ...request, description: value })}
        placeholder="At least 10 characters"
        isMultiline
      />
      <Button
        isDisabled={!title || description.length < MIN_DESCRIPTION_LENGTH}
        isPending={isPending}
        onPress={() => mutate({ type: request.type, title, description })}
      >
        <Text>Send</Text>
      </Button>
    </SettingsScreen>
  );
}
