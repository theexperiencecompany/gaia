import type { FileData } from "@gaia/shared/api/generated";
import { Image } from "expo-image";
import { useRouter } from "expo-router";
import { Pressable, StyleSheet, View } from "react-native";
import { FileCard } from "@/components/card-kit/file-card";
import { fileSource } from "@/lib/api";

const PICTURE = 200;

/** The files sent with a message: pictures as themselves, anything else as a card. */
export function SentFiles({ files }: { files: readonly FileData[] }) {
  const router = useRouter();
  if (files.length === 0) return null;
  return (
    <View style={styles.root}>
      {files.map(({ fileId, filename, url, type }) =>
        type?.startsWith("image/") ? (
          <Pressable
            key={fileId}
            accessibilityRole="imagebutton"
            accessibilityLabel={filename}
            onPress={() => router.push({ pathname: "/image", params: { url } })}
          >
            <Image
              source={fileSource(url)}
              style={styles.picture}
              contentFit="cover"
            />
          </Pressable>
        ) : (
          <View key={fileId} style={styles.card}>
            <FileCard
              name={filename}
              mimeType={type ?? ""}
              onPress={() =>
                router.push({
                  pathname: "/file",
                  params: { url, name: filename },
                })
              }
              actions={null}
            />
          </View>
        ),
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { gap: 6, alignItems: "flex-end" },
  picture: { width: PICTURE, height: PICTURE, borderRadius: 20 },
  card: { width: 260 },
});
