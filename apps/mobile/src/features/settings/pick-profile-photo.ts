import * as ImagePicker from "expo-image-picker";
import type { UploadedFile } from "@/lib/api";

/** One picture from the library, cropped square; null when the user backs out. */
export async function pickProfilePhoto(): Promise<UploadedFile | null> {
  const { assets } = await ImagePicker.launchImageLibraryAsync({
    mediaTypes: "images",
    allowsEditing: true,
    aspect: [1, 1],
    quality: 0.8,
  });
  const photo = assets?.[0];
  return photo
    ? {
        uri: photo.uri,
        name: photo.fileName ?? "photo.jpg",
        type: photo.mimeType ?? "image/jpeg",
      }
    : null;
}
