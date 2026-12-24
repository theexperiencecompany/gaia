import { Skia, type SkTypefaceFontProvider } from "@shopify/react-native-skia";
import { Asset } from "expo-asset";
import { useEffect, useState } from "react";

export const TITLE_FAMILY = "Title";

let font: Promise<SkTypefaceFontProvider> | null = null;

/** The titles' own face. To use another, put it in this file's place. */
async function read(): Promise<SkTypefaceFontProvider> {
  const { localUri } = await Asset.fromModule(
    require("@/assets/fonts/title.otf"),
  ).downloadAsync();
  if (!localUri) throw new Error("The titles' font is not on this phone");
  const face = Skia.Typeface.MakeFreeTypeFaceFromData(
    await Skia.Data.fromURI(localUri),
  );
  if (!face) throw new Error("The titles' font could not be read");
  const provider = Skia.TypefaceFontProvider.Make();
  provider.registerFont(face, TITLE_FAMILY);
  return provider;
}

/** The face once it is read; "failed" leaves the titles to the app's own. */
export function useTitleFont(): SkTypefaceFontProvider | "failed" | null {
  const [face, setFace] = useState<SkTypefaceFontProvider | "failed" | null>(
    null,
  );
  useEffect(() => {
    let hasLeft = false;
    font ??= read();
    font
      .then((read_) => {
        if (!hasLeft) setFace(read_);
      })
      .catch((error: unknown) => {
        font = null;
        console.error("[first-launch] the titles' font did not load", error);
        if (!hasLeft) setFace("failed");
      });
    return () => {
      hasLeft = true;
    };
  }, []);
  return face;
}
