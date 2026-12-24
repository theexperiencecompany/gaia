import {
  Accordion,
  accordionVariants,
  Box,
  Chip,
  Hint,
  Press,
  ScrollShadow,
  Text,
  toneVariants,
} from "@card-kit";
import { useIntegrationPages, useIntegrations } from "@card-kit/app";
import { ArrowRight02Icon, ConnectIcon, InformationCircleIcon } from "@icons";
import { type ReactNode, useState } from "react";
import type { SuggestedIntegrationCard } from "../api/generated";
import { CollapsibleList } from "./CollapsibleList";
import { IntegrationRow, SuggestedIntegrationRow } from "./IntegrationListRows";
import { surfaceVariants } from "./surface";

const accordionStyles = accordionVariants({ density: "compact" });

type ListSectionId = "connected" | "suggested" | "available";

const byName = (a: { name: string }, b: { name: string }) =>
  a.name.localeCompare(b.name);

interface ListSectionProps {
  id: ListSectionId;
  title: string;
  count: number;
  tooltip: string;
  children: ReactNode;
}

/** One collapsible group of the list: its title, item count and what the group holds. */
function ListSection({
  id,
  title,
  count,
  tooltip,
  children,
}: Readonly<ListSectionProps>) {
  return (
    <Accordion.Item id={id}>
      <Accordion.Heading>
        <Accordion.Trigger
          className={`cursor-pointer text-xs font-semibold ${toneVariants({ tone: "muted" })} ${accordionStyles.trigger()}`}
        >
          <Box className="flex items-center gap-2">
            <Text>{title}</Text>
            <Chip
              size="sm"
              variant="soft"
              className={toneVariants({
                tone: "muted",
                className:
                  "text-xs aspect-square flex items-center justify-center",
              })}
            >
              {count}
            </Chip>
            <Hint text={tooltip} className="ml-auto">
              <InformationCircleIcon
                width={18}
                height={18}
                className="text-ink-faint"
              />
            </Hint>
          </Box>
          <Accordion.Indicator className={accordionStyles.indicator()} />
        </Accordion.Trigger>
      </Accordion.Heading>
      <Accordion.Panel>
        <Box className="pb-4">{children}</Box>
      </Accordion.Panel>
    </Accordion.Item>
  );
}

/** Expanded sections: each opens once, the first render it has items (data can land after mount); the user's toggles stand after that. */
function useAutoExpandedSections(populated: readonly ListSectionId[]) {
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(new Set());
  const [autoOpened, setAutoOpened] = useState<ReadonlySet<ListSectionId>>(
    new Set(),
  );
  const newlyPopulated = populated.filter((key) => !autoOpened.has(key));
  if (newlyPopulated.length > 0) {
    setAutoOpened(new Set([...autoOpened, ...newlyPopulated]));
    setExpandedKeys(new Set([...expandedKeys, ...newlyPopulated]));
  }
  return { expandedKeys, setExpandedKeys };
}

interface IntegrationListCardProps {
  suggestedIntegrations?: SuggestedIntegrationCard[];
}

export function IntegrationListCard({
  suggestedIntegrations = [],
}: Readonly<IntegrationListCardProps>) {
  const { integrations, connectIntegration } = useIntegrations();
  const { openMarketplace } = useIntegrationPages();
  // A failed connect has already told the user why.
  const connect = (id: string) =>
    void connectIntegration(id).catch(() => undefined);

  const connected = integrations
    .filter((i) => i.status === "connected")
    .sort(byName);
  const notConnected = integrations
    .filter((i) => i.status !== "connected")
    .sort(byName);

  const populated: ListSectionId[] = [];
  if (connected.length > 0) populated.push("connected");
  if (suggestedIntegrations.length > 0) populated.push("suggested");
  if (notConnected.length > 0) populated.push("available");
  const { expandedKeys, setExpandedKeys } = useAutoExpandedSections(populated);

  return (
    <CollapsibleList
      icon={<ConnectIcon size={20} />}
      count={integrations.length}
      label="Integration"
      isCollapsible={true}
    >
      <Box
        className={surfaceVariants({
          className: "w-full max-w-2xl text-ink-strong",
        })}
      >
        <Accordion
          allowsMultipleExpanded
          expandedKeys={expandedKeys}
          onExpandedChange={(keys) =>
            setExpandedKeys(new Set([...keys].map(String)))
          }
        >
          {connected.length > 0 && (
            <ListSection
              id="connected"
              title="Connected"
              count={connected.length}
              tooltip="Your active integrations"
            >
              <ScrollShadow className="max-h-37.5">
                {connected.map((integration) => (
                  <IntegrationRow
                    key={integration.id}
                    integration={integration}
                    onConnect={connect}
                  />
                ))}
              </ScrollShadow>
            </ListSection>
          )}
          {suggestedIntegrations.length > 0 && (
            <ListSection
              id="suggested"
              title="Discover More"
              count={suggestedIntegrations.length}
              tooltip="Public integrations from the community marketplace"
            >
              <ScrollShadow className="max-h-37.5 divide-y divide-line-strong">
                {suggestedIntegrations.map((suggestion) => (
                  <SuggestedIntegrationRow
                    key={suggestion.id}
                    suggestion={suggestion}
                  />
                ))}
              </ScrollShadow>
              <Box className="mt-3 flex justify-center">
                <Press
                  className={toneVariants({
                    tone: "accent",
                    className:
                      "flex items-center gap-1 text-xs hover:underline",
                  })}
                  onPress={() => openMarketplace()}
                >
                  <Text>Go to Marketplace</Text>
                  <ArrowRight02Icon width={16} height={16} />
                </Press>
              </Box>
            </ListSection>
          )}
          {notConnected.length > 0 && (
            <ListSection
              id="available"
              title="Available"
              count={notConnected.length}
              tooltip="Integrations provided natively by GAIA"
            >
              <ScrollShadow className="max-h-50">
                {notConnected.map((integration) => (
                  <IntegrationRow
                    key={integration.id}
                    integration={integration}
                    onConnect={connect}
                  />
                ))}
              </ScrollShadow>
            </ListSection>
          )}
        </Accordion>
      </Box>
    </CollapsibleList>
  );
}
