import type {
  EventCreateRequest,
  MemoryDataCard,
  TimelineToolCard,
  ToolDataEntry,
} from "../api/generated";
import type {
  CalendarDeleteOptions,
  CalendarEditOptions,
  CodeData,
  DeepResearchResults,
  GoogleDocsData,
} from "../chat/types";

/** One memory tool call's card: an add, search, update, forget, journal or document action. */
export type MemoryData = MemoryDataCard["data"];

/** An event the create tool drafted; creation now goes through approvals, but stored chats still hold these. */
export type CalendarOptions = EventCreateRequest & {
  calendar_name?: string;
  background_color?: string;
};

/** What a renderer receives for each tool the API publishes: its timeline card's data. */
type PublishedToolDataMap = {
  [Card in TimelineToolCard as Card["tool_name"]]: Card["data"];
};

/** Cards no backend produces any more but stored history still holds; their hand types stay. */
interface UnpublishedToolDataMap {
  calendar_options: CalendarOptions[];
  calendar_delete_options: CalendarDeleteOptions[];
  calendar_edit_options: CalendarEditOptions[];
  deep_research_results: DeepResearchResults;
  code_data: CodeData;
  google_docs_data: GoogleDocsData;
}

export type ToolDataMap = PublishedToolDataMap & UnpublishedToolDataMap;
export type RenderedToolName = keyof ToolDataMap;

/** What one tool call carries, before the timeline groups it: its tool-data entry's data. */
export type ToolPayloadMap = {
  [Entry in ToolDataEntry as Entry["tool_name"]]: Entry["data"];
} & UnpublishedToolDataMap;
