import { useEffect, useState } from "react";
import { installFixtureTransport } from "@/lib/api/fixtureTransport";

import { answerGalleryRequest } from "./galleryTransport";

/** Route the app's API calls through the gallery fixtures while the page is mounted; true once they are. */
export function useGalleryTransport(): boolean {
  const [installed, setInstalled] = useState(false);
  useEffect(() => {
    const restore = installFixtureTransport(answerGalleryRequest);
    setInstalled(true);
    return () => {
      restore();
      setInstalled(false);
    };
  }, []);
  return installed;
}
