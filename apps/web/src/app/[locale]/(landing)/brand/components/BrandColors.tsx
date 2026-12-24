"use client";

import { Tick01Icon } from "@icons";
import { useState } from "react";
import { Press } from "@/components/card-kit/press";
import { BRAND_COLORS } from "@/features/landing/data/brandContent";
import type { BrandColor } from "@/features/landing/data/brandContent.types";
import { copyWithFeedback } from "@/lib/clipboard";

interface ColorCardProps extends BrandColor {
  readonly hex: string;
}

function ColorCard({ name, hex }: ColorCardProps) {
  const [copied, setCopied] = useState(false);

  const copyToClipboard = async (text: string) => {
    if (!(await copyWithFeedback(text))) return;
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Press
      onPress={() => copyToClipboard(hex)}
      className={`group relative overflow-hidden rounded-3xl text-left h-50 flex flex-col justify-end bg-picked ${hex === "#000000" ? "on-media outline-1 outline-line-strong text-ink-strong" : "text-on-bright"}`}
      style={{ "--picked": hex }}
    >
      <div className="space-y-2 p-4">
        <h3 className="font-semibold">{name}</h3>
        <div className="space-y-1">
          <div
            className={
              "flex items-center justify-between rounded px-2 py-1 text-sm "
            }
          >
            <span>{hex}</span>
            {copied ? (
              <Tick01Icon className="h-4 w-4 text-success" />
            ) : (
              <span className="text-xs opacity-0 group-hover:opacity-100">
                Copy
              </span>
            )}
          </div>
        </div>
      </div>
    </Press>
  );
}

export function BrandColors() {
  return (
    <div>
      <div className="mb-8">
        <h2 className="mb-3 text-3xl font-semibold">Brand Colors</h2>
        <p className="text-ink-body">
          Our primary brand colors. Click any color to copy its hex or RGB
          value.
        </p>
      </div>
      <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
        {BRAND_COLORS.map((color) => (
          <ColorCard key={color.name} {...color} />
        ))}
      </div>
    </div>
  );
}
