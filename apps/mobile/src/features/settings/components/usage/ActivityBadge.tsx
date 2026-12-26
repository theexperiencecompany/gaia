import { ACTIVITY_TIER_LABELS } from "@gaia/shared/settings";
import type { UsageActivity } from "@gaia/shared/types";
import { Image } from "expo-image";
import type { ImageRequireSource } from "react-native";
import { View } from "react-native";
import { Text } from "@/components/card-kit/elements";
import { SettingsGroup } from "../SettingsGroup";

type Tier = NonNullable<UsageActivity["tier"]>;

/** Web's badge art; web tints the gold one as it draws, which a phone cannot, so these are tinted already. */
const MEDALS: Record<Tier | "locked", ImageRequireSource> = {
  diamond: require("../../../../../assets/badges/diamond.webp"),
  gold: require("../../../../../assets/badges/gold.webp"),
  silver: require("../../../../../assets/badges/silver.webp"),
  bronze: require("../../../../../assets/badges/bronze.webp"),
  locked: require("../../../../../assets/badges/locked.webp"),
};

/** Where someone stands among everyone who uses GAIA, or the first badge to earn. */
export function ActivityBadge({ tier }: Pick<UsageActivity, "tier">) {
  return (
    <SettingsGroup>
      <View accessible className="flex-row items-center gap-4 px-4 py-2">
        <Image
          source={MEDALS[tier ?? "locked"]}
          style={{ width: 84, height: 84 }}
        />
        <View className="flex-1 gap-0.5">
          <Text className="text-lg font-semibold text-ink-strong">
            {ACTIVITY_TIER_LABELS[tier ?? "bronze"]}
          </Text>
          <Text className="text-sm text-ink-muted">
            {tier
              ? "of GAIA users by activity"
              : "Keep using GAIA to earn your first badge"}
          </Text>
        </View>
      </View>
    </SettingsGroup>
  );
}
