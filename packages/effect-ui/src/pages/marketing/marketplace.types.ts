import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

export const ITEMS_PER_PAGE = 18;
export const ALL_CATEGORIES = "all";

const IntegrationTool = Schema.Struct({
  name: Schema.String,
  description: Schema.optional(Schema.NullOr(Schema.String)),
  destructive: Schema.optional(Schema.Boolean),
});

const IntegrationCreator = Schema.Struct({
  name: Schema.optional(Schema.NullOr(Schema.String)),
  picture: Schema.optional(Schema.NullOr(Schema.String)),
});

/** `CommunityIntegrationItem` from `@shared/api/generated`, plus the card's `source`. */
const CommunityIntegration = Schema.Struct({
  integrationId: Schema.String,
  slug: Schema.String,
  name: Schema.String,
  description: Schema.String,
  category: Schema.String,
  iconUrl: Schema.NullOr(Schema.String),
  cloneCount: Schema.Number,
  toolCount: Schema.Number,
  tools: Schema.Array(IntegrationTool),
  publishedAt: Schema.NullOr(Schema.String),
  creator: Schema.NullOr(IntegrationCreator),
  source: Schema.optional(Schema.Literals(["platform", "custom"])),
});

export type CommunityIntegration = typeof CommunityIntegration.Type;

export const CommunityListResponse = Schema.Struct({
  integrations: Schema.Array(CommunityIntegration),
  total: Schema.Number,
  has_more: Schema.Boolean,
});

/** One `HubPage<CommunityIntegration>` as the directory renders it. */
const DirectoryItem = Schema.Struct({
  slug: Schema.String,
  name: Schema.String,
});

export const DirectorySection = Schema.Struct({
  id: Schema.String,
  label: Schema.String,
  items: Schema.Array(DirectoryItem),
});

export const DirectorySectionSchema = DirectorySection;

const DirectoryPage = Schema.Struct({
  page: Schema.Number,
  sections: Schema.Array(DirectorySection),
});

export type DirectoryPage = typeof DirectoryPage.Type;

/** `INTEGRATION_CATEGORIES` from features/integrations/constants/categories.ts. */
export const MARKETPLACE_CATEGORIES: readonly { key: string; label: string }[] =
  [
    { key: "all", label: "All" },
    { key: "productivity", label: "Productivity" },
    { key: "communication", label: "Communication" },
    { key: "developer", label: "Developer" },
    { key: "analytics", label: "Analytics" },
    { key: "finance", label: "Finance" },
    { key: "ai-ml", label: "AI & ML" },
    { key: "education", label: "Education" },
    { key: "personal", label: "Personal" },
    { key: "capabilities", label: "Capabilities" },
    { key: "other", label: "Other" },
  ];

export const SORT_OPTIONS = [
  { key: "popular", label: "Most Popular" },
  { key: "recent", label: "Most Recent" },
  { key: "name", label: "Name (A-Z)" },
] as const;

export const MarketplaceProps = Schema.Struct({
  /** `getNativeIntegrations()`: already platform-only, priority-sorted. */
  native: Schema.Array(CommunityIntegration),
  /** `directoryPages[0]`, or null when the catalogue is empty. */
  directory: Schema.NullOr(DirectoryPage),
  directoryTotalPages: Schema.Number,
  /** `?search=` / `?category=`, which React reads with useSearchParams. */
  initialSearch: Schema.String,
  initialCategory: Schema.String,
});

export type MarketplaceProps = typeof MarketplaceProps.Type;

export const MarketplaceModel = Schema.Struct({
  search: Schema.String,
  category: Schema.String,
  sort: Schema.Literals(["popular", "recent", "name"]),
  page: Schema.Number,
  /** Cards whose `iconUrl` failed to load; React keeps the same per-card flag. */
  brokenIcons: Schema.Array(Schema.String),
});

export type MarketplaceModel = typeof MarketplaceModel.Type;

export const MarketplaceMessage = UiSchema.TaggedEnum({
  UpdatedSearchQuery: { query: Schema.String },
  PressedCategory: { category: Schema.String },
  SelectedSort: { sort: Schema.Literals(["popular", "recent", "name"]) },
  PressedPage: { page: Schema.Number },
  FailedIcon: { id: Schema.String },
});

export type MarketplaceH = H<typeof MarketplaceMessage.Type>;
