/// <reference types="expo/types/metro-require" />
import { Asset } from "expo-asset";

/** Everything in the shared art folder, by its path there. Metro puts each file in the app. */
const art = require.context(
  "../../../../../../libs/shared/assets/mascot",
  true,
  /\.webp$/,
);

/** The bundled picture at a path of the shared art folder, as React Native names pictures. */
export const artSource = (path: string): number => art(`./${path}`);

/** A bundled picture as a file on this phone; its hash changes when the drawing does. */
export async function artFile(
  path: string,
): Promise<{ uri: string; hash: string }> {
  const asset = await Asset.fromModule(artSource(path)).downloadAsync();
  if (!asset.localUri || !asset.hash)
    throw new Error(`GAIA's picture ${path} is not on this phone`);
  return { uri: asset.localUri, hash: asset.hash };
}
