import { SymbolView } from "expo-symbols";
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { LandingBackground } from "@/ui/background";
import { GlassSurface } from "@/ui/glass";
import { colors, fonts, radii } from "@/ui/theme";

interface AuthStatusScreenProps {
  testID: string;
  phase: "working" | "error";
  title: string;
  message: string;
  onBack: () => void;
}

/** Shared card for the QR / OAuth deep-link landing routes while they sign in. */
export function AuthStatusScreen({
  testID,
  phase,
  title,
  message,
  onBack,
}: AuthStatusScreenProps) {
  return (
    <View style={styles.root} testID={testID}>
      <LandingBackground />
      <GlassSurface glassStyle="regular" style={styles.card}>
        <View style={styles.iconWrap}>
          {phase === "working" ? (
            <ActivityIndicator size="small" color={colors.accent} />
          ) : (
            <SymbolView
              name="exclamationmark.triangle.fill"
              size={24}
              tintColor={colors.danger}
            />
          )}
        </View>
        <Text style={styles.title}>{title}</Text>
        <Text style={styles.message} testID={`${testID}-message`}>
          {message}
        </Text>
        {phase === "error" ? (
          <Pressable
            testID={`${testID}-back`}
            accessibilityRole="button"
            onPress={onBack}
            style={({ pressed }) => [
              styles.button,
              pressed && { opacity: 0.8 },
            ]}
          >
            <Text style={styles.buttonLabel}>Back to sign in</Text>
          </Pressable>
        ) : null}
      </GlassSurface>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: colors.bg,
    alignItems: "center",
    justifyContent: "center",
    padding: 24,
  },
  card: {
    width: "100%",
    maxWidth: 360,
    borderRadius: radii.xl,
    padding: 24,
    alignItems: "center",
    gap: 10,
    overflow: "hidden",
  },
  iconWrap: {
    width: 48,
    height: 48,
    borderRadius: 24,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "rgba(255,255,255,0.06)",
    marginBottom: 4,
  },
  title: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 19,
    textAlign: "center",
  },
  message: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
    lineHeight: 20,
    textAlign: "center",
  },
  button: {
    marginTop: 8,
    paddingHorizontal: 18,
    paddingVertical: 11,
    borderRadius: radii.pill,
    backgroundColor: "rgba(255,255,255,0.10)",
  },
  buttonLabel: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 14,
  },
});
