/**
 * Rule (web_chat.no_send_while_uploading): a message never goes out with an attachment the
 * user attached missing, or with one they removed: send is held while any chip uploads, and
 * once none does, the files the send carries are exactly the chips on screen.
 *
 * Covers apps/web/src/stores/composerStore.ts (addUploadedFile, replaceUploadedFile,
 * addUploadedFileData, removeUploadedFile, clearAllFiles) and the isUploading flag
 * useComposerIsUploading reads for useComposerSubmit.ts:61, driven in the order
 * useFileAttachments.ts:93-150 performs them: chip added uploading; on the answer the chip is
 * replaced and its data added; a failed or cancelled upload removes the chip; a send clears all.
 *
 * Why it matters: the message goes out missing its file, or naming a file the user removed.
 *
 * Mutant (proven red): composerStore.ts removeUploadedFile keeps uploadedFileData, so a removed
 * chip's file is still sent.
 *
 * Bounds: two files; each is attached, then settles, fails, or is removed by the user.
 */
import type { UploadedFilePreview } from "../../../apps/web/src/features/chat/components/files/FilePreview";
import { useComposerStore } from "../../../apps/web/src/stores/composerStore";

type FileKey = "f1" | "f2";

const store = () => useComposerStore.getState();
const stage: Record<FileKey, "none" | "uploading" | "settled" | "gone"> = {
  f1: "none",
  f2: "none",
};

const chip = (id: string, isUploading: boolean): UploadedFilePreview =>
  ({
    id,
    url: "",
    name: id,
    type: "text/plain",
    size: 1,
    isUploading,
  }) as UploadedFilePreview;

export const attach = (file: FileKey) => {
  if (stage[file] !== "none") return;
  stage[file] = "uploading";
  store().addUploadedFile(chip(`tmp-${file}`, true));
};

/** The upload answered: the chip becomes the saved file and its data joins what is sent. */
export const uploadSucceeds = (file: FileKey) => {
  if (stage[file] !== "uploading") return;
  stage[file] = "settled";
  store().replaceUploadedFile(`tmp-${file}`, chip(`srv-${file}`, false));
  store().addUploadedFileData({
    fileId: `srv-${file}`,
    url: "",
    filename: file,
    description: "",
    message: "",
    type: "text/plain",
    size: 1,
  } as never);
};

export const uploadFails = (file: FileKey) => {
  if (stage[file] !== "uploading") return;
  stage[file] = "gone";
  store().removeUploadedFile(`tmp-${file}`);
};

/** The user removes a chip, whichever id it carries now. */
export const userRemoves = (file: FileKey) => {
  if (stage[file] === "uploading") {
    stage[file] = "gone";
    store().removeUploadedFile(`tmp-${file}`);
  } else if (stage[file] === "settled") {
    stage[file] = "gone";
    store().removeUploadedFile(`srv-${file}`);
  }
};

/** A send that passed the guard clears the composer (useComposerSubmit.ts:90). */
export const send = () => {
  if (store().uploadedFiles.some((c) => c.isUploading)) return;
  store().clearAllFiles();
  for (const file of ["f1", "f2"] as FileKey[]) {
    if (stage[file] === "settled") stage[file] = "gone";
  }
};

/** Once nothing uploads, what would be sent is exactly the chips on screen. */
export const sendsExactlyTheAttachedFiles = () => {
  const { uploadedFiles, uploadedFileData } = store();
  if (uploadedFiles.some((c) => c.isUploading)) return true;
  const shown = uploadedFiles.map((c) => c.id).sort();
  const sent = uploadedFileData.map((d) => d.fileId).sort();
  return JSON.stringify(shown) === JSON.stringify(sent);
};
