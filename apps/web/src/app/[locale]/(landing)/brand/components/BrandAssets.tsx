"use client";

import { BRAND_ASSET_GROUPS } from "@/features/landing/data/brandContent";
import { DownloadAsset } from "./DownloadAsset";

export function BrandAssets() {
  return (
    <div className="space-y-20">
      {BRAND_ASSET_GROUPS.map((group) => (
        <section key={group.heading}>
          <div className="mb-8 text-center">
            <h2 className="title-section mb-3">{group.heading}</h2>
            <p className="text-ink-body">{group.description}</p>
          </div>
          {group.assets.length === 1 ? (
            <div className="flex justify-center">
              <div className="w-full">
                <DownloadAsset
                  {...group.assets[0]}
                  downloadOptions={[
                    ...(group.assets[0]?.downloadOptions ?? []),
                  ]}
                />
              </div>
            </div>
          ) : (
            <div className="grid gap-4 sm:grid-cols-2">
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
