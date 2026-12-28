import type { ConnectorCardInfo } from "@gaia/shared/api/generated";
import type { KeyCredentials } from "@gaia/shared/cards/useInlineConnect";
import { useState } from "react";
import { Button } from "./button";
import { Box, Text } from "./elements";
import { TextEntry } from "./field";
import { useIntegrationPages } from "./integrations";

type ConnectMethod = ConnectorCardInfo["methods"][number];

interface ConnectorConnectProps {
  integrationId: string;
  integrationName: string;
  methods: ConnectMethod[];
  connector: ConnectorCardInfo | null;
  size: "sm" | "md";
  submitLabel: string;
  isPending: boolean;
  error: string | null;
  /** The service rejected the key: its secrets clear, plain values stay. */
  isRefused: boolean;
  onSubmitKey: (credentials: KeyCredentials) => void;
  onSignedIn: (accountLabel: string) => void;
}

/** The key method whose every field can be typed; a config file or a CLI sign-in needs the web. */
const typedKey = (methods: ConnectMethod[]) =>
  methods.find(
    (method) =>
      method.kind === "key" &&
      method.fields.every((field) => field.input !== "file"),
  );

/** Connecting one integration from the phone's chat card: its key typed here, anything else on the web. */
export function ConnectorConnect({
  integrationId,
  methods,
  connector,
  submitLabel,
  isPending,
  error,
  isRefused,
  onSubmitKey,
}: ConnectorConnectProps) {
  const [values, setValues] = useState<Record<string, string>>({});
  const { openIntegration } = useIntegrationPages();
  const method = typedKey(methods);
  const [clearedRefusal, setClearedRefusal] = useState(false);
  if (isRefused !== clearedRefusal) {
    setClearedRefusal(isRefused);
    if (isRefused && method?.kind === "key") {
      const plain = method.fields.filter((field) => field.input === "text");
      setValues(
        Object.fromEntries(
          plain.map(({ name }) => [name, values[name] ?? ""] as const),
        ),
      );
    }
  }

  if (method?.kind !== "key") {
    return (
      <Button onPress={() => openIntegration(integrationId)}>
        <Text>Connect on the web</Text>
      </Button>
    );
  }
  return (
    <Box className="flex flex-col gap-2.5">
      {method.fields.map(({ name, label, input }) => (
        <TextEntry
          key={name}
          value={values[name] ?? ""}
          onChange={(value) =>
            setValues((current) => ({ ...current, [name]: value }))
          }
          placeholder={label}
          isSecret={input !== "text"}
          isDisabled={isPending}
        />
      ))}
      {error && <Text className="text-xs text-danger">{error}</Text>}
      {connector && (
        <Text className="text-xs text-ink-faint">
          Your key goes only to {connector.allowedHosts.join(", ")}
        </Text>
      )}
      <Button
        isPending={isPending}
        isDisabled={method.fields.some(({ name }) => !values[name]?.trim())}
        onPress={() => onSubmitKey({ connector_fields: values })}
      >
        {submitLabel}
      </Button>
    </Box>
  );
}
