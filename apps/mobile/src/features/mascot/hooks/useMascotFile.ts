import type { RiveFile } from "@rive-app/react-native";
import { useEffect, useState } from "react";
import { mascotFile } from "../lib/player";

/** The animated file once it is read; null before, and when it could not be. */
export function useMascotFile(): RiveFile | null {
  const [file, setFile] = useState<RiveFile | null>(null);
  useEffect(() => {
    let hasLeft = false;
    mascotFile()
      .then((read) => {
        if (!hasLeft) setFile(read);
      })
      // The still stays up in its place.
      .catch((error: unknown) =>
        console.error("[mascot] GAIA's animation did not load", error),
      );
    return () => {
      hasLeft = true;
    };
  }, []);
  return file;
}
