"use client";

import { Download01Icon } from "@icons";
import Image, { type ImageProps } from "next/image";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";

interface DownloadOption {
  format: string;
  path: string;
  variant?: string;
}

interface DownloadAssetProps {
  name: string;
  imagePath: string;
  downloadOptions: DownloadOption[];
  imageAlt: string;
  backgroundColor?: "light" | "dark";
  /** Eager for the asset that starts in the first viewport. */
  loading?: ImageProps["loading"];
}

function downloadAsset(path: string, format: string) {
  const link = document.createElement("a");
  link.href = path;
  link.download = path.split("/").pop() || `download${format}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export function DownloadAsset({
  name,
  imagePath,
  downloadOptions,
  imageAlt,
  backgroundColor = "light",
  loading = "lazy",
}: Readonly<DownloadAssetProps>) {
  const [isHovered, setIsHovered] = useState(false);

  const bgClass =
    backgroundColor === "dark"
      ? "scheme-dark bg-panel"
      : "scheme-light bg-panel";

  return (
    <div
      className="group relative"
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
    >
      <div className={`relative h-72 overflow-hidden rounded-5xl ${bgClass}`}>
        <div className="flex h-full items-center justify-center p-8">
          <Image
            src={imagePath}
            alt={imageAlt}
            width={800}
            height={600}
            sizes="320px"
            className="h-28 w-auto max-w-[70%] object-contain"
            loading={loading}
          />
        </div>

        {/* Download Buttons - Bottom Right on Hover */}
        <div
          className={`absolute bottom-4 right-4 flex gap-2 transition-opacity duration-300 ${isHovered ? "opacity-100" : "opacity-0"}`}
        >
          {downloadOptions.map((option) => (
            <GaiaButton
              variant="default-soft"
              key={`${option.format}-${option.variant || "default"}`}
              size="sm"
              onPress={() => downloadAsset(option.path, option.format)}
            >
              <Download01Icon width={15} height={15} />
              {option.variant
                ? `${option.format} (${option.variant})`
                : option.format}
            </GaiaButton>
          ))}
        </div>
      </div>

      {/* Asset Name */}
      <div className="mt-4 flex items-baseline justify-between px-3">
        <h3 className="font-semibold text-ink-strong">{name}</h3>
        <p className="text-sm text-ink-muted">
          {downloadOptions.map(({ format }) => format).join(", ")}
        </p>
      </div>
    </div>
  );
}
