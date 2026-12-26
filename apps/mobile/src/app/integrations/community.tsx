import type { CommunityIntegrationItem } from "@gaia/shared/api/generated";
import {
  ALL_CATEGORIES,
  INTEGRATION_CATEGORIES,
} from "@gaia/shared/integrations";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { CategoryPicker } from "@/features/integrations/components/CategoryPicker";
import { CommunitySheet } from "@/features/integrations/components/CommunitySheet";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useCommunity } from "@/features/integrations/hooks/useCommunity";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { isAdded } from "@/features/integrations/integration-state";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { nothingCalled } from "@/features/mascot/notes/notes";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { useSessionStore } from "@/lib/session";
import { SearchField } from "@/ui/SearchField";

interface CommunityRowProps {
  integration: CommunityIntegrationItem;
  isInUse: boolean;
  onOpen: () => void;
}

function CommunityRow({ integration, isInUse, onOpen }: CommunityRowProps) {
  const { integrationId, name, iconUrl, creator } = integration;
  return (
    <SettingsRow
      testID={`community-${integrationId}`}
      label={name}
      detail={creator?.name ? `By ${creator.name}` : undefined}
      icon={
        <View className="size-8 items-center justify-center">
          <IntegrationIcon
            integrationId={integrationId}
            iconUrl={iconUrl}
            size={28}
          />
        </View>
      }
      trailing={
        isInUse ? <Text className="text-sm text-ink-muted">Added</Text> : null
      }
      pushes
      onPress={onOpen}
    />
  );
}

function Community() {
  // The address says which one is open, and what was searched for before coming here.
  const { slug, search: asked } = useLocalSearchParams<{
    slug?: string;
    search?: string;
  }>();
  const router = useRouter();
  const { integrations: mine } = useIntegrations();
  const [search, setSearch] = useState(asked ?? "");
  const [category, setCategory] = useState(ALL_CATEGORIES);
  const list = useCommunity(search, category);

  const results = () => {
    if (list.isPending) return <SettingsSkeleton rows={8} />;
    if (list.isError && list.integrations.length === 0)
      return (
        <SettingsError error={list.error} onRetry={() => void list.refetch()} />
      );
    if (list.integrations.length === 0)
      return (
        <GaiaNote
          testID="community-nothing-found"
          {...(search.trim()
            ? nothingCalled(search, "Try other words.")
            : {
                activity: { state: "nothing" },
                title: "Nothing here yet",
                line: "Try another category.",
              })}
          action={{
            label: "Show everything",
            onPress: () => {
              setSearch("");
              setCategory(ALL_CATEGORIES);
            },
          }}
        />
      );
    return (
      <>
        <SettingsGroup>
          {list.integrations.map((integration) => (
            <CommunityRow
              key={integration.integrationId}
              integration={integration}
              isInUse={isAdded(mine, integration.integrationId)}
              onOpen={() => router.setParams({ slug: integration.slug })}
            />
          ))}
        </SettingsGroup>
        {list.isFetchNextPageError ? (
          <Text className="text-center text-sm text-danger">
            Couldn't load more. Try again.
          </Text>
        ) : null}
        {list.hasNextPage ? (
          <Button
            variant="secondary"
            isPending={list.isFetchingNextPage}
            onPress={() => void list.fetchNextPage()}
          >
            <Text>Show more</Text>
          </Button>
        ) : null}
      </>
    );
  };

  return (
    <>
      <SearchField
        testID="community-search"
        label="Search the community"
        value={search}
        onChange={setSearch}
      />
      <CategoryPicker
        categories={INTEGRATION_CATEGORIES}
        selected={category}
        onSelect={setCategory}
      />
      {results()}
      <CommunitySheet
        slug={slug}
        onClose={() => router.setParams({ slug: undefined })}
      />
    </>
  );
}

/** Integrations other people made, to add to your own. */
export default function CommunityRoute() {
  const user = useSessionStore(({ session }) => session?.user);
  if (!user) return <Redirect href="/login" />;
  if (user.eraseAfter) return <Redirect href="/" />;
  return (
    <SettingsScreen title="Community">
      <Community key={user.id} />
    </SettingsScreen>
  );
}
