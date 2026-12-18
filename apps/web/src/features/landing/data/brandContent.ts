/** Brand page copy and asset manifest shared by the HTML page and its markdown variant. */

export const BRAND_INTRO = {
  lead: "Download the official GAIA logo as SVG or PNG, the GAIA wordmark in black and white, and The Experience Company logos. Use the SVG for print and anything that scales, and the PNG for slides, documents and social posts.",
  note: "These are the assets for GAIA, the proactive AI assistant at heygaia.io, made by The Experience Company. GAIA is not affiliated with the Gaia streaming service or other companies that share the name.",
} as const;

export interface BrandColor {
  readonly name: string;
  readonly hex: string;
}

export const BRAND_COLORS: readonly BrandColor[] = [
  { name: "Primary Blue", hex: "#00BBFF" },
  { name: "Black", hex: "#000000" },
  { name: "White", hex: "#FFFFFF" },
];

export const BRAND_NAMING = [
  {
    term: "The Experience Company",
    body: 'is our parent company name, building products that create exceptional user experiences. Always use proper capitalization and the full name "The Experience Company".',
  },
  {
    term: "GAIA",
    body: "(General-purpose AI Assistant) is our flagship product, an AI-powered personal assistant. Always spell GAIA in all capitals when referring to our product.",
  },
] as const;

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

export const BRAND_ASSET_GROUPS: readonly BrandAssetGroup[] = [
  {
    heading: "GAIA Logo",
    description: "The primary GAIA brand mark",
    assets: [
      {
        name: "GAIA Logo",
        backgroundColor: "dark",
        imagePath: "/brand/gaia_logo.svg",
        downloadOptions: [
          { format: ".svg", path: "/brand/gaia_logo.svg" },
          { format: ".png", path: "/brand/gaia_logo.png" },
        ],
        imageAlt: "The GAIA logo mark on a dark background",
        loading: "eager",
      },
    ],
  },
  {
    heading: "GAIA Wordmarks",
    description: "Full GAIA wordmarks for various backgrounds",
    assets: [
      {
        name: "GAIA Wordmark Black",
        imagePath: "/brand/gaia_wordmark_black.png",
        downloadOptions: [
          { format: ".png", path: "/brand/gaia_wordmark_black.png" },
        ],
        imageAlt: "GAIA Wordmark in black",
        backgroundColor: "light",
      },
      {
        name: "GAIA Wordmark White",
        imagePath: "/brand/gaia_wordmark_white.png",
        downloadOptions: [
          { format: ".png", path: "/brand/gaia_wordmark_white.png" },
        ],
        imageAlt: "GAIA Wordmark in white",
        backgroundColor: "dark",
      },
    ],
  },
  {
    heading: "The Experience Company Logo",
    description: "The Experience Company brand mark in multiple variants",
    assets: [
      {
        name: "Experience Logo Black",
        imagePath: "/brand/experience_logo_black.svg",
        downloadOptions: [
          { format: ".svg", path: "/brand/experience_logo_black.svg" },
          { format: ".png", path: "/brand/experience_logo_black.png" },
        ],
        imageAlt: "The Experience Company Logo in black",
        backgroundColor: "light",
      },
      {
        name: "Experience Logo White",
        imagePath: "/brand/experience_logo_white.svg",
        downloadOptions: [
          { format: ".svg", path: "/brand/experience_logo_white.svg" },
          { format: ".png", path: "/brand/experience_logo_white.png" },
        ],
        imageAlt: "The Experience Company Logo in white",
        backgroundColor: "dark",
      },
    ],
  },
  {
    heading: "Experience Wordmarks",
    description: '"Experience" wordmark variations',
    assets: [
      {
        name: "Experience Wordmark Black",
        imagePath: "/brand/experience_wordmark_black.png",
        downloadOptions: [
          { format: ".png", path: "/brand/experience_wordmark_black.png" },
        ],
        imageAlt: "Experience wordmark in black",
        backgroundColor: "light",
      },
      {
        name: "Experience Wordmark White",
        imagePath: "/brand/experience_wordmark_white.png",
        downloadOptions: [
          { format: ".png", path: "/brand/experience_wordmark_white.png" },
        ],
        imageAlt: "Experience wordmark in white",
        backgroundColor: "dark",
      },
    ],
  },
  {
    heading: "The Experience Company Full Wordmarks",
    description: 'Complete "The Experience Company" wordmark',
    assets: [
      {
        name: "Full Wordmark Black",
        imagePath: "/brand/experience_full_wordmark_black.png",
        downloadOptions: [
          {
            format: ".png",
            path: "/brand/experience_full_wordmark_black.png",
          },
        ],
        imageAlt: "The Experience Company full wordmark in black",
        backgroundColor: "light",
      },
      {
        name: "Full Wordmark White",
        imagePath: "/brand/experience_full_wordmark_white.png",
        downloadOptions: [
          {
            format: ".png",
            path: "/brand/experience_full_wordmark_white.png",
          },
        ],
        imageAlt: "The Experience Company full wordmark in white",
        backgroundColor: "dark",
      },
    ],
  },
];

export const BRAND_USAGE_GUIDELINES = [
  {
    heading: "Logo Usage",
    paragraphs: [
      "Use the full logo with wordmark whenever space allows. For tight layouts or logo grids, the standalone icon is acceptable.",
      "Monochrome usage is preferred. Use white logos on dark backgrounds and black logos on light backgrounds for optimal visibility and brand consistency.",
    ],
  },
  {
    heading: "Spacing & Sizing",
    paragraphs: [
      "Provide plenty of space around our brand assets. Make them big or make them small, but give them room to breathe. They shouldn't feel cramped or cluttered.",
      "Maintain clear space around our logos equal to the height of the logo icon. This ensures the logo has room to breathe and maintains visual impact.",
      "The minimum logo size should be 32px in height for digital use and 0.5 inches for print to maintain legibility.",
    ],
  },
] as const;

export const BRAND_DONTS = [
  "Do not alter, rotate, or modify the logos in any way",
  "Do not change the logo colors outside the approved palette",
  "Do not place logos on busy backgrounds that reduce legibility",
  "Do not stretch or distort the logo proportions",
  "Do not use the logos to imply endorsement without permission",
] as const;

export const BRAND_LEGAL_NOTICE =
  "The provided graphics are proprietary and protected under intellectual property laws. Please do not alter these files in any way, display these graphics in a way that implies a relationship, affiliation, or endorsement by The Experience Company of your product, service, or business, or use these graphics as part of your own product, business, or service's name.";

export const BRAND_ASSETS_ZIP = "/brand/brand-assets.zip";
