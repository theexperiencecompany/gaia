import { useQuery } from "@tanstack/react-query";
import { Platform, Share, View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { Share08Icon } from "@/components/icons";
import { ProfileCard } from "@/features/settings/components/ProfileCard";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { SettingsError } from "@/features/settings/components/SettingsStates";
import { profileCardQuery } from "@/features/settings/settings-api";
import { webUrl } from "@/lib/constants";

function shareCard(cardId: string) {
  const link = webUrl(`/profile/${cardId}`);
  // Android shares text only; on iPhone a link gets its own preview.
  void Share.share(Platform.OS === "ios" ? { url: link } : { message: link });
}

export default function ProfileCardRoute() {
  const { data, isError, refetch } = useQuery(profileCardQuery);
  const renderCard = () => {
    if (!data)
      return isError ? (
        <SettingsError onRetry={() => void refetch()} />
      ) : (
        <Skeleton className="h-[440px] w-[310px] self-center rounded-2xl" />
      );
    return (
      <View className="items-center gap-6 pt-2">
        <ProfileCard card={data} />
        <Text className="text-sm text-ink-muted">
          Tap the card to turn it over
        </Text>
        <Button
          variant="default-soft"
          onPress={() => shareCard(data.holo_card_id)}
        >
          <Share08Icon className="size-4" />
          <Text>Share your card</Text>
        </Button>
      </View>
    );
  };
  return <SettingsScreen title="Profile card">{renderCard()}</SettingsScreen>;
}
