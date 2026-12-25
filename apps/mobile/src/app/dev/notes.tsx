import { ApiError } from "@gaia/shared/api/apiError";
import { Redirect, useLocalSearchParams, useRouter } from "expo-router";
import { FlatList, Pressable, Text, View } from "react-native";
import { BootScreen } from "@/components/BootScreen";
import { SafeAreaView } from "@/components/safe-area-view";
import { GaiaNote, type NoteWords } from "@/features/mascot/notes/GaiaNote";
import {
  failureNote,
  NOTES,
  nothingCalled,
} from "@/features/mascot/notes/notes";
import { DEV_SCREENS } from "@/lib/constants";
import { fonts, themedStyles } from "@/ui/theme";

/** Every screen with nothing on it, by the name that opens it: `?state=` */
const STATES: Record<string, { words: NoteWords; way: string }> = {
  "no-results": {
    words: nothingCalled(
      "invoice",
      "Try fewer words, or ask me to look for it.",
    ),
    way: "Ask GAIA",
  },
  "no-chats": { words: NOTES.noChats, way: "New chat" },
  "no-apps": { words: NOTES.noApps, way: "Connect Gmail" },
  "no-connected-apps": { words: NOTES.noConnectedApps, way: "Back" },
  "no-memories": { words: NOTES.noMemories, way: "Add a memory" },
  offline: { words: failureNote(new ApiError("", 0)), way: "Try again" },
  failed: { words: failureNote(new ApiError("", 500)), way: "Try again" },
  "not-loaded": { words: NOTES.failed, way: "Try again" },
};
const BOOT = "opening";

export default function NotesPreview() {
  const styles = useStyles();
  const router = useRouter();
  const { state } = useLocalSearchParams<{ state?: string }>();
  if (!DEV_SCREENS) return <Redirect href="/" />;
  if (state === BOOT) return <BootScreen />;
  const shown = state ? STATES[state] : undefined;
  if (shown)
    return (
      <View style={styles.middle}>
        <GaiaNote
          {...shown.words}
          action={{
            label: shown.way,
            onPress: () => router.replace("/dev/notes"),
          }}
        />
      </View>
    );
  return (
    <SafeAreaView style={styles.page}>
      <FlatList
        contentContainerStyle={styles.list}
        data={[BOOT, ...Object.keys(STATES)]}
        keyExtractor={(name) => name}
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="link"
            onPress={() => router.replace(`/dev/notes?state=${item}`)}
            style={styles.row}
          >
            <Text style={styles.name}>{item}</Text>
          </Pressable>
        )}
      />
    </SafeAreaView>
  );
}

const useStyles = themedStyles((colors) => ({
  page: { flex: 1, backgroundColor: colors.bg },
  middle: { flex: 1, justifyContent: "center", backgroundColor: colors.bg },
  list: { padding: 16, gap: 8 },
  row: { padding: 14, borderRadius: 14, backgroundColor: colors.surface },
  name: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
}));
