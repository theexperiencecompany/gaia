/**
 * Build script to extract SVG path data from gaia-icons React components
 *
 * Run with: npx tsx apps/web/scripts/extract-icon-paths.ts
 *
 * This generates a JSON file with pre-extracted SVG paths that can be used
 * in React Native (mobile) and Edge runtime (OG image generation).
 */

import * as fs from "node:fs";
import * as path from "node:path";
// ESM-compatible directory resolution
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
// Solid-rounded: tool category icons (filled style)
// Stroke-rounded: UI icons (outline style — matches @hugeicons default)
// biome-ignore lint/plugin/no-direct-gaia-icons-import: offline generator reads the icon package's path data directly
import {
  Add01Icon,
  AiBrain01Icon,
  AiBrainIcon,
  AiChat02Icon,
  AiChipIcon,
  AiWebBrowsingIcon,
  AlarmClockIcon,
  Alert01Icon,
  AlertCircleIcon,
  AlignRightIcon,
  Analytics01Icon,
  ArrowDown01Icon,
  ArrowDown02Icon,
  ArrowDownIcon,
  ArrowLeft01Icon,
  ArrowRight01Icon,
  ArrowRight02Icon,
  ArrowUp01Icon,
  ArrowUp02Icon,
  ArrowUpRight01Icon,
  ArrowUpRight03Icon,
  AttachmentIcon,
  Award01Icon,
  BarChartIcon,
  BodyPartMuscleIcon,
  BookBookmark02Icon,
  BookOpen01Icon,
  BowTieIcon,
  Brain02Icon,
  BrainIcon,
  Briefcase01Icon,
  BubbleChatAddIcon,
  BubbleChatIcon,
  BubbleChatQuestionIcon,
  Calendar01Icon,
  Calendar03Icon,
  CalendarCheckIn01Icon,
  CalendarCheckOut01Icon,
  CalendarIcon,
  Call02Icon,
  Camera01Icon,
  Cancel01Icon,
  CapIcon,
  Chart02Icon,
  ChartBarLineIcon,
  ChartIcon,
  ChartIncreaseIcon,
  ChartLineData01Icon,
  ChartLineData02Icon,
  ChartRingIcon,
  CheckListIcon,
  CheckmarkBadge01Icon,
  CheckmarkBadge02Icon,
  CheckmarkCircle01Icon,
  CheckmarkCircle02Icon,
  CheckmarkSquare03Icon,
  CircleArrowRight02Icon,
  Clock01Icon,
  Clock04Icon,
  CloudAngledRainIcon,
  CloudAngledZapIcon,
  CloudFastWindIcon,
  CloudIcon,
  CloudLittleRainIcon,
  CloudSnowIcon,
  CodeIcon,
  CommandLineIcon,
  Comment01Icon,
  ComputerIcon,
  ComputerRemoveIcon,
  ComputerTerminal01Icon,
  ConnectIcon,
  Contact01Icon,
  Copy01Icon,
  CpuIcon,
  CreditCardIcon,
  Css3Icon,
  CursorInWindowIcon,
  CursorTextIcon,
  CustomerService01Icon,
  CustomerSupportIcon,
  DashedLineCircleIcon,
  Database01Icon,
  Delete01Icon,
  Delete02Icon,
  DiscordIcon,
  DocumentAttachmentIcon,
  Download01Icon,
  Download02Icon,
  Download04Icon,
  DropletIcon,
  Edit02Icon,
  EyeIcon,
  FastWindIcon,
  FavouriteIcon,
  File01Icon,
  File02Icon,
  FileEditIcon,
  FileEmpty02Icon,
  FileSearchIcon,
  Fire02Icon,
  Flag01Icon,
  Flag02Icon,
  FlashIcon,
  FlowCircleIcon,
  Flowchart01Icon,
  FlowIcon,
  Folder01Icon,
  Folder02Icon,
  FolderFileStorageIcon,
  FolderIcon,
  FullScreenIcon,
  Github01Icon,
  GithubIcon,
  GitPullRequestIcon,
  GlassesIcon,
  GlobalIcon,
  Globe02Icon,
  GlobeIcon,
  GoogleIcon,
  GridIcon,
  HeadphonesIcon,
  HelpCircleIcon,
  HourglassIcon,
  Html5Icon,
  Image01Icon,
  Image02Icon,
  Image03Icon,
  InboxIcon,
  InformationCircleIcon,
  InstagramIcon,
  InternetIcon,
  JavaScriptIcon,
  KeyboardIcon,
  Layers01Icon,
  LayoutGridIcon,
  LayoutTable02Icon,
  Link01Icon,
  LinkBackwardIcon,
  Linkedin01Icon,
  LinkIcon,
  LinkSquare01Icon,
  LinkSquare02Icon,
  Loading03Icon,
  Location01Icon,
  Logout01Icon,
  Logout02Icon,
  MagicWand01Icon,
  Mail01Icon,
  MailOpen01Icon,
  MailSend01Icon,
  MapsIcon,
  MaskTheater01Icon,
  MaximizeScreenIcon,
  Megaphone01Icon,
  Menu01Icon,
  Message01Icon,
  MessageIcon,
  MessageMultiple01Icon,
  Moon02Icon,
  MoreHorizontalIcon,
  MoreVerticalIcon,
  Mortarboard01Icon,
  News01Icon,
  NewsIcon,
  NewTwitterIcon,
  Note01Icon,
  Notification01Icon,
  Notification02Icon,
  NotificationIcon,
  PackageOpenIcon,
  PaintBoardIcon,
  PaintBrush01Icon,
  PencilEdit01Icon,
  PencilEdit02Icon,
  PieChart01Icon,
  Pin02Icon,
  PlayIcon,
  PlusSignIcon,
  PodcastIcon,
  Presentation02Icon,
  PresentationBarChart01Icon,
  PuzzleIcon,
  PythonIcon,
  QrCode01Icon,
  QuillWrite01Icon,
  RedditIcon,
  RefreshIcon,
  RepeatIcon,
  Rocket01Icon,
  Search01Icon,
  SearchIcon,
  SentIcon,
  Settings01Icon,
  Settings02Icon,
  Share01Icon,
  Share08Icon,
  ShareIcon,
  ShieldIcon,
  ShieldUserIcon,
  ShuffleIcon,
  SidebarLeft01Icon,
  SidebarRight01Icon,
  SlackIcon,
  SourceCodeCircleIcon,
  SparklesIcon,
  SquareArrowExpand01Icon,
  SquareArrowUpRight02Icon,
  SquareRootSquareIcon,
  StopCircleIcon,
  StopIcon,
  Sun03Icon,
  SunglassesIcon,
  SunriseIcon,
  SunsetIcon,
  Tag01Icon,
  Target01Icon,
  Target02Icon,
  TaskAddIcon,
  TaskDailyIcon,
  TaskDone01Icon,
  TaskEdit01Icon,
  TelegramIcon,
  TelescopeIcon,
  ThermometerWarmIcon,
  ThumbsDownIcon,
  ThumbsUpIcon,
  Tick01Icon,
  Tick02Icon,
  TiktokIcon,
  Timer02Icon,
  ToggleOffIcon,
  ToggleOnIcon,
  ToolsIcon,
  Tornado02Icon,
  TranslationIcon,
  TwitterIcon,
  Typescript01Icon,
  UploadCircle01Icon,
  UserCheck01Icon,
  UserCircle02Icon,
  UserCircleIcon,
  UserGroupIcon,
  UserIcon,
  UserLove01Icon,
  UserMultipleIcon,
  UserSearch01Icon,
  VideoIcon,
  VisionIcon,
  VolumeHighIcon,
  VolumeMute01Icon,
  WhatsappIcon,
  WorkflowCircle06Icon,
  WorkflowSquare01Icon,
  WorkflowSquare10Icon,
  Wrench01Icon,
  Xml01Icon,
  YoutubeIcon,
  ZapIcon,
} from "@theexperiencecompany/gaia-icons/solid-rounded";
// biome-ignore lint/plugin/no-direct-gaia-icons-import: offline generator reads the icon package's path data directly
import {
  BowTieIcon as BowTieOutline,
  CapIcon as CapOutline,
  GlassesIcon as GlassesOutline,
  HeadphonesIcon as HeadphonesOutline,
  MaskTheater01Icon as MaskTheater01Outline,
  PaintBoardIcon as PaintBoardOutline,
  PuzzleIcon as PuzzleOutline,
  SparklesIcon as SparklesOutline,
  SunglassesIcon as SunglassesOutline,
} from "@theexperiencecompany/gaia-icons/stroke-rounded";

import * as React from "react";
import * as ReactDOMServer from "react-dom/server";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

type IconComponent = React.ComponentType<{
  size?: number;
  color?: string;
  strokeWidth?: number;
}>;

interface ExtractedPath {
  d: string;
  /** Set on shapes with holes, such as an envelope's flap; without it they fill solid. */
  evenOdd?: true;
}

interface ExtractedSvgData {
  viewBox: string;
  paths: ExtractedPath[];
}

/**
 * Extract SVG path data from a gaia-icons component.
 * Handles both filled (solid) and stroked icons by extracting all path
 * and shape elements and normalising them to a fill-only representation
 * so they can be rendered with react-native-svg <Path fill={color} />.
 */
function extractSvgPaths(
  IconComponent: IconComponent,
  style: "solid" | "stroke",
): ExtractedSvgData {
  const html = ReactDOMServer.renderToStaticMarkup(
    React.createElement(IconComponent, {
      size: 24,
      color: "currentColor",
      strokeWidth: style === "stroke" ? 1.5 : undefined,
    }),
  );

  // Extract viewBox
  const viewBoxMatch = html.match(/viewBox="([^"]+)"/);
  const viewBox = viewBoxMatch?.[1] || "0 0 24 24";

  const paths: ExtractedPath[] = [];
  for (const [element] of html.matchAll(/<path[^>]*/g)) {
    const d = element.match(/\sd="([^"]+)"/)?.[1];
    if (d)
      paths.push(
        element.includes('fill-rule="evenodd"') ? { d, evenOdd: true } : { d },
      );
  }

  return { viewBox, paths };
}

// Solid-rounded tool category icons
const solidIcons: Record<string, IconComponent> = {
  AiBrain01Icon,
  AiChat02Icon,
  AiWebBrowsingIcon,
  AlarmClockIcon,
  ArrowUpRight03Icon,
  AttachmentIcon,
  BodyPartMuscleIcon,
  BookBookmark02Icon,
  BowTieIcon,
  Brain02Icon,
  Briefcase01Icon,
  BubbleChatQuestionIcon,
  CalendarCheckIn01Icon,
  CapIcon,
  ChartBarLineIcon,
  CheckListIcon,
  CircleArrowRight02Icon,
  CommandLineIcon,
  ComputerIcon,
  ComputerRemoveIcon,
  ComputerTerminal01Icon,
  ConnectIcon,
  CursorInWindowIcon,
  CustomerService01Icon,
  EyeIcon,
  FileEmpty02Icon,
  Flag01Icon,
  Folder01Icon,
  FolderFileStorageIcon,
  FullScreenIcon,
  Github01Icon,
  GitPullRequestIcon,
  GithubIcon,
  GlassesIcon,
  GlobalIcon,
  GoogleIcon,
  HeadphonesIcon,
  HourglassIcon,
  Image02Icon,
  InboxIcon,
  InformationCircleIcon,
  InstagramIcon,
  InternetIcon,
  Layers01Icon,
  Linkedin01Icon,
  Logout02Icon,
  MaskTheater01Icon,
  MaximizeScreenIcon,
  Megaphone01Icon,
  MoreHorizontalIcon,
  Mortarboard01Icon,
  NewTwitterIcon,
  NewsIcon,
  NotificationIcon,
  PackageOpenIcon,
  PaintBoardIcon,
  PodcastIcon,
  PuzzleIcon,
  QrCode01Icon,
  QuillWrite01Icon,
  RedditIcon,
  RefreshIcon,
  Rocket01Icon,
  SearchIcon,
  ShieldIcon,
  SidebarLeft01Icon,
  SidebarRight01Icon,
  SourceCodeCircleIcon,
  SparklesIcon,
  SquareArrowUpRight02Icon,
  StopCircleIcon,
  StopIcon,
  SunglassesIcon,
  Target01Icon,
  Target02Icon,
  TaskAddIcon,
  TaskDailyIcon,
  TaskEdit01Icon,
  TelescopeIcon,
  ThermometerWarmIcon,
  TiktokIcon,
  ToolsIcon,
  UserCheck01Icon,
  UserLove01Icon,
  UserMultipleIcon,
  WorkflowCircle06Icon,
  WorkflowSquare01Icon,
  YoutubeIcon,
  ZapIcon,
};

// Stroke-rounded UI icons
const strokeIcons: Record<string, IconComponent> = {
  Add01Icon,
  AiBrainIcon,
  AiChipIcon,
  Alert01Icon,
  AlertCircleIcon,
  AlignRightIcon,
  Analytics01Icon,
  ArrowDown01Icon,
  ArrowDown02Icon,
  ArrowDownIcon,
  ArrowLeft01Icon,
  ArrowRight01Icon,
  ArrowRight02Icon,
  ArrowUp01Icon,
  ArrowUp02Icon,
  ArrowUpRight01Icon,
  Award01Icon,
  BarChartIcon,
  BookOpen01Icon,
  BrainIcon,
  BubbleChatAddIcon,
  BubbleChatIcon,
  Calendar01Icon,
  Calendar03Icon,
  CalendarCheckOut01Icon,
  CalendarIcon,
  Call02Icon,
  Camera01Icon,
  Cancel01Icon,
  Chart02Icon,
  ChartIcon,
  ChartIncreaseIcon,
  ChartLineData01Icon,
  ChartLineData02Icon,
  ChartRingIcon,
  CheckmarkBadge01Icon,
  CheckmarkBadge02Icon,
  CheckmarkCircle01Icon,
  CheckmarkCircle02Icon,
  CheckmarkSquare03Icon,
  Clock01Icon,
  Clock04Icon,
  CloudAngledRainIcon,
  CloudAngledZapIcon,
  CloudFastWindIcon,
  CloudIcon,
  CloudLittleRainIcon,
  CloudSnowIcon,
  CodeIcon,
  Comment01Icon,
  Contact01Icon,
  Copy01Icon,
  CpuIcon,
  CreditCardIcon,
  Css3Icon,
  CursorTextIcon,
  CustomerSupportIcon,
  DashedLineCircleIcon,
  Database01Icon,
  Delete01Icon,
  Delete02Icon,
  DiscordIcon,
  DocumentAttachmentIcon,
  Download01Icon,
  Download02Icon,
  Download04Icon,
  DropletIcon,
  Edit02Icon,
  FastWindIcon,
  FavouriteIcon,
  File01Icon,
  File02Icon,
  FileEditIcon,
  FileSearchIcon,
  Fire02Icon,
  Flag02Icon,
  FlashIcon,
  FlowCircleIcon,
  FlowIcon,
  Flowchart01Icon,
  Folder02Icon,
  FolderIcon,
  Globe02Icon,
  GlobeIcon,
  GridIcon,
  HelpCircleIcon,
  Html5Icon,
  Image01Icon,
  Image03Icon,
  JavaScriptIcon,
  KeyboardIcon,
  LayoutGridIcon,
  LayoutTable02Icon,
  Link01Icon,
  LinkBackwardIcon,
  LinkIcon,
  LinkSquare01Icon,
  LinkSquare02Icon,
  Loading03Icon,
  Location01Icon,
  Logout01Icon,
  MagicWand01Icon,
  Mail01Icon,
  MailOpen01Icon,
  MailSend01Icon,
  MapsIcon,
  Menu01Icon,
  Message01Icon,
  MessageIcon,
  MessageMultiple01Icon,
  Moon02Icon,
  MoreVerticalIcon,
  News01Icon,
  Note01Icon,
  Notification01Icon,
  Notification02Icon,
  PaintBrush01Icon,
  PencilEdit01Icon,
  PencilEdit02Icon,
  PieChart01Icon,
  Pin02Icon,
  PlayIcon,
  PlusSignIcon,
  Presentation02Icon,
  PresentationBarChart01Icon,
  PythonIcon,
  RepeatIcon,
  Search01Icon,
  SentIcon,
  Settings01Icon,
  Settings02Icon,
  Share01Icon,
  Share08Icon,
  ShareIcon,
  ShieldUserIcon,
  ShuffleIcon,
  SlackIcon,
  SquareArrowExpand01Icon,
  SquareRootSquareIcon,
  Sun03Icon,
  SunriseIcon,
  SunsetIcon,
  Tag01Icon,
  TaskDone01Icon,
  TelegramIcon,
  ThumbsDownIcon,
  ThumbsUpIcon,
  Tick01Icon,
  Tick02Icon,
  Timer02Icon,
  ToggleOffIcon,
  ToggleOnIcon,
  Tornado02Icon,
  TranslationIcon,
  TwitterIcon,
  Typescript01Icon,
  UploadCircle01Icon,
  UserCircle02Icon,
  UserCircleIcon,
  UserGroupIcon,
  UserIcon,
  UserSearch01Icon,
  VideoIcon,
  VisionIcon,
  VolumeHighIcon,
  VolumeMute01Icon,
  WhatsappIcon,
  WorkflowSquare10Icon,
  Wrench01Icon,
  Xml01Icon,
};

/** The same icon in lines, for the phone's tabs at rest; picked, they show the filled one. */
const outlineIcons: Record<string, IconComponent> = {
  BowTieIcon: BowTieOutline,
  CapIcon: CapOutline,
  GlassesIcon: GlassesOutline,
  HeadphonesIcon: HeadphonesOutline,
  MaskTheater01Icon: MaskTheater01Outline,
  PaintBoardIcon: PaintBoardOutline,
  PuzzleIcon: PuzzleOutline,
  SparklesIcon: SparklesOutline,
  SunglassesIcon: SunglassesOutline,
};

interface OutlineIcon {
  viewBox: string;
  lines: { d: string; width: number }[];
}

const attribute = (element: string, name: string): string | undefined =>
  element.match(new RegExp(`\\s${name}="([^"]+)"`))?.[1];

/** A circle as a path, so an outline is one kind of shape. */
function circlePath(element: string): string {
  const [cx, cy, r] = ["cx", "cy", "r"].map((name) =>
    Number(attribute(element, name)),
  );
  return `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;
}

function extractOutline(IconComponent: IconComponent): OutlineIcon {
  const html = ReactDOMServer.renderToStaticMarkup(
    React.createElement(IconComponent, { size: 24, color: "currentColor" }),
  );
  const [, svg = "", shapes = ""] =
    html.match(/^(<svg[^>]*>)([\s\S]*)<\/svg>$/) ?? [];
  const lines = [...shapes.matchAll(/<(\w+)[^>]*>/g)].map(([element, kind]) => {
    const d = kind === "circle" ? circlePath(element) : attribute(element, "d");
    if (!d)
      throw new Error(`An outline icon has a shape not known here: ${kind}`);
    return { d, width: Number(attribute(element, "stroke-width") ?? 1.5) };
  });
  return { viewBox: attribute(svg, "viewBox") ?? "0 0 24 24", lines };
}

// Extract paths from all icons
const iconPaths: Record<string, ExtractedSvgData> = {};

console.log("Extracting solid-rounded icons...");
for (const [name, component] of Object.entries(solidIcons)) {
  iconPaths[name] = extractSvgPaths(component, "solid");
  console.log(`  ${name}: ${iconPaths[name].paths.length} paths`);
}

console.log("\nExtracting stroke-rounded icons...");
for (const [name, component] of Object.entries(strokeIcons)) {
  iconPaths[name] = extractSvgPaths(component, "solid");
  console.log(`  ${name}: ${iconPaths[name].paths.length} paths`);
}

console.log(`\nTotal icons extracted: ${Object.keys(iconPaths).length}`);

// Write to web config
const outputPath = path.join(
  __dirname,
  "../src/config/iconPaths.generated.json",
);
fs.writeFileSync(outputPath, JSON.stringify(iconPaths, null, 2));
console.log(`\nWrote icon paths to ${outputPath}`);

// Also write to shared lib (used by mobile)
const sharedOutputPath = path.join(
  __dirname,
  "../../../libs/shared/ts/src/icons/icon-paths.generated.json",
);
fs.mkdirSync(path.dirname(sharedOutputPath), { recursive: true });
fs.writeFileSync(sharedOutputPath, JSON.stringify(iconPaths, null, 2));
console.log(`Wrote icon paths to ${sharedOutputPath}`);

const outlines = Object.fromEntries(
  Object.entries(outlineIcons).map(([name, component]) => [
    name,
    extractOutline(component),
  ]),
);
const outlinesPath = path.join(
  __dirname,
  "../../../libs/shared/ts/src/icons/icon-outlines.generated.json",
);
fs.writeFileSync(outlinesPath, JSON.stringify(outlines, null, 2));
console.log(
  `Wrote ${Object.keys(outlines).length} outlines to ${outlinesPath}`,
);

// Also output TypeScript file for type safety
const tsContent = `/**
 * Auto-generated file - DO NOT EDIT
 * Generated by: npx tsx apps/web/scripts/extract-icon-paths.ts
 */

export interface ExtractedPath {
  readonly d: string;
  readonly evenOdd?: true;
}

export interface ExtractedSvgData {
  readonly viewBox: string;
  readonly paths: readonly ExtractedPath[];
}

export const iconPaths: Record<string, ExtractedSvgData> = ${JSON.stringify(iconPaths, null, 2)};

export function getIconPaths(iconName: string): ExtractedSvgData | null {
  return iconPaths[iconName] || null;
}
`;

const tsOutputPath = path.join(
  __dirname,
  "../src/config/iconPaths.generated.ts",
);
fs.writeFileSync(tsOutputPath, tsContent);
console.log(`Wrote TypeScript file to ${tsOutputPath}`);
