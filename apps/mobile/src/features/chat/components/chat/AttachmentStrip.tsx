import { Image } from "expo-image";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { AttachmentIcon, Cancel01Icon } from "@/components/icons";
import { removeAttachment } from "@/features/chat/attachments";
import { type Attachment, useDraftStore } from "@/features/chat/draft-store";
import { fonts, themedStyles, useColors } from "@/ui/theme";

const TILE = 64;

function AttachmentTile({ file }: { file: Attachment }) {
  const colors = useColors();
  const styles = useStyles();
  const isUploading = file.uploaded === null;
  return (
    <View
      style={styles.tile}
      accessibilityLabel={`${file.name}${isUploading ? ", uploading" : ""}`}
    >
      {file.previewUri ? (
        <Image
          source={file.previewUri}
          style={StyleSheet.absoluteFill}
          contentFit="cover"
        />
      ) : (
        <View style={styles.document}>
          <AttachmentIcon size={18} color={colors.textSecondary} />
          <Text style={styles.name} numberOfLines={1}>
            {file.name}
          </Text>
        </View>
      )}
      {isUploading && (
        <View style={styles.uploading}>
          <ActivityIndicator size="small" color={colors.text} />
        </View>
      )}
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`Remove ${file.name}`}
        hitSlop={8}
        onPress={() => removeAttachment(file.key)}
        style={styles.remove}
      >
        <Cancel01Icon size={11} color={colors.text} />
      </Pressable>
    </View>
  );
}

/** The files on the message being written. */
export function AttachmentStrip() {
  const styles = useStyles();
  const attachments = useDraftStore((state) => state.attachments);
  if (attachments.length === 0) return null;
  return (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      keyboardShouldPersistTaps="handled"
      contentContainerStyle={styles.strip}
    >
      {attachments.map((file) => (
        <AttachmentTile key={file.key} file={file} />
      ))}
    </ScrollView>
  );
}

const useStyles = themedStyles((colors) => ({
  strip: { gap: 8, paddingHorizontal: 14, paddingTop: 14 },
  tile: {
    width: TILE,
    height: TILE,
    borderRadius: 14,
    borderCurve: "continuous",
    overflow: "hidden",
    backgroundColor: colors.surfaceStrong,
  },
  document: { flex: 1, alignItems: "center", justifyContent: "center", gap: 4 },
  name: {
    maxWidth: TILE - 10,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 10,
  },
  uploading: {
    ...StyleSheet.absoluteFill,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.scrim,
  },
  remove: {
    position: "absolute",
    top: 4,
    right: 4,
    width: 20,
    height: 20,
    borderRadius: 10,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "rgba(0,0,0,0.65)",
  },
}));
