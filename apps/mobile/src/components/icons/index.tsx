/**
 * GAIA icons — React Native
 *
 * Same icon set and SVG path data as web: generated from
 * libs/shared/ts/src/icons/icon-paths.generated.json.
 */
import iconPathData from "@shared/ts/src/icons/icon-paths.generated.json";
import Svg, { Path } from "react-native-svg";
import type { GaiaIconComponent, IconProps } from "./types";

export { AppIcon } from "./app-icon";
export type { AnyIcon, GaiaIconComponent, IconProps } from "./types";

type IconName = keyof typeof iconPathData;

function createIcon(name: IconName): GaiaIconComponent {
  const { viewBox, paths } = iconPathData[name];
  // biome-ignore lint/correctness/noComponentHookFactories: icon factory; one component per SVG path set, created once at module load
  return function GaiaIcon({
    size = 24,
    width,
    height,
    color = "#ffffff",
    style,
  }: IconProps) {
    return (
      <Svg
        width={width ?? size}
        height={height ?? size}
        viewBox={viewBox}
        style={style}
      >
        {paths.map((d, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: stable path list per icon
          <Path key={i} d={d} fill={color} />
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
export const AiChipIcon = registry.AiChipIcon;
export const AlarmClockIcon = registry.AlarmClockIcon;
export const Alert01Icon = registry.Alert01Icon;
export const AlertCircleIcon = registry.AlertCircleIcon;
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
export const Award01Icon = registry.Award01Icon;
export const BarChartIcon = registry.BarChartIcon;
export const BodyPartMuscleIcon = registry.BodyPartMuscleIcon;
export const BookBookmark02Icon = registry.BookBookmark02Icon;
export const BookOpen01Icon = registry.BookOpen01Icon;
export const Brain02Icon = registry.Brain02Icon;
export const BrainIcon = registry.BrainIcon;
export const BubbleChatAddIcon = registry.BubbleChatAddIcon;
export const BubbleChatIcon = registry.BubbleChatIcon;
export const Calendar01Icon = registry.Calendar01Icon;
export const Calendar03Icon = registry.Calendar03Icon;
export const CalendarIcon = registry.CalendarIcon;
export const Call02Icon = registry.Call02Icon;
export const Camera01Icon = registry.Camera01Icon;
export const Cancel01Icon = registry.Cancel01Icon;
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
export const Clock01Icon = registry.Clock01Icon;
export const Clock04Icon = registry.Clock04Icon;
export const CloudAngledRainIcon = registry.CloudAngledRainIcon;
export const CloudAngledZapIcon = registry.CloudAngledZapIcon;
export const CloudFastWindIcon = registry.CloudFastWindIcon;
export const CloudIcon = registry.CloudIcon;
export const CloudLittleRainIcon = registry.CloudLittleRainIcon;
export const CloudSnowIcon = registry.CloudSnowIcon;
export const CodeIcon = registry.CodeIcon;
export const Comment01Icon = registry.Comment01Icon;
export const ComputerTerminal01Icon = registry.ComputerTerminal01Icon;
export const ConnectIcon = registry.ConnectIcon;
export const Contact01Icon = registry.Contact01Icon;
export const Copy01Icon = registry.Copy01Icon;
export const CpuIcon = registry.CpuIcon;
export const CreditCardIcon = registry.CreditCardIcon;
export const CustomerSupportIcon = registry.CustomerSupportIcon;
export const DashedLineCircleIcon = registry.DashedLineCircleIcon;
export const Delete01Icon = registry.Delete01Icon;
export const Delete02Icon = registry.Delete02Icon;
export const DiscordIcon = registry.DiscordIcon;
export const DocumentAttachmentIcon = registry.DocumentAttachmentIcon;
export const Download01Icon = registry.Download01Icon;
export const Download02Icon = registry.Download02Icon;
export const Download04Icon = registry.Download04Icon;
export const DropletIcon = registry.DropletIcon;
export const Edit02Icon = registry.Edit02Icon;
export const FastWindIcon = registry.FastWindIcon;
export const FavouriteIcon = registry.FavouriteIcon;
export const File01Icon = registry.File01Icon;
export const FileEmpty02Icon = registry.FileEmpty02Icon;
export const Flag02Icon = registry.Flag02Icon;
export const FlashIcon = registry.FlashIcon;
export const FlowCircleIcon = registry.FlowCircleIcon;
export const FlowIcon = registry.FlowIcon;
export const Flowchart01Icon = registry.Flowchart01Icon;
export const Folder02Icon = registry.Folder02Icon;
export const FolderFileStorageIcon = registry.FolderFileStorageIcon;
export const FolderIcon = registry.FolderIcon;
export const Globe02Icon = registry.Globe02Icon;
export const GlobeIcon = registry.GlobeIcon;
export const HelpCircleIcon = registry.HelpCircleIcon;
export const Image01Icon = registry.Image01Icon;
export const Image02Icon = registry.Image02Icon;
export const InformationCircleIcon = registry.InformationCircleIcon;
export const KeyboardIcon = registry.KeyboardIcon;
export const LayoutGridIcon = registry.LayoutGridIcon;
export const Link01Icon = registry.Link01Icon;
export const LinkBackwardIcon = registry.LinkBackwardIcon;
export const LinkIcon = registry.LinkIcon;
export const LinkSquare01Icon = registry.LinkSquare01Icon;
export const LinkSquare02Icon = registry.LinkSquare02Icon;
export const Loading03Icon = registry.Loading03Icon;
export const Location01Icon = registry.Location01Icon;
export const Logout01Icon = registry.Logout01Icon;
export const MagicWand01Icon = registry.MagicWand01Icon;
export const Mail01Icon = registry.Mail01Icon;
export const MailOpen01Icon = registry.MailOpen01Icon;
export const MailSend01Icon = registry.MailSend01Icon;
export const MapsIcon = registry.MapsIcon;
export const Menu01Icon = registry.Menu01Icon;
export const Message01Icon = registry.Message01Icon;
export const MessageIcon = registry.MessageIcon;
export const MessageMultiple01Icon = registry.MessageMultiple01Icon;
export const Moon02Icon = registry.Moon02Icon;
export const MoreVerticalIcon = registry.MoreVerticalIcon;
export const News01Icon = registry.News01Icon;
export const Notification01Icon = registry.Notification01Icon;
export const Notification02Icon = registry.Notification02Icon;
export const NotificationIcon = registry.NotificationIcon;
export const PackageOpenIcon = registry.PackageOpenIcon;
export const PencilEdit01Icon = registry.PencilEdit01Icon;
export const PencilEdit02Icon = registry.PencilEdit02Icon;
export const PieChart01Icon = registry.PieChart01Icon;
export const Pin02Icon = registry.Pin02Icon;
export const PlayIcon = registry.PlayIcon;
export const PlusSignIcon = registry.PlusSignIcon;
export const PuzzleIcon = registry.PuzzleIcon;
export const RepeatIcon = registry.RepeatIcon;
export const Search01Icon = registry.Search01Icon;
export const SentIcon = registry.SentIcon;
export const Settings01Icon = registry.Settings01Icon;
export const Settings02Icon = registry.Settings02Icon;
export const Share01Icon = registry.Share01Icon;
export const Share08Icon = registry.Share08Icon;
export const ShareIcon = registry.ShareIcon;
export const ShieldUserIcon = registry.ShieldUserIcon;
export const SlackIcon = registry.SlackIcon;
export const SourceCodeCircleIcon = registry.SourceCodeCircleIcon;
export const SquareArrowUpRight02Icon = registry.SquareArrowUpRight02Icon;
export const Sun03Icon = registry.Sun03Icon;
export const SunriseIcon = registry.SunriseIcon;
export const SunsetIcon = registry.SunsetIcon;
export const Tag01Icon = registry.Tag01Icon;
export const Target02Icon = registry.Target02Icon;
export const TaskDailyIcon = registry.TaskDailyIcon;
export const TelegramIcon = registry.TelegramIcon;
export const ThumbsDownIcon = registry.ThumbsDownIcon;
export const ThumbsUpIcon = registry.ThumbsUpIcon;
export const Tick01Icon = registry.Tick01Icon;
export const Tick02Icon = registry.Tick02Icon;
export const Timer02Icon = registry.Timer02Icon;
export const ToggleOffIcon = registry.ToggleOffIcon;
export const ToggleOnIcon = registry.ToggleOnIcon;
export const ToolsIcon = registry.ToolsIcon;
export const Tornado02Icon = registry.Tornado02Icon;
export const TranslationIcon = registry.TranslationIcon;
export const TwitterIcon = registry.TwitterIcon;
export const UploadCircle01Icon = registry.UploadCircle01Icon;
export const UserCircle02Icon = registry.UserCircle02Icon;
export const UserCircleIcon = registry.UserCircleIcon;
export const UserGroupIcon = registry.UserGroupIcon;
export const UserIcon = registry.UserIcon;
export const UserSearch01Icon = registry.UserSearch01Icon;
export const VisionIcon = registry.VisionIcon;
export const WhatsappIcon = registry.WhatsappIcon;
export const WorkflowCircle06Icon = registry.WorkflowCircle06Icon;
export const WorkflowSquare10Icon = registry.WorkflowSquare10Icon;
export const Wrench01Icon = registry.Wrench01Icon;
export const ZapIcon = registry.ZapIcon;
