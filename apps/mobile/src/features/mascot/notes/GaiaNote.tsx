import type { MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import { Text, View } from "react-native";
import { MainButton } from "@/ui/MainButton";
import { fonts, themedStyles } from "@/ui/theme";
import { Mascot } from "../components/Mascot";
import { useMyMascot } from "../hooks/useMyMascot";

const BALL_PT = 104;

/** What a screen with nothing on it says. */
export interface NoteWords {
  activity: MascotActivity;
  title: string;
  line: string;
}

interface GaiaNoteProps extends NoteWords {
  /** The way out. */
  action?: { label: string; onPress: () => void };
  /** Not while the screen it is on is out of sight. */
  isAlive?: boolean;
  testID?: string;
}

/** Where there is nothing to show: GAIA, what happened in one line, and the way out. */
export const GaiaNote = (note: GaiaNoteProps) => (
  <Note {...note} look={useMyMascot()} />
);

/** The same for a GAIA given to it: it needs nothing of the app around it, so it also stands when that broke. */
export function Note({
  look,
  activity,
  title,
  line,
  action,
  isAlive = true,
  testID,
}: GaiaNoteProps & { look: MascotLook }) {
  const styles = useStyles();
  return (
    <View testID={testID} style={styles.note}>
      <Mascot
        label="GAIA"
        look={look}
        size={BALL_PT}
        isAlive={isAlive}
        isTouchable
        activity={activity}
      />
      <View style={styles.words}>
        <Text accessibilityRole="header" style={styles.title}>
          {title}
        </Text>
        <Text style={styles.line}>{line}</Text>
      </View>
      {action ? (
        <MainButton
          testID="note-action"
          label={action.label}
          tone="quiet"
          isCompact
          onPress={action.onPress}
        />
      ) : null}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  // Hats and props reach past the ball, and need their room above it.
  note: {
    alignItems: "center",
    gap: 18,
    paddingTop: 48,
    paddingBottom: 24,
    paddingHorizontal: 28,
  },
  words: { gap: 5, maxWidth: 300 },
  title: {
    color: colors.text,
    fontFamily: fonts.title,
    fontSize: 20,
    lineHeight: 26,
    letterSpacing: -0.3,
    textAlign: "center",
  },
  line: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 15,
    lineHeight: 21,
    textAlign: "center",
  },
}));
