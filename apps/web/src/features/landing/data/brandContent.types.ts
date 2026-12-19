/** Shapes of the brand page copy and asset manifest in brandContent.ts. */

export interface BrandColor {
  readonly name: string;
  readonly hex: string;
}

export interface BrandDownloadOption {
  readonly format: string;
  readonly path: string;
}

export interface BrandAsset {
  readonly name: string;
  readonly imagePath: string;
  readonly downloadOptions: readonly BrandDownloadOption[];
  readonly imageAlt: string;
  readonly backgroundColor: "light" | "dark";
  readonly loading?: "eager";
}

export interface BrandAssetGroup {
  readonly heading: string;
  readonly description: string;
  readonly assets: readonly BrandAsset[];
}
