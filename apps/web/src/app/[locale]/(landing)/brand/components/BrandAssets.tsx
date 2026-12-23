"use client";

import { BRAND_ASSET_GROUPS } from "@/features/landing/data/brandContent";
import { DownloadAsset } from "./DownloadAsset";

export function BrandAssets() {
  return (
    <div className="space-y-24">
      {BRAND_ASSET_GROUPS.map((group) => (
        <section key={group.heading}>
          <div className="mb-8 text-center">
            <h2 className="mb-3 text-3xl font-medium">{group.heading}</h2>
            <p className="text-ink-body dark:text-ink-faint">
              {group.description}
            </p>
          </div>
          {group.assets.length === 1 ? (
            <div className="flex justify-center">
              <div className="w-full max-w-md">
                <DownloadAsset
                  {...group.assets[0]}
                  downloadOptions={[
                    ...(group.assets[0]?.downloadOptions ?? []),
                  ]}
                />
              </div>
            </div>
          ) : (
            <div className="grid gap-8 sm:grid-cols-2">
              {group.assets.map((asset) => (
                <DownloadAsset
                  key={asset.name}
                  {...asset}
                  downloadOptions={[...asset.downloadOptions]}
                />
              ))}
            </div>
          )}
        </section>
      ))}
    </div>
  );
}
