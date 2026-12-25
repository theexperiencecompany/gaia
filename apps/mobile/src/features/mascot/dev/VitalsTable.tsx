import { Text, View } from "react-native";
import { fonts, themedStyles } from "@/ui/theme";
import type { Reading } from "./useMeasurement";
import type { Vitals } from "./useVitals";

const COLUMNS = ["screen fps", "longest ms", "JS fps", "MB"] as const;

const numbersOf = (vitals: Vitals) => [
  vitals.screenFps,
  vitals.longestMs,
  vitals.jsFps,
  vitals.memoryMb,
];

/** The numbers right now, then a line for each scene measured. */
export function VitalsTable({
  vitals,
  readings,
}: {
  vitals: Vitals;
  readings: readonly Reading[];
}) {
  const styles = useStyles();
  const lines = [{ name: "Now", ...vitals }, ...readings];
  return (
    <View style={styles.table} testID="mascot-vitals">
      <View style={styles.line}>
        <Text style={styles.name}> </Text>
        {COLUMNS.map((column) => (
          <Text key={column} style={styles.heading}>
            {column}
          </Text>
        ))}
      </View>
      {lines.map((line) => (
        <View key={line.name} style={styles.line}>
          <Text style={styles.name}>{line.name}</Text>
          {numbersOf(line).map((number, column) => (
            <Text key={COLUMNS[column]} style={styles.number}>
              {number}
            </Text>
          ))}
        </View>
      ))}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  table: { paddingHorizontal: 16, gap: 4 },
  line: { flexDirection: "row" },
  name: {
    flex: 1.6,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
  heading: {
    flex: 1,
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 11,
    textAlign: "right",
  },
  number: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.mono,
    fontSize: 14,
    textAlign: "right",
  },
}));
