"use client";

import {
  Copy01Icon,
  DownloadCircle01Icon,
  FolderLibraryIcon,
  PackageOpenIcon,
} from "@icons";
import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useRef } from "react";
import { Press } from "@/components/card-kit/press";
import { copyText } from "@/lib/clipboard";
import { toast } from "@/lib/toast";

const menuItemsConfig = [
  {
    id: "copy-logo-svg",
    type: "button" as const,
    label: "Copy Logo as SVG",
    icon: <Copy01Icon className="size-5 shrink-0" />,
    action: "copy-svg",
  },
  {
    id: "download-icon",
    type: "button" as const,
    label: "Download Logo as PNG",
    icon: <DownloadCircle01Icon className="size-5 shrink-0" />,
    action: "download-icon",
  },
  {
    id: "download-wordmark",
    type: "button" as const,
    label: "Download Wordmark as PNG",
    icon: <DownloadCircle01Icon className="size-5 shrink-0" />,
    action: "download-wordmark",
  },
  {
    id: "release-notes",
    type: "link" as const,
    label: "Release Notes",
    href: "https://docs.heygaia.io/release-notes",
    icon: <PackageOpenIcon className="size-5 shrink-0" />,
    target: "_blank",
  },
  {
    id: "brand-assets",
    type: "link" as const,
    label: "Brand Assets",
    href: "/brand",
    icon: <FolderLibraryIcon className="size-5 shrink-0" />,
  },
  {
    id: "experience-company",
    type: "link" as const,
    label: "by The Experience Company",
    href: "https://experience.heygaia.io",
    icon: (
      <Image
        src="/images/logos/experience_logo.svg"
        alt="The Experience Company"
        width={16}
        height={16}
        className="size-5 shrink-0 object-contain"
      />
    ),
    target: "_blank",
  },
];

interface LogoContextMenuPopoverProps {
  readonly x: number;
  readonly y: number;
  readonly onClose: () => void;
}

export default function LogoContextMenuPopover({
  x,
  y,
  onClose,
}: LogoContextMenuPopoverProps) {
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        onClose();
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [onClose]);

  const downloadImageAsPng = useCallback(
    async (imagePath: string, fileName: string): Promise<void> => {
      try {
        const response = await fetch(imagePath);
        if (!response.ok) {
          throw new Error(
            `Failed to fetch image (${response.status} ${response.statusText})`,
          );
        }

        const blob = await response.blob();
        const img = document.createElement("img");
        const objectUrl = URL.createObjectURL(blob);
        try {
          await new Promise((resolve, reject) => {
            img.onload = resolve;
            img.onerror = reject;
            img.src = objectUrl;
          });

          const canvas = document.createElement("canvas");
          canvas.width = img.naturalWidth;
          canvas.height = img.naturalHeight;
          const ctx = canvas.getContext("2d");

          if (!ctx) throw new Error("Failed to get canvas context");

          ctx.drawImage(img, 0, 0);
          const pngBlob = await new Promise<Blob>((resolve, reject) => {
            canvas.toBlob(
              (blobResult) => {
                if (!blobResult) {
                  reject(new Error("Failed to convert image"));
                  return;
                }
                resolve(blobResult);
              },
              "image/png",
              1.0,
            );
          });

          const pngObjectUrl = URL.createObjectURL(pngBlob);
          try {
            const a = document.createElement("a");
            a.href = pngObjectUrl;
            a.download = fileName;
            document.body.appendChild(a);
            a.click();
            a.remove();
          } finally {
            URL.revokeObjectURL(pngObjectUrl);
          }
          toast.success(`Downloaded ${fileName}`);
        } finally {
          URL.revokeObjectURL(objectUrl);
        }
      } catch (error) {
        toast.error("Failed to download image");
        console.error("Failed to download image:", error);
      }
    },
    [],
  );

  const copyLogoAsSvg = useCallback(async (): Promise<void> => {
    try {
      const response = await fetch("/images/logos/logo.svg");
      if (!response.ok) {
        throw new Error(
          `Failed to fetch SVG (${response.status} ${response.statusText})`,
        );
      }
      const svgText = await response.text();
      await copyText(svgText);
      toast.success("Logo SVG copied to clipboard");
    } catch (error) {
      toast.error("Failed to copy SVG");
      console.error("Failed to copy SVG:", error);
    }
  }, []);

  const handleAction = useCallback(
    (action: string) => {
      onClose();
      if (action === "copy-svg") void copyLogoAsSvg();
      if (action === "download-icon")
        void downloadImageAsPng("/images/logos/logo.webp", "gaia-icon.png");
      if (action === "download-wordmark")
        void downloadImageAsPng(
          "/images/logos/text_w_logo_white.webp",
          "gaia-wordmark.png",
        );
    },
    [copyLogoAsSvg, downloadImageAsPng, onClose],
  );

  const itemClassName =
    "relative flex cursor-pointer items-center gap-3 rounded-lg px-2 py-1.5 text-sm outline-hidden select-none hover:bg-tint! hover:text-ink-strong text-ink-muted animate-in fade-in slide-in-from-left-2 duration-100";

  return (
    <div
      ref={menuRef}
      role="menu"
      style={{ left: x, top: y }}
      className="fixed z-menu min-w-44 overflow-hidden rounded-2xl bg-glass p-1.5 floats"
    >
      {menuItemsConfig.map((item, index) => {
        const style = {
          animationDelay: `${index * 50}ms`,
          animationFillMode: "both",
        } as const;

        if (item.type === "link") {
          return (
            <Link
              key={item.id}
              role="menuitem"
              href={item.href}
              onClick={onClose}
              className={itemClassName}
              style={style}
              target={item.target}
            >
              {item.icon}
              <span>{item.label}</span>
            </Link>
          );
        }

        return (
          <Press
            key={item.id}
            className={`${itemClassName} w-full text-left`}
            style={style}
            onPress={() => handleAction(item.action)}
          >
            {item.icon}
            <span>{item.label}</span>
          </Press>
        );
      })}
    </div>
  );
}
