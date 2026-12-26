import {
  ALL_CATEGORIES,
  getCategoryLabel,
  useIntegrationCatalog,
} from "@gaia/shared/integrations";
import { integrationConnectionState } from "@gaia/shared/utils";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { useState } from "react";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { GlobalIcon } from "@/components/icons";
import { CategoryPicker } from "@/features/integrations/components/CategoryPicker";
import { IntegrationRow } from "@/features/integrations/components/IntegrationRow";
import { IntegrationSheet } from "@/features/integrations/components/IntegrationSheet";
import { useConnectApp } from "@/features/integrations/hooks/useConnectApp";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { integrationSections } from "@/features/integrations/integration-sections";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { NOTES, nothingCalled } from "@/features/mascot/notes/notes";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { useSessionStore } from "@/lib/session";
import { SearchField } from "@/ui/SearchField";

function Integrations({ userId }: { userId: string }) {
  const { integrations, isPending, isError, error, refetch } =
    useIntegrations();
  const connectApp = useConnectApp();
  // The address says which one is open, so a link and a tap open it the same way.
  const { id: openId } = useLocalSearchParams<{ id?: string }>();
  const router = useRouter();
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState(ALL_CATEGORIES);
  const catalog = useIntegrationCatalog({
    integrations,
    isPending,
    userId,
    searchQuery: search,
    selectedCategory: category,
  });
  const isSearching = search.trim() !== "";
  const showAll = () => setCategory(ALL_CATEGORIES);

  if (isPending) return <SettingsSkeleton rows={8} />;
  // Offline, the list this phone already has still shows.
  if (isError && integrations.length === 0)
    return <SettingsError error={error} onRetry={() => void refetch()} />;

  const sections = integrationSections(catalog, isSearching);
  const hasRows = sections.some((section) => section.integrations.length > 0);
  const hasNoneConnected = integrations.every(
    ({ status }) => integrationConnectionState(status) === "disconnected",
  );
  const canOfferGmail = integrations.some(
    ({ id, available }) => id === "gmail" && available,
  );

  return (
    <>
      {hasNoneConnected &&
      canOfferGmail &&
      !isSearching &&
      catalog.isAllCategories ? (
        <GaiaNote
          testID="integrations-none"
          {...NOTES.noApps}
          action={{
            label: "Connect Gmail",
            onPress: () => void connectApp({ id: "gmail" }),
          }}
        />
      ) : null}
      <SearchField
        testID="integrations-search"
        label="Search integrations"
        value={search}
        onChange={setSearch}
      />
      <CategoryPicker
        categories={[ALL_CATEGORIES, ...catalog.availableCategories].map(
          (key) => ({ key, label: getCategoryLabel(key) }),
        )}
        selected={category}
        onSelect={setCategory}
      />
      {isSearching ? null : (
        <SettingsGroup>
          <SettingsRow
            testID="open-community"
            label="Community integrations"
            detail="Made and shared by other people"
            icon={<GlobalIcon size={24} className="text-accent" />}
            pushes
            onPress={() => router.push("/integrations/community")}
          />
        </SettingsGroup>
      )}
      {hasRows ? (
        sections.map((section) => (
          <View key={section.id} testID={`section-${section.id}`}>
            {section.title ? (
              <View accessible accessibilityRole="header" className="px-4 pb-2">
                <Text className="text-sm font-medium text-ink-muted">
                  {section.title}
                </Text>
              </View>
            ) : null}
            <SettingsGroup>
              {section.integrations.map((integration) => (
                <IntegrationRow
                  key={integration.id}
                  integration={integration}
                  onOpen={(id) => router.setParams({ id })}
                />
              ))}
            </SettingsGroup>
          </View>
        ))
      ) : (
        <GaiaNote
          testID="integrations-nothing-found"
          {...nothingCalled(
            isSearching ? search : getCategoryLabel(category),
            isSearching
              ? "Someone in the community may have made it."
              : "Try another category.",
          )}
          action={
            isSearching
              ? {
                  label: "Search the community",
                  onPress: () =>
                    router.push({
                      pathname: "/integrations/community",
                      params: { search: search.trim() },
                    }),
                }
              : { label: "Show all integrations", onPress: showAll }
          }
        />
      )}
      <IntegrationSheet
        integration={integrations.find(
          ({ id }) => id.toLowerCase() === openId?.toLowerCase(),
        )}
        isOpen={!!openId}
        onClose={() => router.setParams({ id: undefined })}
      />
    </>
  );
}

/** The apps GAIA works in: what is connected, and everything else that can be. */
export default function IntegrationsRoute() {
  const user = useSessionStore(({ session }) => session?.user);
  if (!user) return <Redirect href="/login" />;
  if (user.eraseAfter) return <Redirect href="/" />;
  return (
    <SettingsScreen title="Integrations">
      <Integrations key={user.id} userId={user.id} />
    </SettingsScreen>
  );
}
