import { Tabs } from "@heroui/react";
import type { ConnectorCardInfo } from "@shared/api/generated";
import { useState } from "react";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { CliLoginFlow } from "@/features/integrations/components/CliLoginFlow";
import { ConnectorKeyForm } from "@/features/integrations/components/ConnectorKeyForm";
import { ConnectorKeyInfo } from "@/features/integrations/components/ConnectorKeyInfo";
import type {
  ConnectMethod,
  KeyCredentials,
} from "@/features/integrations/types";
import { methodTabLabel } from "@/features/integrations/utils/connectMethods";

const methodTabs = tabsVariants({
  variant: "solid",
  size: "sm",
  panel: "flush",
});

interface ConnectorConnectProps {
  integrationId: string;
  integrationName: string;
  /** The ways to connect, best first, as the server lists them. */
  methods: ConnectMethod[];
  /** Set for a connector: the hosts its credential can reach. Null for an MCP server. */
  connector: ConnectorCardInfo | null;
  /** sm is the chat card's compact layout; md is the modal's. */
  size: "sm" | "md";
  /** The key button's label at rest ("Connect", "Reconnect"). */
  submitLabel: string;
  /** A key connect in flight, and the server's refusal of the last one. */
  isPending: boolean;
  error: string | null;
  /** That refusal was the service rejecting the key, not GAIA failing to check it. */
  isRefused: boolean;
  onSubmitKey: (credentials: KeyCredentials) => void;
  onSignedIn: (accountLabel: string) => void;
  autoFocus?: boolean;
}

/**
 * Connecting one integration, the same in the chat card and the key modal: a chooser
 * when the connector offers more than one way in (best first), then that way's
 * fields or CLI sign-in, then where the credential goes.
 */
export function ConnectorConnect({
  integrationId,
  integrationName,
  methods,
  connector,
  size,
  submitLabel,
  isPending,
  error,
  isRefused,
  onSubmitKey,
  onSignedIn,
  autoFocus,
}: ConnectorConnectProps) {
  const [selectedKind, setSelectedKind] = useState<
    ConnectMethod["kind"] | undefined
  >(undefined);
  const [entered, setEntered] = useState<Record<string, string>>({});
  const selected =
    methods.find((method) => method.kind === selectedKind) ?? methods[0];
  if (!selected) {
    throw new Error(`${integrationName} offers no way to connect`);
  }

  const renderMethod = (method: ConnectMethod) =>
    method.kind === "key" ? (
      <ConnectorKeyForm
        fields={method.fields}
        submitLabel={isPending && connector ? "Verifying…" : submitLabel}
        isPending={isPending}
        error={error}
        isRefused={isRefused}
        onSubmit={(values) => onSubmitKey({ connector_fields: values })}
        onValuesChange={setEntered}
        size={size}
        autoFocus={autoFocus}
      />
    ) : (
      <CliLoginFlow
        integrationId={integrationId}
        integrationName={integrationName}
        onSignedIn={onSignedIn}
      />
    );

  return (
    <div className="flex w-full flex-col gap-2.5">
      {methods.length > 1 ? (
        <Tabs
          className={methodTabs.base({ class: "flex flex-col gap-2.5" })}
          selectedKey={selected.kind}
          onSelectionChange={(key) =>
            setSelectedKind(methods.find((method) => method.kind === key)?.kind)
          }
          aria-label={`How to connect ${integrationName}`}
        >
          <Tabs.ListContainer>
            <Tabs.List className={methodTabs.tabList()}>
              {methods.map((method) => (
                <Tabs.Tab
                  key={method.kind}
                  id={method.kind}
                  className={methodTabs.tab()}
                >
                  {methodTabLabel(method)}
                  <Tabs.Indicator className={methodTabs.tabIndicator()} />
                </Tabs.Tab>
              ))}
            </Tabs.List>
          </Tabs.ListContainer>
          <Tabs.Panel id={selected.kind} className={methodTabs.tabPanel()}>
            {renderMethod(selected)}
          </Tabs.Panel>
        </Tabs>
      ) : (
        renderMethod(selected)
      )}
      {connector && (
        <ConnectorKeyInfo
          connector={connector}
          keyMethod={selected.kind === "key" ? selected : null}
          entered={entered}
        />
      )}
    </div>
  );
}
