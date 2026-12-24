import type { FileData } from "@gaia/shared/api/generated";
import {
  ALLOWED_FILE_TYPES,
  MAX_FILE_SIZE_BYTES,
  MAX_FILES,
  SUPPORTED_FILE_TYPES_LABEL,
} from "@gaia/shared/constants/attachments";
import { randomUUID } from "expo-crypto";
import * as DocumentPicker from "expo-document-picker";
import * as ImagePicker from "expo-image-picker";
import { toast } from "sonner-native";
import { ApiError } from "@/lib/api";
import { holdWhile } from "@/lib/holds";
import { chatApi } from "./chat-api";
import { openAttachments, useDraftStore } from "./draft-store";

interface PickedFile {
  uri: string;
  name: string;
  mimeType: string;
  size: number | undefined;
}

const BYTES_PER_MB = 1024 * 1024;

const draft = () => useDraftStore.getState();
const held = (key: string) =>
  Object.values(draft().extras)
    .flatMap(({ attachments }) => attachments)
    .find((file) => file.key === key);
const openSlots = () => MAX_FILES - openAttachments().length;

function refusal({ name, mimeType, size = 0 }: PickedFile): string | null {
  if (!ALLOWED_FILE_TYPES.includes(mimeType))
    return `${name}: this file type isn't supported. ${SUPPORTED_FILE_TYPES_LABEL}.`;
  if (size > MAX_FILE_SIZE_BYTES)
    return `${name}: larger than ${MAX_FILE_SIZE_BYTES / BYTES_PER_MB}MB`;
  return null;
}

/** Drop an attachment; one the server already holds is deleted there too. */
export function removeAttachment(key: string): void {
  const removed = held(key);
  draft().changeAttachment(key, () => null);
  if (removed?.uploaded) discard(removed.uploaded);
}

function discard({ fileId }: FileData): void {
  chatApi.deleteFile(fileId).catch((error: unknown) => {
    console.warn("[chat] could not delete a removed file:", error);
  });
}

async function upload(key: string, file: PickedFile): Promise<void> {
  try {
    const uploaded = await chatApi.uploadFile(file);
    if (!held(key)) {
      discard(uploaded);
      return;
    }
    draft().changeAttachment(key, (waiting) => ({ ...waiting, uploaded }));
  } catch (error) {
    draft().changeAttachment(key, () => null);
    toast.error(
      error instanceof ApiError
        ? error.message
        : `Couldn't upload ${file.name}`,
    );
  }
}

/** Put picked files on the message and upload each; those over the limits are named and left out. */
function attach(picked: readonly PickedFile[]): void {
  const fitting = picked.slice(0, openSlots());
  if (fitting.length < picked.length)
    toast.error(`Up to ${MAX_FILES} files per message.`);
  for (const file of fitting) {
    const reason = refusal(file);
    if (reason) {
      toast.error(reason);
      continue;
    }
    const key = randomUUID();
    draft().addAttachment({
      key,
      name: file.name,
      mimeType: file.mimeType,
      previewUri: file.mimeType.startsWith("image/") ? file.uri : null,
      uploaded: null,
    });
    void upload(key, file);
  }
}

const fromPhotos = ({ assets }: ImagePicker.ImagePickerResult): PickedFile[] =>
  (assets ?? []).map(({ uri, fileName, mimeType, fileSize }) => ({
    uri,
    name: fileName ?? "Photo.jpg",
    mimeType: mimeType ?? "image/jpeg",
    size: fileSize,
  }));

// The server reads JPEG, not HEIC, so the system converts what the camera made.
const PHOTO_OPTIONS = {
  mediaTypes: "images",
  quality: 0.9,
  preferredAssetRepresentationMode:
    ImagePicker.UIImagePickerPreferredAssetRepresentationMode.Compatible,
} satisfies ImagePicker.ImagePickerOptions;

export async function pickPhotos(): Promise<void> {
  attach(
    fromPhotos(
      await holdWhile(
        ImagePicker.launchImageLibraryAsync({
          ...PHOTO_OPTIONS,
          allowsMultipleSelection: true,
          selectionLimit: Math.max(1, openSlots()),
        }),
      ),
    ),
  );
}

export async function takePhoto(): Promise<void> {
  const { granted } = await ImagePicker.requestCameraPermissionsAsync();
  if (!granted) {
    toast.error("Allow the camera in Settings to take a photo.");
    return;
  }
  attach(
    fromPhotos(await holdWhile(ImagePicker.launchCameraAsync(PHOTO_OPTIONS))),
  );
}

export async function pickFiles(): Promise<void> {
  const { assets } = await holdWhile(
    DocumentPicker.getDocumentAsync({
      type: ALLOWED_FILE_TYPES,
      multiple: true,
    }),
  );
  attach(
    (assets ?? []).map(({ uri, name, mimeType, size }) => ({
      uri,
      name,
      mimeType: mimeType ?? "",
      size,
    })),
  );
}
