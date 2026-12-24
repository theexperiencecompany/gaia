import { Box, Button, IntegrationIcon } from "@card-kit";
import { useIntegrationLookup, useOpenPath } from "@card-kit/app";
import { PuzzleIcon } from "@icons";
import type { ConnectOptionsData } from "../api/generated";

interface ConnectOptionsCardProps {
  connect_options: ConnectOptionsData;
}

/**
 * The seeded Getting-started thread's connect row: plain buttons under the
 * routines bubble, no card chrome. Same tab, because a button inside the app
 * navigates; the integrations page opens the connect flow on arrival when the
 * path carries `?connect=<id>`.
 */
export function ConnectOptionsCard({
  connect_options,
}: Readonly<ConnectOptionsCardProps>) {
  const openPath = useOpenPath();
  const { getIntegrationIconUrl } = useIntegrationLookup();
  if (!connect_options?.options?.length) return null;

  return (
    <Box className="flex flex-wrap gap-2">
      {connect_options.options.map((option) => (
        <Button
          key={option.href}
          size="sm"
          variant="default-soft"
          onPress={() => openPath(option.href)}
        >
          {option.integration_id ? (
            <IntegrationIcon
              integrationId={option.integration_id}
              iconUrl={getIntegrationIconUrl(option.integration_id)}
              size={16}
            />
          ) : (
            <PuzzleIcon className="size-4 shrink-0" />
          )}
          {option.label}
        </Button>
      ))}
    </Box>
  );
}
