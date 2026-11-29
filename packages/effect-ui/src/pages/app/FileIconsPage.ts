import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import type { FeatureGlyphPath } from "../marketing/featuresIcons";
import { FILE_ICON_GLYPHS } from "./fileIconGlyphs";

/**
 * `/file-icons`, ported 1:1 from `apps/web/src/app/[locale]/file-icons/page.tsx`,
 * `features/chat/components/files/FileTypeIcon.tsx` and `FilePreview.tsx`.
 *
 * The page is a dev prototype with no data source: the icon catalogue and the
 * sample chips are module constants, and the one interaction is removing a
 * chip. The removal is local state here too, so the page needs no query.
 *
 * `motion`'s idle variants are painted as their resting transform: the ghost
 * document sits at `translate(-17%, 3%) scale(0.92) rotate(-10deg)` behind the
 * coloured one at `rotate(9deg)`. Hover animation and the HeroUI tooltip that
 * reveals a truncated chip name are React-only and not ported; the truncated
 * label itself is, because it is what a resting chip shows.
 */

// ---------------------------------------------------------------------------
// Data
// ---------------------------------------------------------------------------

const FileTypeMetaSchema = Schema.Struct({
  ext: Schema.String,
  name: Schema.String,
  mime: Schema.String,
});

type FileTypeMeta = typeof FileTypeMetaSchema.Type;

const FILE_TYPES: readonly FileTypeMeta[] = [
  { ext: "pdf", name: "PDF", mime: "application/pdf" },
  { ext: "docx", name: "Word", mime: "wordprocessingml.document" },
  { ext: "doc", name: "Word legacy", mime: "application/msword" },
  { ext: "rtf", name: "Rich text", mime: "text/rtf" },
  { ext: "xlsx", name: "Excel", mime: "spreadsheetml.sheet" },
  { ext: "csv", name: "Spreadsheet", mime: "text/csv" },
  { ext: "pptx", name: "PowerPoint", mime: "presentationml.presentation" },
  { ext: "txt", name: "Plain text", mime: "text/plain" },
  { ext: "md", name: "Markdown", mime: "text/markdown" },
  { ext: "json", name: "JSON", mime: "application/json" },
  { ext: "epub", name: "E-book", mime: "application/epub+zip" },
  { ext: "odt", name: "OpenDocument text", mime: "opendocument.text" },
  { ext: "ods", name: "OpenDocument sheet", mime: "opendocument.spreadsheet" },
  { ext: "odp", name: "OpenDocument show", mime: "opendocument.presentation" },
  { ext: "png", name: "Image", mime: "image/png" },
  { ext: "jpg", name: "Image", mime: "image/jpeg" },
  { ext: "gif", name: "Image", mime: "image/gif" },
  { ext: "webp", name: "Image", mime: "image/webp" },
  { ext: "bmp", name: "Image", mime: "image/bmp" },
];

/** `SAMPLE_FILES` from the route, in order. */
const SAMPLE_FILES = [
  {
    id: "1",
    ext: "pdf",
    name: "annual-report.pdf",
    type: "application/pdf",
    size: 2_516_582,
  },
  {
    id: "2",
    ext: "xlsx",
    name: "quarterly-sales.xlsx",
    type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    size: 88_064,
  },
  {
    id: "3",
    ext: "pptx",
    name: "strategy-deck.pptx",
    type: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    size: 3_250_432,
  },
  {
    id: "4",
    ext: "md",
    name: "research-notes.md",
    type: "text/markdown",
    size: 12_288,
  },
  {
    id: "5",
    ext: "json",
    name: "config.json",
    type: "application/json",
    size: 4_096,
  },
  {
    id: "6",
    ext: "doc",
    name: "resume.doc",
    type: "application/msword",
    size: 65_536,
  },
  {
    id: "7",
    ext: "docx",
    name: "invoice.docx",
    type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    size: 38_912,
  },
  { id: "8", ext: "txt", name: "readme.txt", type: "text/plain", size: 6_144 },
  {
    id: "9",
    ext: "csv",
    name: "data-export.csv",
    type: "text/csv",
    size: 1_572_864,
  },
  {
    id: "10",
    ext: "rtf",
    name: "notes.rtf",
    type: "text/rtf",
    size: 22_528,
  },
  {
    id: "11",
    ext: "epub",
    name: "ebook.epub",
    type: "application/epub+zip",
    size: 860_160,
  },
  {
    id: "12",
    ext: "odt",
    name: "report.odt",
    type: "application/vnd.oasis.opendocument.text",
    size: 112_640,
  },
  {
    id: "13",
    ext: "ods",
    name: "budget.ods",
    type: "application/vnd.oasis.opendocument.spreadsheet",
    size: 59_392,
  },
  {
    id: "14",
    ext: "odp",
    name: "pitch.odp",
    type: "application/vnd.oasis.opendocument.presentation",
    size: 1_992_294,
  },
] as const;

type SampleFile = (typeof SAMPLE_FILES)[number];

/**
 * `FILE_TYPE_STYLES` from `fileTypeConfig.ts`: the gradient stops and the
 * glyph each extension overlays on its document.
 */
const FILE_TYPE_STYLES: Readonly<
  Record<
    string,
    { readonly from: string; readonly to: string; readonly glyph: string }
  >
> = {
  pdf: { from: "#FF6B5E", to: "#E6202D", glyph: "FileSearchIcon" },
  docx: { from: "#4DA6FF", to: "#007AFF", glyph: "FileEditIcon" },
  doc: { from: "#5C7CFF", to: "#3250E0", glyph: "File01Icon" },
  rtf: { from: "#3ED8F0", to: "#0E93B5", glyph: "AlignRightIcon" },
  xlsx: { from: "#52E07A", to: "#1FB653", glyph: "LayoutTable02Icon" },
  csv: { from: "#3FE0BF", to: "#12B896", glyph: "GridIcon" },
  pptx: { from: "#FFA94D", to: "#FF7A00", glyph: "PresentationBarChart01Icon" },
  txt: { from: "#B8C0CC", to: "#7C8694", glyph: "CursorTextIcon" },
  md: { from: "#7C8CFF", to: "#5856D6", glyph: "Note01Icon" },
  json: { from: "#FFDF5C", to: "#FFC200", glyph: "CodeIcon" },
  epub: { from: "#FF9A66", to: "#F4551F", glyph: "BookOpen01Icon" },
  odt: { from: "#5FA0F0", to: "#2A6BDC", glyph: "File02Icon" },
  ods: { from: "#58E081", to: "#1FAF54", glyph: "Chart02Icon" },
  odp: { from: "#FFC15E", to: "#FF7E1A", glyph: "Presentation02Icon" },
  png: { from: "#A67CFF", to: "#7D3AF0", glyph: "Image01Icon" },
  jpeg: { from: "#4FE0C4", to: "#12B794", glyph: "Image02Icon" },
  jpg: { from: "#4FE0C4", to: "#12B794", glyph: "Image02Icon" },
  gif: { from: "#FF6B9D", to: "#E8306B", glyph: "VideoIcon" },
  webp: { from: "#5FC6FF", to: "#0E9BE6", glyph: "Image03Icon" },
  bmp: { from: "#7CA4F0", to: "#3A63D0", glyph: "PaintBrush01Icon" },
  file: { from: "#B8C0CC", to: "#7C8694", glyph: "File01Icon" },
};

const FALLBACK_STYLE = FILE_TYPE_STYLES.file;

// ---------------------------------------------------------------------------
// Classes and geometry
// ---------------------------------------------------------------------------

const DOCUMENT_PATH = [
  "M176,109 C174.896,109 174,108.104 174,107 L174,103 L180,109 L176,109 L176,109 Z",
  "M174,101 L174,101.028 C173.872,101.028 160,101 160,101 C157.791,101 156,102.791 156,105 L156,129 C156,131.209 157.791,133 160,133 L178,133 C180.209,133 182,131.209 182,129 L182,111 L182,109 L174,101 L174,101 Z",
].join(" ");

const DOC_LEFT = 9.375;
const DOC_WIDTH = 81.25;

const ICON_ROOT = "group/filetype relative shrink-0";
const GHOST_LAYER = "pointer-events-none absolute inset-0";
const GHOST_SVG = "h-full w-full";
const DOC_LAYER = "absolute inset-0";
const DOC_SVG = "absolute inset-0 h-full w-full";
const DOC_CONTENT = "pointer-events-none absolute flex flex-col items-center";
const DOC_GLYPH_ROW = "flex flex-1 items-center justify-center";
const DOC_EXTENSION = "font-semibold uppercase tracking-wider text-white";

const PREVIEW_ROOT = "mb-2 flex w-full flex-col gap-2 rounded-t-xl px-3 py-2";
const PREVIEW_ROW = "flex w-full flex-wrap gap-2";

const CHIP_BASE = "group/filetype group relative flex";
const CHIP_PADDING = "max-w-[220px] min-w-[180px] p-2 pr-8";
const CHIP_ITEM =
  "items-center rounded-xl bg-zinc-700 transition-colors hover:bg-zinc-900";
const CHIP_ICON = "mr-2.5 flex shrink-0 items-center";
const CHIP_BODY = "flex min-w-0 flex-1 flex-col";
const CHIP_NAME = "truncate text-sm font-medium text-white";
const CHIP_META = "flex items-center";
const CHIP_SIZE = "text-xs text-zinc-400";

/** `button({ isIconOnly: true, size: "sm", variant: "faded" })` at rest. */
const REMOVE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none outline-solid outline-transparent select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-transform-colors-opacity motion-reduce:transition-none border-medium border-default bg-default-100 text-default-foreground px-0 !gap-0 absolute top-0 right-0 z-10 h-6 w-6 min-w-0 scale-90 rounded-full opacity-0 transition-opacity group-hover:opacity-100";

const CANCEL_ICON_PATH =
  "M17.293 5.29295C17.6835 4.90243 18.3165 4.90243 18.707 5.29295C19.0976 5.68348 19.0976 6.31649 18.707 6.70702L13.4131 12L18.7061 17.293L18.7754 17.3691C19.0954 17.7619 19.0721 18.341 18.7061 18.707C18.3399 19.0731 17.7609 19.0958 17.3682 18.7754L17.292 18.707L11.999 13.414L6.70802 18.706C6.3175 19.0966 5.68449 19.0965 5.29396 18.706C4.90344 18.3155 4.90344 17.6825 5.29396 17.292L10.585 12L5.29298 6.70799L5.22462 6.63182C4.90423 6.23907 4.92691 5.66007 5.29298 5.29393C5.65897 4.92794 6.23811 4.9046 6.63087 5.22459L6.70705 5.29393L11.999 10.5859L17.293 5.29295Z";

// ---------------------------------------------------------------------------
// Model and messages
// ---------------------------------------------------------------------------

const FileIconsModel = Schema.Struct({
  removed: Schema.Array(Schema.String),
});

export type FileIconsModel = typeof FileIconsModel.Type;

export const FileIconsMessage = UiSchema.TaggedEnum({
  RemovedFile: { id: Schema.String },
  NothingChanged: {},
});

type FileIconsH = H<typeof FileIconsMessage.Type>;

const FileIconsProps = Schema.Struct({});

export type FileIconsProps = typeof FileIconsProps.Type;

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const formatFileSize = (bytes: number): string => {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const index = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  const value = bytes / 1024 ** index;
  const formatted = value % 1 === 0 ? value.toFixed(0) : value.toFixed(1);
  return `${formatted} ${units[index]}`;
};

const glyph = <M>(h: H<M>, name: string, size: number) => {
  const paths: readonly FeatureGlyphPath[] =
    FILE_ICON_GLYPHS[name] ?? FILE_ICON_GLYPHS.File01Icon;

  return h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .children(
      paths.map((path, index) => {
        const element = h.path
          .key(String(index))
          .attr("d", path.d)
          .attr("fill", "currentColor");
        return path.fillRule === undefined
          ? element
          : element.attr("fill-rule", path.fillRule);
      }),
    );
};

/** `FileTypeIcon` at rest: ghost document behind the coloured one. */
const FileTypeIcon = <M>(
  h: H<M>,
  options: {
    readonly extension: string;
    readonly size: number;
    readonly idSuffix: string;
  },
) => {
  const { extension, size, idSuffix } = options;
  const style = FILE_TYPE_STYLES[extension.toLowerCase()] ?? FALLBACK_STYLE;
  const gradientId = `filetype-gradient-${idSuffix}`;
  const clipId = `filetype-clip-${idSuffix}`;
  const outlineGradientId = `filetype-outline-${idSuffix}`;
  const glyphSize = Math.round(size * 0.34);
  const fontSize = Math.max(7, Math.round(size * 0.15));

  return h.div
    .attr("role", "img")
    .attr("aria-label", `${extension.toUpperCase()} file`)
    .class(ICON_ROOT)
    .style({ width: `${size}px`, height: `${size}px` })
    .children(
      h.div
        .attr("aria-hidden", "true")
        .class(GHOST_LAYER)
        .style({
          opacity: "0.5",
          transform:
            "translateX(-17%) translateY(3%) scale(0.92) rotate(-10deg)",
        })
        .children(
          h.svg
            .attr("xmlns", "http://www.w3.org/2000/svg")
            .attr("class", GHOST_SVG)
            .attr("viewBox", "-3 0 32 32")
            .attr("aria-hidden", "true")
            .children(
              h.path
                .attr("d", DOCUMENT_PATH)
                .attr("fill", "#C7CDD6")
                .attr("fill-rule", "evenodd")
                .attr("transform", "translate(-156 -101)"),
            ),
        ),
      h.div
        .class(DOC_LAYER)
        .style({ transform: "rotate(9deg)" })
        .children(
          h.svg
            .attr("xmlns", "http://www.w3.org/2000/svg")
            .attr("class", DOC_SVG)
            .attr("viewBox", "-3 0 32 32")
            .children(
              h.defs.children(
                h.linearGradient
                  .attr("id", gradientId)
                  .attr("x1", "0")
                  .attr("y1", "0")
                  .attr("x2", "0")
                  .attr("y2", "1")
                  .children(
                    h.stop.attr("offset", "0").attr("stop-color", style.from),
                    h.stop.attr("offset", "1").attr("stop-color", style.to),
                  ),
                h.linearGradient
                  .attr("id", outlineGradientId)
                  .attr("x1", "0")
                  .attr("y1", "0")
                  .attr("x2", "0")
                  .attr("y2", "1")
                  .children(
                    h.stop.attr("offset", "0").attr("stop-color", style.to),
                    h.stop.attr("offset", "1").attr("stop-color", style.from),
                  ),
                h.clipPath
                  .attr("id", clipId)
                  .children(
                    h.path
                      .attr("d", DOCUMENT_PATH)
                      .attr("transform", "translate(-156 -101)"),
                  ),
              ),
              h.g
                .attr("clip-path", `url(#${clipId})`)
                .children(
                  h.path
                    .attr("d", DOCUMENT_PATH)
                    .attr("fill", `url(#${gradientId})`)
                    .attr("fill-rule", "evenodd")
                    .attr("transform", "translate(-156 -101)"),
                  h.path
                    .attr("d", DOCUMENT_PATH)
                    .attr("fill", "none")
                    .attr("stroke", `url(#${outlineGradientId})`)
                    .attr("stroke-width", "1.2")
                    .attr("transform", "translate(-156 -101)"),
                ),
            ),
          h.div
            .class(DOC_CONTENT)
            .style({
              left: `${DOC_LEFT}%`,
              width: `${DOC_WIDTH}%`,
              top: "0",
              height: "100%",
              padding: `${size * 0.12}px ${size * 0.01}px ${size * 0.16}px`,
            })
            .children(
              h.div
                .class(DOC_GLYPH_ROW)
                .children(glyph(h, style.glyph, glyphSize)),
              h.div
                .class(DOC_EXTENSION)
                .style({
                  fontSize: `${fontSize}px`,
                  lineHeight: "1",
                })
                .children(extension.toUpperCase()),
            ),
        ),
    );
};

const RemoveButton = (
  h: FileIconsH,
  file: SampleFile,
  press: (id: string) => typeof FileIconsMessage.Type,
) =>
  h.button
    .attr("type", "button")
    .attr("data-react-aria-pressable", "true")
    .attr("aria-label", `Remove ${file.name}`)
    .class(REMOVE_BUTTON)
    .on("click", press(file.id))
    .children(
      h.svg
        .attr("xmlns", "http://www.w3.org/2000/svg")
        .attr("width", "14")
        .attr("height", "14")
        .attr("viewBox", "0 0 24 24")
        .attr("fill", "currentColor")
        .attr("stroke", "none")
        .children(
          h.path.attr("d", CANCEL_ICON_PATH).attr("fill", "currentColor"),
        ),
    );

const FileChip = (
  h: FileIconsH,
  file: SampleFile,
  index: number,
  press: (id: string) => typeof FileIconsMessage.Type,
) => {
  const isTruncated = file.name.length > 18;

  return h.div
    .key(file.id)
    .class(`${CHIP_BASE} ${CHIP_ITEM} ${CHIP_PADDING}`)
    .children(
      RemoveButton(h, file, press),
      h.div.class(CHIP_ICON).children(
        FileTypeIcon(h, {
          extension: file.ext,
          size: 36,
          idSuffix: `chip-${index}`,
        }),
      ),
      h.div
        .class(CHIP_BODY)
        .children(
          h.p
            .class(CHIP_NAME)
            .children(
              isTruncated ? `${file.name.substring(0, 15)}...` : file.name,
            ),
          h.div
            .class(CHIP_META)
            .children(
              h.span.class(CHIP_SIZE).children(formatFileSize(file.size)),
            ),
        ),
    );
};

const FilePreview = (
  h: FileIconsH,
  files: readonly SampleFile[],
  press: (id: string) => typeof FileIconsMessage.Type,
) =>
  files.length === 0
    ? undefined
    : h.div
        .class(PREVIEW_ROOT)
        .children(
          h.div
            .class(PREVIEW_ROW)
            .children(
              files.map((file, index) => FileChip(h, file, index, press)),
            ),
        );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const FileIconsPageDef = Html.component({
  name: "FileIconsPrototypePage",
  props: FileIconsProps,
  model: FileIconsModel,
  message: FileIconsMessage,
});

export const FileIconsPageNoDeps = FileIconsPageDef.make({
  init: () => ({ removed: [] }),

  update: {
    RemovedFile: ($, { id }) => $.evolve({ removed: [...$.model.removed, id] }),
    NothingChanged: ($) => $.model,
  },

  view: (h, model) => {
    const files = SAMPLE_FILES.filter(
      (file) => !model.removed.includes(file.id),
    );
    const press = (id: string) => FileIconsMessage.RemovedFile({ id });

    return h.main
      .class("min-h-screen bg-zinc-900 px-10 py-12 text-zinc-100")
      .children(
        h.header
          .class("mb-12 max-w-3xl")
          .children(
            h.p
              .class(
                "mb-2 text-xs font-medium tracking-widest text-primary uppercase",
              )
              .children("Dev prototype"),
            h.h1
              .class("mb-2 text-3xl font-semibold tracking-tight text-white")
              .children("Composer file icons"),
            h.p
              .class("text-sm leading-relaxed text-zinc-400")
              .children(
                "macOS-style file icons for every upload-allowed format. The chips below are the real composer component: stacked gradient documents with a clean gaia-icon glyph, resolved from the backend allowlist.",
              ),
          ),
        h.section.class("mb-14").children(
          h.h2
            .class("mb-5 text-sm font-semibold tracking-wide text-zinc-300")
            .children("Full icon set"),
          h.div.class("flex flex-wrap gap-x-8 gap-y-9").children(
            FILE_TYPES.map((fileType) =>
              h.div
                .key(fileType.ext)
                .class("flex w-32 flex-col items-center gap-3")
                .children(
                  FileTypeIcon(h, {
                    extension: fileType.ext,
                    size: 96,
                    idSuffix: fileType.ext,
                  }),
                  h.div
                    .class("flex flex-col items-center gap-1")
                    .children(
                      h.span
                        .class("text-base font-semibold text-white")
                        .children(fileType.ext.toUpperCase()),
                      h.span
                        .class("text-sm text-zinc-400")
                        .children(fileType.mime),
                    ),
                ),
            ),
          ),
        ),
        h.section.children(
          h.h2
            .class("mb-5 text-sm font-semibold tracking-wide text-zinc-300")
            .children("In the composer file selection"),
          h.div
            .class("rounded-2xl border border-zinc-700/60 bg-zinc-800/60 p-4")
            .children(FilePreview(h, files, press)),
          h.p
            .class("mt-3 text-xs text-zinc-500")
            .children(
              "The real composer FilePreview component: icons resolve from MIME via the backend allowlist, size label is readable, and chips are removable.",
            ),
        ),
      );
  },
});

export const FileIconsPage = FileIconsPageNoDeps;
