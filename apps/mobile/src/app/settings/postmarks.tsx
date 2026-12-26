import type { Postmark } from "@gaia/shared/api/generated";
import {
  STAMP_HEIGHT,
  STAMP_OUTLINE,
  STAMP_WIDTH,
  stampSheet,
} from "@gaia/shared/settings";
import { formatDate } from "@gaia/shared/utils";
import { useQuery } from "@tanstack/react-query";
import { Image } from "expo-image";
import { StyleSheet, Text, View } from "react-native";
import Svg, { Path } from "react-native-svg";
import { Text as BodyText } from "@/components/card-kit/elements";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { postmarksQuery } from "@/features/settings/settings-api";
import { fileSource } from "@/lib/api";
import { fonts, themedStyles, useColors } from "@/ui/theme";

const COLUMNS = 3;

/** A brief's own day: read as a bare date it is midnight in London, the day before in America. */
const localDay = (date: string) => new Date(`${date}T00:00:00`);

function Stamp({ postmark }: { postmark: Postmark }) {
  const styles = useStyles();
  const { city, country, stamp_url, card } = postmark;
  return (
    <View
      style={styles.cell}
      accessible
      accessibilityLabel={`${city}, ${country}`}
    >
      <Image
        source={fileSource(stamp_url)}
        style={styles.stamp}
        contentFit="contain"
      />
      <Text style={styles.city} numberOfLines={1}>
        {city}
      </Text>
      <Text style={styles.date}>
        {formatDate(localDay(card.date), "short")}
      </Text>
    </View>
  );
}

/** A city still to collect; the last one counts every city the sheet leaves out. */
function BlankStamp({ counts }: { counts: number | null }) {
  const colors = useColors();
  const styles = useStyles();
  return (
    <View style={styles.cell}>
      <View style={styles.stamp}>
        <Svg viewBox={`0 0 ${STAMP_WIDTH} ${STAMP_HEIGHT}`} style={styles.fill}>
          <Path d={STAMP_OUTLINE} fill={colors.surfaceStrong} />
        </Svg>
        {counts !== null && <Text style={styles.count}>+{counts}</Text>}
      </View>
    </View>
  );
}

export default function PostmarksRoute() {
  const styles = useStyles();
  const { data, isError, refetch } = useQuery(postmarksQuery);
  const renderStamps = () => {
    if (!data)
      return isError ? (
        <SettingsError onRetry={() => void refetch()} />
      ) : (
        <SettingsSkeleton rows={4} />
      );
    const { postmarks, total } = data;
    const { blanks, lastCounts } = stampSheet(postmarks.length, total, COLUMNS);
    return (
      <>
        <BodyText className="px-1 text-sm text-ink-muted">
          {postmarks.length === 0
            ? "When a brief arrives as Air Mail, it carries the stamp of the city it was posted from. Your first one lands here."
            : `${postmarks.length} of ${total} cities. Every Air Mail brief carries the stamp of the city it was posted from.`}
        </BodyText>
        <View style={styles.sheet}>
          {postmarks.map((postmark) => (
            <Stamp key={postmark.city_slug} postmark={postmark} />
          ))}
          {Array.from({ length: blanks }, (_, place) => `blank-${place}`).map(
            (key, place) => (
              <BlankStamp
                key={key}
                counts={place === blanks - 1 ? lastCounts : null}
              />
            ),
          )}
        </View>
      </>
    );
  };
  return <SettingsScreen title="Postmarks">{renderStamps()}</SettingsScreen>;
}

const useStyles = themedStyles((colors) => ({
  sheet: { flexDirection: "row", flexWrap: "wrap", rowGap: 20 },
  cell: { width: `${100 / COLUMNS}%`, alignItems: "center", gap: 2 },
  stamp: {
    width: "86%",
    aspectRatio: STAMP_WIDTH / STAMP_HEIGHT,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 4,
  },
  fill: { ...StyleSheet.absoluteFill },
  city: { color: colors.text, fontFamily: fonts.medium, fontSize: 13 },
  date: { color: colors.textMuted, fontFamily: fonts.regular, fontSize: 12 },
  count: {
    color: colors.textSecondary,
    fontFamily: fonts.semibold,
    fontSize: 16,
  },
}));
