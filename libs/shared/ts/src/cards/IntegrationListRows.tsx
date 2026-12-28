import {
  Box,
  Button,
  Chip,
  chipVariants,
  IntegrationIcon,
  Paragraph,
  Press,
  Text,
  TruncatedText,
} from "@card-kit";
import {
  InstanceSetupNotice,
  useAddCommunityIntegration,
  useIntegrationPages,
} from "@card-kit/app";
import type {
  MyIntegrationItem,
  SuggestedIntegrationCard,
} from "../api/generated";

interface IntegrationRowProps {
  integration: MyIntegrationItem;
  onConnect: (integrationId: string) => void;
}

/** One of the user's integrations: opens its settings, with Connect while it is not connected. */
export function IntegrationRow({
  integration,
  onConnect,
}: Readonly<IntegrationRowProps>) {
  const { openIntegration } = useIntegrationPages();
  const isConnected = integration.status === "connected";
  // Use backend's 'available' field for platform integrations
  const isAvailable = integration.source === "custom" || integration.available;

  return (
    <Box className="group flex items-start gap-3 p-3 transition-colors hover:bg-tint">
      <Press
        className="flex min-w-0 flex-1 cursor-pointer items-start gap-3 text-left"
        onPress={() => openIntegration(integration.id)}
      >
        <Box className="shrink-0 pt-0.5">
          <IntegrationIcon
            integrationId={integration.id}
            iconUrl={integration.iconUrl}
            category={integration.category}
            size={20}
          />
        </Box>

        <Box className="min-w-0 flex-1">
          <Box className="flex items-center gap-2">
            <Text className="text-sm font-medium text-ink-strong">
              {integration.name}
            </Text>
            {isConnected && (
              <Chip size="sm" variant="soft" color="success">
                Connected
              </Chip>
            )}
          </Box>
          <Paragraph className="mt-1 text-xs text-ink-muted">
            {integration.description}
          </Paragraph>
        </Box>
      </Press>

      {!isConnected && integration.instanceSetupRequired && (
        <InstanceSetupNotice />
      )}

      {!isConnected && isAvailable && !integration.instanceSetupRequired && (
        <Button
          variant="default-soft"
          size="sm"
          className="shrink-0 text-xs"
          onPress={() => onConnect(integration.id)}
        >
          Connect
        </Button>
      )}
    </Box>
  );
}

interface SuggestedIntegrationRowProps {
  suggestion: SuggestedIntegrationCard;
}

/** A community integration the user can add: opens its marketplace page, with Add. */
export function SuggestedIntegrationRow({
  suggestion,
}: Readonly<SuggestedIntegrationRowProps>) {
  const { openMarketplace } = useIntegrationPages();
  const { isAdding, add } = useAddCommunityIntegration(suggestion);

  return (
    <Box className="group flex items-start gap-3 p-3 transition-colors hover:bg-tint">
      <Press
        className="flex min-w-0 flex-1 cursor-pointer items-start gap-3 text-left"
        onPress={() => openMarketplace(suggestion.slug)}
      >
        <Box className="shrink-0 pt-0.5">
          <IntegrationIcon
            integrationId={suggestion.id}
            iconUrl={suggestion.iconUrl}
            size={20}
          />
        </Box>

        <Box className="min-w-0 flex-1">
          <Box className="flex items-center gap-2">
            <Text className="text-sm font-medium text-ink-strong">
              {suggestion.name}
            </Text>
            <Chip
              size="sm"
              variant="soft"
              color="accent"
              className={chipVariants({ hue: "secondary" })}
            >
              Community
            </Chip>
          </Box>
          <TruncatedText lines={2} className="mt-1 text-xs text-ink-muted">
            {suggestion.description}
          </TruncatedText>
        </Box>
      </Press>

      <Button
        variant="default-soft"
        size="sm"
        className="shrink-0 text-xs"
        isPending={isAdding}
        onPress={add}
      >
        {isAdding ? "Adding..." : "Add"}
      </Button>
    </Box>
  );
}
