import { oncePerFile } from "@shared/sign-in/oncePerFile";
import { artUrl } from "@/features/mascot/config/art";

const artFiles = oncePerFile<Blob>();

/** A picture of the art folder, downloaded once: ahead of the pick that needs it, or by it. */
export function artFile(
  path: string,
  priority: RequestPriority = "auto",
): Promise<Blob> {
  return artFiles(artUrl(path), async (url) => {
    const file = await fetch(url, { priority });
    if (!file.ok)
      throw new Error(`GAIA's picture ${path} did not load: ${file.status}`);
    return file.blob();
  });
}
