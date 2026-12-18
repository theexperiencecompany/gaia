import Image, { type ImageProps } from "next/image";
import { cn } from "@/lib/utils";
import { BrandIcon } from "./BrandIcon";

/** GAIA's logo tilted against another tool's favicon, leading a comparison or alternative card. */
export function VersusLogos({
  name,
  domain,
  slug,
  loading,
  size = "md",
}: {
  readonly name: string;
  readonly domain: string;
  readonly slug?: string;
  readonly loading: ImageProps["loading"];
  readonly size?: "md" | "lg";
}) {
  const large = size === "lg";

  return (
    <div
      className={cn("flex items-center", large ? "-space-x-3" : "-space-x-2")}
    >
      <div
        className={cn(
          "relative flex items-center justify-center p-0",
          large ? "h-12 w-12" : "h-9 w-9",
        )}
        style={{ rotate: "-9deg", zIndex: 1 }}
      >
        <Image
          src="/images/logos/macos.webp"
          alt="GAIA logo"
          width={large ? 64 : 50}
          height={large ? 64 : 50}
          loading={loading}
        />
      </div>
      <div
        className={cn(
          "relative flex items-center justify-center overflow-hidden rounded-md p-0",
          large ? "h-11 w-11" : "h-8 w-8",
        )}
        style={{ rotate: "9deg", zIndex: 0 }}
      >
        <BrandIcon
          name={name}
          domain={domain}
          slug={slug}
          size={large ? 44 : 32}
          loading={loading}
        />
      </div>
    </div>
  );
}
