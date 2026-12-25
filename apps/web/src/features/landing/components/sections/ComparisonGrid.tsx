"use client";

import { Tooltip } from "@heroui/react";
import { ArrowRight02Icon, Cancel01Icon, Tick02Icon } from "@icons";
import Image from "next/image";
import { SiteLink } from "@/components/seo/SiteLink";
import { getImageDimensions } from "@/lib/imageDimensions";

import LargeHeader from "../shared/LargeHeader";

type CellValue =
  | { type: "yes" }
  | { type: "no" }
  | { type: "partial"; label: string }
  | { type: "text"; label: string };

interface CompetitorInfo {
  name: string;
  slug: string | null;
  logo: { type: "image"; src: string } | { type: "letter"; char: string };
}

const COMPETITORS: CompetitorInfo[] = [
  {
    name: "GAIA",
    slug: null,
    logo: { type: "image", src: "/brand/gaia_logo.svg" },
  },
  {
    name: "OpenClaw",
    slug: "openclaw",
    logo: { type: "image", src: "/images/icons/openclaw.svg" },
  },
  {
    name: "Poke",
    slug: "poke",
    logo: { type: "image", src: "/images/icons/poke.webp" },
  },
  {
    name: "ChatGPT",
    slug: "chatgpt",
    logo: { type: "image", src: "/images/icons/chatgpt.webp" },
  },
  {
    name: "Claude",
    slug: "claude",
    logo: { type: "image", src: "https://cdn.simpleicons.org/claude/D97757" },
  },
  {
    name: "Gemini",
    slug: "gemini",
    logo: { type: "image", src: "/images/icons/gemini.webp" },
  },
];

interface GridRow {
  feature: string;
  values: [CellValue, CellValue, CellValue, CellValue, CellValue, CellValue];
}

const GRID_ROWS: GridRow[] = [
  {
    feature: "Acts before you ask",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "WhatsApp / Slack / Telegram",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Mobile + Desktop app",
    values: [
      { type: "yes" },
      { type: "partial", label: "CLI" },
      { type: "no" },
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
    ],
  },
  {
    feature: "Open source + self-host",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Zero Technical Setup",
    values: [
      { type: "yes" },
      { type: "no" },
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
    ],
  },
  {
    feature: "Multi-step workflows",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "partial", label: "Basic recipes" },
      { type: "no" },
      { type: "yes" },
      { type: "no" },
    ],
  },
  {
    feature: "Automated todo list",
    values: [
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Community integration marketplace",
    values: [
      { type: "yes" },
      { type: "yes" },
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
    ],
  },
  {
    feature: "Unified view (tasks + email + calendar)",
    values: [
      { type: "yes" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "no" },
      { type: "partial", label: "Google Workspace only" },
    ],
  },
  {
    feature: "Integrations",
    values: [
      { type: "text", label: "Native + MCP" },
      { type: "text", label: "50+ + 100 skills" },
      { type: "text", label: "~10 services + MCP" },
      { type: "no" },
      { type: "text", label: "MCP connectors" },
      { type: "no" },
    ],
  },
];

function BrandLogo({
  competitor,
  alt,
}: Readonly<{
  competitor: CompetitorInfo;
  alt: string;
}>) {
  if (competitor.logo.type === "image") {
    const { width, height } = getImageDimensions(competitor.logo.src);

    return (
      <div className="relative h-7 w-7 overflow-hidden rounded-md">
        <Image
          src={competitor.logo.src}
          alt={alt}
          width={width}
          height={height}
          className="absolute inset-0 h-full w-full object-contain p-0.5"
          sizes="28px"
          unoptimized
        />
      </div>
    );
  }
  return (
    <div className="flex h-7 w-7 items-center justify-center rounded-md bg-control text-xs font-semibold text-ink">
      {competitor.logo.char}
    </div>
  );
}

function Cell({ value }: Readonly<{ value: CellValue }>) {
  if (value.type === "yes") {
    return <Tick02Icon width={18} className="mx-auto text-success" />;
  }
  if (value.type === "no") {
    return <Cancel01Icon width={18} className="mx-auto text-ink-ghost" />;
  }
  if (value.type === "partial") {
    return (
      <span className="text-2xs leading-snug text-warning">{value.label}</span>
    );
  }
  return (
    <span className="text-sm leading-snug text-ink-muted">{value.label}</span>
  );
}

export default function ComparisonGrid() {
  return (
    <section className="flex w-full flex-col items-center pb-28">
      <div className="flex w-full max-w-6xl flex-col items-center gap-10">
        <LargeHeader
          headingText="Your chatbot doesn't do this."
          subHeadingText="Everything ChatGPT does. Plus everything it doesn't."
          centered
        />

        <div className="w-full overflow-x-auto">
          <table className="w-full min-w-180 border-collapse">
            <thead>
              <tr>
                <th className="w-64 px-4 py-5 text-left text-[15px] font-normal text-ink-muted">
                  Feature
                </th>
                {COMPETITORS.map((c) => (
                  <th
                    key={c.name}
                    className={`px-4 py-5 text-center align-middle ${
                      c.slug === null ? "rounded-t-3xl bg-panel" : ""
                    }`}
                  >
                    <Tooltip>
                      <Tooltip.Trigger
                        aria-label={c.slug ? `Compare with ${c.name}` : c.name}
                      >
                        {c.slug ? (
                          <SiteLink
                            href={`/compare/${c.slug}`}
                            aria-label={`Compare with ${c.name}`}
                            className="inline-flex transition-transform hover:scale-110"
                          >
                            <BrandLogo competitor={c} alt="" />
                          </SiteLink>
                        ) : (
                          <span className="inline-flex">
                            <BrandLogo competitor={c} alt={c.name} />
                          </span>
                        )}
                      </Tooltip.Trigger>
                      <Tooltip.Content placement="top">
                        {c.name}
                      </Tooltip.Content>
                    </Tooltip>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {GRID_ROWS.map((row) => (
                <tr key={row.feature} className="group border-t border-line">
                  <td className="p-4 text-[15px] font-medium text-ink">
                    {row.feature}
                  </td>
                  {row.values.map((value, j) => (
                    <td
                      key={COMPETITORS[j]?.name ?? `cell-${j}`}
                      className={`p-4 text-center align-middle ${
                        COMPETITORS[j]?.slug === null
                          ? "bg-panel group-last:rounded-b-3xl"
                          : ""
                      }`}
                    >
                      <Cell value={value} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <p className="text-center text-[15px] text-ink-muted">
          Sourced from official websites and documentation.{" "}
          <SiteLink
            href="/compare"
            className="inline-flex items-center gap-1 underline underline-offset-2 transition-colors hover:text-ink-body"
          >
            See full comparisons
            <ArrowRight02Icon width={12} height={12} />
          </SiteLink>
        </p>
      </div>
    </section>
  );
}
