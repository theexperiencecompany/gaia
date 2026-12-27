"use client";

import {
  Avatar,
  Chip,
  type Selection,
  Spinner,
  Table,
  Tooltip,
} from "@heroui/react";
import {
  CheckmarkCircle02Icon,
  Globe02Icon,
  PauseIcon,
  PlayIcon,
  StarIcon,
} from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { useCallback, useDeferredValue, useMemo } from "react";
import { tableVariants } from "@/components/shared/controlVariants";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { VoiceOption } from "@/features/settings/api/voiceApi";
import { GenderIcon } from "@/features/settings/components/VoiceFilters";
import { useVoicePreview } from "@/features/settings/hooks/useVoicePreview";
import {
  useSelectVoice,
  useStarVoice,
  useVoices,
} from "@/features/settings/hooks/useVoiceSettings";
import {
  ALL_FILTER,
  flagUrl,
} from "@/features/settings/utils/voiceFiltersData";

interface VoiceTableProps {
  /** Substring filter on name/description (deferred so typing stays smooth). */
  search?: string;
  /** Gender value to filter on, or {@link ALL_FILTER} for no filter. */
  genderFilter?: string;
  /** Accent/country value to filter on, or {@link ALL_FILTER} for no filter. */
  countryFilter?: string;
}

type VoiceRow = VoiceOption & { isSelected: boolean; isPlaying: boolean };

interface Column {
  key: string;
  label: string;
  align?: "end";
}

const COLUMNS: Column[] = [
  { key: "voice", label: "Voice" },
  { key: "gender", label: "Gender" },
  { key: "language", label: "Language" },
  { key: "country", label: "Country" },
  { key: "preview", label: "Preview", align: "end" },
];

interface VoiceCellProps {
  voice: VoiceRow;
  columnKey: string;
  onToggleStar: (voice: VoiceRow) => void;
  onTogglePreview: (voice: VoiceRow) => void;
}

/** One cell of the voice table, by column. */
function VoiceCell({
  voice,
  columnKey,
  onToggleStar,
  onTogglePreview,
}: Readonly<VoiceCellProps>) {
  switch (columnKey) {
    case "voice":
      return (
        <div className="flex min-w-0 items-center gap-2">
          {/* Star toggle — propagation stopped so starring never doubles
                as selecting the row. */}
          <div // NOSONAR S6848: propagation guard around the interactive Button below, not a control itself
            onClick={(e) => e.stopPropagation()}
            onPointerDown={(e) => e.stopPropagation()}
            onPointerUp={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.stopPropagation()}
          >
            <GaiaButton
              isIconOnly
              size="sm"
              variant="ghost"
              aria-label={
                voice.starred ? `Unstar ${voice.name}` : `Star ${voice.name}`
              }
              tone={voice.starred ? "warning" : "ghost"}
              hoverTone={voice.starred ? "none" : "body"}
              onPress={() => onToggleStar(voice)}
            >
              <StarIcon className="h-4 w-4" />
            </GaiaButton>
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <p className="truncate text-sm text-ink-strong">{voice.name}</p>
              {voice.isSelected && (
                <CheckmarkCircle02Icon className="h-4 w-4 shrink-0 text-accent" />
              )}
            </div>
            <p className="mt-0.5 truncate text-xs text-ink-faint">
              {voice.description}
            </p>
          </div>
        </div>
      );
    case "gender":
      return (
        <div className="flex items-center gap-1.5">
          <GenderIcon gender={voice.gender} />
          <span className="text-sm text-ink-muted">{voice.gender}</span>
        </div>
      );
    case "language":
      return (
        <div className="flex items-center gap-1.5">
          <span className="text-sm text-ink-muted">{voice.language}</span>
          {voice.languages.length > 1 && (
            <Tooltip>
              <Tooltip.Trigger>
                <Chip
                  size="sm"
                  variant="secondary"
                  className={toneVariants({
                    tone: "muted",
                    className: "cursor-default",
                  })}
                >
                  +{voice.languages.length - 1}
                </Chip>
              </Tooltip.Trigger>
              <Tooltip.Content>
                <div className="max-w-56 px-1 py-1.5 text-xs">
                  {voice.languages.join(", ")}
                </div>
              </Tooltip.Content>
            </Tooltip>
          )}
        </div>
      );
    case "country":
      return (
        <div className="flex items-center gap-2">
          {voice.country_code ? (
            <Avatar className="h-5 w-5 shrink-0">
              <Avatar.Image
                src={flagUrl(voice.country_code)}
                alt={`${voice.accent} flag`}
              />
              <Avatar.Fallback />
            </Avatar>
          ) : (
            <Globe02Icon className="h-5 w-5 shrink-0 text-ink-faint" />
          )}
          <span className="text-sm text-ink-muted">{voice.accent}</span>
        </div>
      );
    case "preview": {
      const PreviewIcon = voice.isPlaying ? PauseIcon : PlayIcon;
      return (
        // Stop pointer events here so playing a sample never doubles as
        // selecting the row.
        <div // NOSONAR S6848: propagation guard around the interactive Button below, not a control itself
          className="flex justify-end"
          onClick={(e) => e.stopPropagation()}
          onPointerDown={(e) => e.stopPropagation()}
          onPointerUp={(e) => e.stopPropagation()}
          onKeyDown={(e) => e.stopPropagation()}
        >
          <GaiaButton
            isIconOnly
            size="sm"
            variant="default-soft"
            aria-label={
              voice.isPlaying
                ? `Pause ${voice.name} preview`
                : `Play ${voice.name} preview`
            }
            isDisabled={!voice.preview_url}
            tone={voice.isPlaying ? "accent" : "default"}
            onPress={() => onTogglePreview(voice)}
          >
            <PreviewIcon className="h-4 w-4" />
          </GaiaButton>
        </div>
      );
    }
    default:
      return null;
  }
}

/** The voices to choose from. It owns its data, choice, stars and samples; the page only supplies the filters. */
export function VoiceTable({
  search = "",
  genderFilter = ALL_FILTER,
  countryFilter = ALL_FILTER,
}: Readonly<VoiceTableProps>) {
  const { data, isLoading } = useVoices();
  const selectVoice = useSelectVoice();
  const starVoice = useStarVoice();
  const { playingVoiceId, playPreview, togglePreview } = useVoicePreview();
  const toggleStar = useCallback(
    (voice: VoiceRow) =>
      starVoice.mutate({ voiceId: voice.voice_id, starred: !voice.starred }),
    [starVoice],
  );
  // Typing stays instant; the (cheap but table-rebuilding) filter pass runs
  // at deferred priority so fast keystrokes never jank the input.
  const deferredSearch = useDeferredValue(search);

  const selectedKeys = useMemo(
    () =>
      data?.selected_voice_id
        ? new Set([data.selected_voice_id])
        : new Set<string>(),
    [data?.selected_voice_id],
  );

  // Selection and playback are baked into the items so the table's cached
  // row nodes rebuild the instant either changes (optimistic select included)
  // — reading them from closure state would lag until the next refetch.
  const rows = useMemo<VoiceRow[]>(() => {
    const query = deferredSearch.trim().toLowerCase();
    const rows: VoiceRow[] = [];
    for (const voice of data?.voices ?? []) {
      if (genderFilter !== ALL_FILTER && voice.gender !== genderFilter) {
        continue;
      }
      if (countryFilter !== ALL_FILTER && voice.accent !== countryFilter) {
        continue;
      }
      if (
        query &&
        !voice.name.toLowerCase().includes(query) &&
        !voice.description.toLowerCase().includes(query)
      ) {
        continue;
      }
      rows.push({
        ...voice,
        isSelected: voice.voice_id === data?.selected_voice_id,
        isPlaying: voice.voice_id === playingVoiceId,
      });
    }
    // Starred first (the backend already orders this way; re-sorting here
    // makes optimistic star toggles float instantly).
    return rows.sort((a, b) => Number(b.starred) - Number(a.starred));
  }, [
    data?.voices,
    data?.selected_voice_id,
    playingVoiceId,
    deferredSearch,
    genderFilter,
    countryFilter,
  ]);

  const handleSelectionChange = useCallback(
    (keys: Selection) => {
      if (keys === "all") return;
      const voiceId = Array.from(keys)[0];
      if (typeof voiceId === "string" && voiceId !== data?.selected_voice_id) {
        selectVoice.mutate(voiceId);
        // Hearing the choice confirms it — selecting also plays the sample.
        const voice = data?.voices.find((v) => v.voice_id === voiceId);
        if (voice) playPreview(voice);
      }
    },
    [data?.selected_voice_id, data?.voices, selectVoice, playPreview],
  );

  return (
    <Table className={tableVariants()}>
      <Table.Content
        aria-label="Available voices"
        selectionMode="single"
        disallowEmptySelection
        selectedKeys={selectedKeys}
        onSelectionChange={handleSelectionChange}
      >
        <Table.Header columns={COLUMNS}>
          {(column) => (
            <Table.Column
              key={column.key}
              id={column.key}
              isRowHeader={column.key === "voice"}
              className={column.align === "end" ? "text-right" : undefined}
            >
              {column.label}
            </Table.Column>
          )}
        </Table.Header>
        <Table.Body
          items={rows}
          dependencies={[isLoading]}
          renderEmptyState={() =>
            isLoading ? (
              <Spinner size="sm" aria-label="Loading voices" />
            ) : (
              <EmptyState
                size="card"
                title="No voices match your filters"
                description="Try another language or country."
              />
            )
          }
        >
          {(voice) => (
            <Table.Row
              key={voice.voice_id}
              id={voice.voice_id}
              textValue={voice.name}
              columns={COLUMNS}
            >
              {(column) => (
                <Table.Cell>
                  <VoiceCell
                    voice={voice}
                    columnKey={column.key}
                    onToggleStar={toggleStar}
                    onTogglePreview={togglePreview}
                  />
                </Table.Cell>
              )}
            </Table.Row>
          )}
        </Table.Body>
      </Table.Content>
    </Table>
  );
}
