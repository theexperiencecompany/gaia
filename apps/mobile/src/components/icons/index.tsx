/**
 * GAIA icons — React Native
 *
 * Same icon set and SVG path data as web: generated from
 * libs/shared/ts/src/icons/icon-paths.generated.json.
 */

import iconPathData from "@shared/ts/src/icons/icon-paths.generated.json";
import type { ViewStyle } from "react-native";
import Svg, { Path } from "react-native-svg";
import { useResolveClassNames } from "uniwind";
import { useIconColor } from "@/components/card-kit/icon-color";
import { useInheritedTextStyle } from "@/components/card-kit/text-style";
import { cn } from "@/lib/utils";
import type { GaiaIconComponent, IconProps } from "./types";

export { AppIcon } from "./app-icon";
export type { AnyIcon, GaiaIconComponent, IconProps } from "./types";

export type IconName = keyof typeof iconPathData;

interface IconShapes {
  viewBox: string;
  paths: { d: string; evenOdd?: boolean }[];
}

/** The pixel size h-/w-/size- classes resolve to; an icon has no other kind. */
export function iconSize({ width, height }: ViewStyle): {
  width: number;
  height: number;
} {
  if (typeof width !== "number" || typeof height !== "number")
    throw new Error("An icon's size classes must resolve to pixels");
  return { width, height };
}

function createIcon(name: IconName): GaiaIconComponent {
  const { viewBox, paths }: IconShapes = iconPathData[name];
  // biome-ignore lint/correctness/noComponentHookFactories: icon factory; one component per SVG path set, created once at module load
  return function GaiaIcon({
    size,
    width,
    height,
    color,
    className,
    style,
  }: IconProps) {
    // As on web: h-/w-/size- classes size the icon and it takes the surrounding text colour.
    const classes = cn(
      "size-6 text-ink-strong",
      useInheritedTextStyle(),
      className,
    );
    const resolved = useResolveClassNames(classes);
    const ownColor = useIconColor(classes);
    const {
      width: _w,
      height: _h,
      color: _c,
      ...placement
    } = useResolveClassNames(className ?? "");
    const fromClasses = iconSize(resolved);
    return (
      <Svg
        width={width ?? size ?? fromClasses.width}
        height={height ?? size ?? fromClasses.height}
        viewBox={viewBox}
        style={[placement, style]}
      >
        {paths.map(({ d, evenOdd }) => (
          <Path
            key={d}
            d={d}
            fillRule={evenOdd ? "evenodd" : "nonzero"}
            fill={color ?? ownColor}
          />
        ))}
      </Svg>
    );
  };
}

const registry = Object.fromEntries(
  (Object.keys(iconPathData) as IconName[]).map((name) => [
    name,
    createIcon(name),
  ]),
) as Record<IconName, GaiaIconComponent>;

export const gaiaIconRegistry = registry;

export function getGaiaIcon(name: string): GaiaIconComponent | undefined {
  return registry[name as IconName];
}

export const Add01Icon = registry.Add01Icon;
export const AiBrain01Icon = registry.AiBrain01Icon;
export const AiBrainIcon = registry.AiBrainIcon;
export const AiChat02Icon = registry.AiChat02Icon;
export const AiChipIcon = registry.AiChipIcon;
export const AiWebBrowsingIcon = registry.AiWebBrowsingIcon;
export const AlarmClockIcon = registry.AlarmClockIcon;
export const Alert01Icon = registry.Alert01Icon;
export const AlertCircleIcon = registry.AlertCircleIcon;
export const AlignRightIcon = registry.AlignRightIcon;
export const Analytics01Icon = registry.Analytics01Icon;
export const ArrowDown01Icon = registry.ArrowDown01Icon;
export const ArrowDown02Icon = registry.ArrowDown02Icon;
export const ArrowDownIcon = registry.ArrowDownIcon;
export const ArrowLeft01Icon = registry.ArrowLeft01Icon;
export const ArrowRight01Icon = registry.ArrowRight01Icon;
export const ArrowRight02Icon = registry.ArrowRight02Icon;
export const ArrowUp01Icon = registry.ArrowUp01Icon;
export const ArrowUp02Icon = registry.ArrowUp02Icon;
export const ArrowUpRight01Icon = registry.ArrowUpRight01Icon;
export const ArrowUpRight03Icon = registry.ArrowUpRight03Icon;
export const AttachmentIcon = registry.AttachmentIcon;
export const Award01Icon = registry.Award01Icon;
export const BarChartIcon = registry.BarChartIcon;
export const BodyPartMuscleIcon = registry.BodyPartMuscleIcon;
export const BookBookmark02Icon = registry.BookBookmark02Icon;
export const BookOpen01Icon = registry.BookOpen01Icon;
export const Brain02Icon = registry.Brain02Icon;
export const BrainIcon = registry.BrainIcon;
export const Briefcase01Icon = registry.Briefcase01Icon;
export const BubbleChatAddIcon = registry.BubbleChatAddIcon;
export const BubbleChatIcon = registry.BubbleChatIcon;
export const BubbleChatQuestionIcon = registry.BubbleChatQuestionIcon;
export const Calendar01Icon = registry.Calendar01Icon;
export const Calendar03Icon = registry.Calendar03Icon;
export const CalendarCheckIn01Icon = registry.CalendarCheckIn01Icon;
export const CalendarCheckOut01Icon = registry.CalendarCheckOut01Icon;
export const CalendarIcon = registry.CalendarIcon;
export const Call02Icon = registry.Call02Icon;
export const Camera01Icon = registry.Camera01Icon;
export const Cancel01Icon = registry.Cancel01Icon;
export const Chart02Icon = registry.Chart02Icon;
export const ChartBarLineIcon = registry.ChartBarLineIcon;
export const ChartIcon = registry.ChartIcon;
export const ChartIncreaseIcon = registry.ChartIncreaseIcon;
export const ChartLineData01Icon = registry.ChartLineData01Icon;
export const ChartLineData02Icon = registry.ChartLineData02Icon;
export const ChartRingIcon = registry.ChartRingIcon;
export const CheckListIcon = registry.CheckListIcon;
export const CheckmarkBadge01Icon = registry.CheckmarkBadge01Icon;
export const CheckmarkBadge02Icon = registry.CheckmarkBadge02Icon;
export const CheckmarkCircle01Icon = registry.CheckmarkCircle01Icon;
export const CheckmarkCircle02Icon = registry.CheckmarkCircle02Icon;
export const CheckmarkSquare03Icon = registry.CheckmarkSquare03Icon;
export const CircleArrowRight02Icon = registry.CircleArrowRight02Icon;
export const Clock01Icon = registry.Clock01Icon;
export const Clock04Icon = registry.Clock04Icon;
export const CloudAngledRainIcon = registry.CloudAngledRainIcon;
export const CloudAngledZapIcon = registry.CloudAngledZapIcon;
export const CloudFastWindIcon = registry.CloudFastWindIcon;
export const CloudIcon = registry.CloudIcon;
export const CloudLittleRainIcon = registry.CloudLittleRainIcon;
export const CloudSnowIcon = registry.CloudSnowIcon;
export const CodeIcon = registry.CodeIcon;
export const CommandLineIcon = registry.CommandLineIcon;
export const Comment01Icon = registry.Comment01Icon;
export const ComputerIcon = registry.ComputerIcon;
export const ComputerRemoveIcon = registry.ComputerRemoveIcon;
export const ComputerTerminal01Icon = registry.ComputerTerminal01Icon;
export const ConnectIcon = registry.ConnectIcon;
export const Contact01Icon = registry.Contact01Icon;
export const Copy01Icon = registry.Copy01Icon;
export const CpuIcon = registry.CpuIcon;
export const CreditCardIcon = registry.CreditCardIcon;
export const Css3Icon = registry.Css3Icon;
export const CursorInWindowIcon = registry.CursorInWindowIcon;
export const CursorTextIcon = registry.CursorTextIcon;
export const CustomerSupportIcon = registry.CustomerSupportIcon;
export const DashedLineCircleIcon = registry.DashedLineCircleIcon;
export const Database01Icon = registry.Database01Icon;
export const Delete01Icon = registry.Delete01Icon;
export const Delete02Icon = registry.Delete02Icon;
export const DiscordIcon = registry.DiscordIcon;
export const DocumentAttachmentIcon = registry.DocumentAttachmentIcon;
export const Download01Icon = registry.Download01Icon;
export const Download02Icon = registry.Download02Icon;
export const Download04Icon = registry.Download04Icon;
export const DropletIcon = registry.DropletIcon;
export const Edit02Icon = registry.Edit02Icon;
export const EyeIcon = registry.EyeIcon;
export const FastWindIcon = registry.FastWindIcon;
export const FavouriteIcon = registry.FavouriteIcon;
export const File01Icon = registry.File01Icon;
export const File02Icon = registry.File02Icon;
export const FileEditIcon = registry.FileEditIcon;
export const FileEmpty02Icon = registry.FileEmpty02Icon;
export const FileSearchIcon = registry.FileSearchIcon;
export const Fire02Icon = registry.Fire02Icon;
export const Flag01Icon = registry.Flag01Icon;
export const Flag02Icon = registry.Flag02Icon;
export const FlashIcon = registry.FlashIcon;
export const Flowchart01Icon = registry.Flowchart01Icon;
export const FlowCircleIcon = registry.FlowCircleIcon;
export const FlowIcon = registry.FlowIcon;
export const Folder01Icon = registry.Folder01Icon;
export const Folder02Icon = registry.Folder02Icon;
export const FolderFileStorageIcon = registry.FolderFileStorageIcon;
export const FolderIcon = registry.FolderIcon;
export const FullScreenIcon = registry.FullScreenIcon;
export const Github01Icon = registry.Github01Icon;
export const GithubIcon = registry.GithubIcon;
export const GitPullRequestIcon = registry.GitPullRequestIcon;
export const GlobalIcon = registry.GlobalIcon;
export const Globe02Icon = registry.Globe02Icon;
export const GlobeIcon = registry.GlobeIcon;
export const GoogleIcon = registry.GoogleIcon;
export const GridIcon = registry.GridIcon;
export const HelpCircleIcon = registry.HelpCircleIcon;
export const HourglassIcon = registry.HourglassIcon;
export const Html5Icon = registry.Html5Icon;
export const Image01Icon = registry.Image01Icon;
export const Image02Icon = registry.Image02Icon;
export const Image03Icon = registry.Image03Icon;
export const InboxIcon = registry.InboxIcon;
export const InformationCircleIcon = registry.InformationCircleIcon;
export const InstagramIcon = registry.InstagramIcon;
export const InternetIcon = registry.InternetIcon;
export const JavaScriptIcon = registry.JavaScriptIcon;
export const KeyboardIcon = registry.KeyboardIcon;
export const Layers01Icon = registry.Layers01Icon;
export const LayoutGridIcon = registry.LayoutGridIcon;
export const LayoutTable02Icon = registry.LayoutTable02Icon;
export const Link01Icon = registry.Link01Icon;
export const LinkBackwardIcon = registry.LinkBackwardIcon;
export const Linkedin01Icon = registry.Linkedin01Icon;
export const LinkIcon = registry.LinkIcon;
export const LinkSquare01Icon = registry.LinkSquare01Icon;
export const LinkSquare02Icon = registry.LinkSquare02Icon;
export const Loading03Icon = registry.Loading03Icon;
export const Location01Icon = registry.Location01Icon;
export const Logout02Icon = registry.Logout02Icon;
export const MagicWand01Icon = registry.MagicWand01Icon;
export const Mail01Icon = registry.Mail01Icon;
export const MailOpen01Icon = registry.MailOpen01Icon;
export const MailSend01Icon = registry.MailSend01Icon;
export const MapsIcon = registry.MapsIcon;
export const MaximizeScreenIcon = registry.MaximizeScreenIcon;
export const Megaphone01Icon = registry.Megaphone01Icon;
export const Message01Icon = registry.Message01Icon;
export const MessageIcon = registry.MessageIcon;
export const MessageMultiple01Icon = registry.MessageMultiple01Icon;
export const Moon02Icon = registry.Moon02Icon;
export const MoreHorizontalIcon = registry.MoreHorizontalIcon;
export const MoreVerticalIcon = registry.MoreVerticalIcon;
export const Mortarboard01Icon = registry.Mortarboard01Icon;
export const News01Icon = registry.News01Icon;
export const NewsIcon = registry.NewsIcon;
export const NewTwitterIcon = registry.NewTwitterIcon;
export const Note01Icon = registry.Note01Icon;
export const Notification01Icon = registry.Notification01Icon;
export const Notification02Icon = registry.Notification02Icon;
export const NotificationIcon = registry.NotificationIcon;
export const PackageOpenIcon = registry.PackageOpenIcon;
export const PaintBoardIcon = registry.PaintBoardIcon;
export const BowTieIcon = registry.BowTieIcon;
export const CapIcon = registry.CapIcon;
export const GlassesIcon = registry.GlassesIcon;
export const HeadphonesIcon = registry.HeadphonesIcon;
export const MaskTheater01Icon = registry.MaskTheater01Icon;
export const QuillWrite01Icon = registry.QuillWrite01Icon;
export const SunglassesIcon = registry.SunglassesIcon;
export const PaintBrush01Icon = registry.PaintBrush01Icon;
export const PencilEdit01Icon = registry.PencilEdit01Icon;
export const PencilEdit02Icon = registry.PencilEdit02Icon;
export const PieChart01Icon = registry.PieChart01Icon;
export const Pin02Icon = registry.Pin02Icon;
export const PlayIcon = registry.PlayIcon;
export const PlusSignIcon = registry.PlusSignIcon;
export const PodcastIcon = registry.PodcastIcon;
export const Presentation02Icon = registry.Presentation02Icon;
export const PresentationBarChart01Icon = registry.PresentationBarChart01Icon;
export const PuzzleIcon = registry.PuzzleIcon;
export const PythonIcon = registry.PythonIcon;
export const QrCode01Icon = registry.QrCode01Icon;
export const RedditIcon = registry.RedditIcon;
export const RefreshIcon = registry.RefreshIcon;
export const RepeatIcon = registry.RepeatIcon;
export const Rocket01Icon = registry.Rocket01Icon;
export const Search01Icon = registry.Search01Icon;
export const SearchIcon = registry.SearchIcon;
export const SentIcon = registry.SentIcon;
export const Settings01Icon = registry.Settings01Icon;
export const Settings02Icon = registry.Settings02Icon;
export const Share01Icon = registry.Share01Icon;
export const Share08Icon = registry.Share08Icon;
export const ShareIcon = registry.ShareIcon;
export const ShieldIcon = registry.ShieldIcon;
export const ShieldUserIcon = registry.ShieldUserIcon;
export const ShuffleIcon = registry.ShuffleIcon;
export const SidebarLeft01Icon = registry.SidebarLeft01Icon;
export const SidebarRight01Icon = registry.SidebarRight01Icon;
export const SlackIcon = registry.SlackIcon;
export const SourceCodeCircleIcon = registry.SourceCodeCircleIcon;
export const SparklesIcon = registry.SparklesIcon;
export const SquareArrowExpand01Icon = registry.SquareArrowExpand01Icon;
export const SquareArrowUpRight02Icon = registry.SquareArrowUpRight02Icon;
export const SquareRootSquareIcon = registry.SquareRootSquareIcon;
export const StopCircleIcon = registry.StopCircleIcon;
export const StopIcon = registry.StopIcon;
export const Sun03Icon = registry.Sun03Icon;
export const SunriseIcon = registry.SunriseIcon;
export const SunsetIcon = registry.SunsetIcon;
export const Tag01Icon = registry.Tag01Icon;
export const Target01Icon = registry.Target01Icon;
export const Target02Icon = registry.Target02Icon;
export const TaskAddIcon = registry.TaskAddIcon;
export const TaskDailyIcon = registry.TaskDailyIcon;
export const TaskDone01Icon = registry.TaskDone01Icon;
export const TaskEdit01Icon = registry.TaskEdit01Icon;
export const TelegramIcon = registry.TelegramIcon;
export const TelescopeIcon = registry.TelescopeIcon;
export const ThermometerWarmIcon = registry.ThermometerWarmIcon;
export const ThumbsDownIcon = registry.ThumbsDownIcon;
export const ThumbsUpIcon = registry.ThumbsUpIcon;
export const Tick01Icon = registry.Tick01Icon;
export const Tick02Icon = registry.Tick02Icon;
export const TiktokIcon = registry.TiktokIcon;
export const Timer02Icon = registry.Timer02Icon;
export const ToggleOffIcon = registry.ToggleOffIcon;
export const ToggleOnIcon = registry.ToggleOnIcon;
export const ToolsIcon = registry.ToolsIcon;
export const Tornado02Icon = registry.Tornado02Icon;
export const TranslationIcon = registry.TranslationIcon;
export const TwitterIcon = registry.TwitterIcon;
export const Typescript01Icon = registry.Typescript01Icon;
export const UploadCircle01Icon = registry.UploadCircle01Icon;
export const UserCheck01Icon = registry.UserCheck01Icon;
export const UserCircle02Icon = registry.UserCircle02Icon;
export const UserCircleIcon = registry.UserCircleIcon;
export const UserGroupIcon = registry.UserGroupIcon;
export const UserIcon = registry.UserIcon;
export const UserLove01Icon = registry.UserLove01Icon;
export const UserMultipleIcon = registry.UserMultipleIcon;
export const UserSearch01Icon = registry.UserSearch01Icon;
export const VideoIcon = registry.VideoIcon;
export const VisionIcon = registry.VisionIcon;
export const VolumeHighIcon = registry.VolumeHighIcon;
export const VolumeMute01Icon = registry.VolumeMute01Icon;
export const WhatsappIcon = registry.WhatsappIcon;
export const WorkflowCircle06Icon = registry.WorkflowCircle06Icon;
export const WorkflowSquare01Icon = registry.WorkflowSquare01Icon;
export const WorkflowSquare10Icon = registry.WorkflowSquare10Icon;
export const Wrench01Icon = registry.Wrench01Icon;
export const Xml01Icon = registry.Xml01Icon;
export const YoutubeIcon = registry.YoutubeIcon;
export const ZapIcon = registry.ZapIcon;
