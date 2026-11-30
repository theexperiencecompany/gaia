import { Command, Component, Query, UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  BUTTON_DISABLED,
  BUTTON_ICON_SM,
  INPUT_BASE_CLASS,
  INPUT_CLASS,
  INPUT_INNER_WRAPPER_CLASS,
  INPUT_MAIN_WRAPPER_CLASS,
  INPUT_WRAPPER_CLASS,
} from "./SettingsControls";
import { SettingsShell } from "./SettingsLayout";

/**
 * `/settings/voice`, ported 1:1 from
 * `apps/web/src/features/settings/components/VoiceSettings.tsx`,
 * `VoiceFilters.tsx`, `VoiceTable.tsx`, `hooks/useVoiceSettings.ts`,
 * `hooks/useVoicePreview.ts`, `api/voiceApi.ts` and
 * `utils/voiceFiltersData.ts`.
 *
 * Parity notes:
 *
 * - The page keeps `VoiceSettings`' own `mx-auto w-full max-w-5xl space-y-6`
 *   container inside `SettingsShell`, because the section is wider than
 *   `SettingsPage`'s `max-w-2xl`.
 * - The table is HeroUI's `Table` DOM and resolved classes: `shadow-small
 *   bg-content1 rounded-large p-4` wrapper, header, row, and cell slots. The
 *   only rewrite is the row-hover selector HeroUI drives from JavaScript:
 *   `group-data-[hover=true]/tr:` → `group-hover/tr:`.
 * - The gender and country filters are HeroUI's `Autocomplete` trigger with a
 *   transparent native `<select>` over it, the same technique the settings
 *   inputs use. The closed trigger is identical; the browser's picker replaces
 *   the popover.
 * - Select and star are optimistic in React. The Model keeps the chosen voice
 *   and the flipped stars, so both paint before the PUT answers; the view
 *   sorts on the effective star value, as React re-sorts the patched row.
 *   A failed PUT drops only that override, as React restores only that flag.
 * - Preview uses the same single detached `Audio` element as
 *   `useVoicePreview`. `PlayVoice` stays pending until `ended` (or a failed
 *   play), so the icon flips back exactly when React's `ended` listener fires.
 * - Not ported (React-only surface): the toasts, the clear-search button's
 *   hover-only affordance, the language tooltip, and the opened Autocomplete
 *   list (the native select supplies the choices).
 */

const ALL_FILTER = "all";

/** `flagUrl` from `utils/voiceFiltersData.ts`. */
const flagUrl = (countryCode: string) =>
  `https://flagcdn.com/w80/${countryCode.toLowerCase()}.png`;

export const VoiceOption = Schema.Struct({
  accent: Schema.String,
  country_code: Schema.String,
  description: Schema.String,
  gender: Schema.String,
  language: Schema.String,
  languages: Schema.Array(Schema.String),
  name: Schema.String,
  preview_url: Schema.NullOr(Schema.String),
  starred: Schema.Boolean,
  voice_id: Schema.String,
});

export type VoiceOption = typeof VoiceOption.Type;

export const VoiceList = Schema.Struct({
  selected_voice_id: Schema.NullOr(Schema.String),
  voices: Schema.Array(VoiceOption),
});

export type VoiceList = typeof VoiceList.Type;

export const SettingsVoiceModel = Schema.Struct({
  search: Schema.String,
  genderFilter: Schema.String,
  countryFilter: Schema.String,
  playingVoiceId: Schema.NullOr(Schema.String),
  /** The chosen voice while its PUT runs, before the refetched list agrees. */
  selectedOverride: Schema.NullOr(Schema.String),
  /** The flipped star value per voice while its PUT runs. */
  starOverrides: Schema.Record(Schema.String, Schema.Boolean),
});

export type SettingsVoiceModel = typeof SettingsVoiceModel.Type;

export const SettingsVoiceMessage = UiSchema.TaggedEnum({
  ChangedSearch: { search: Schema.String },
  ChangedGender: { gender: Schema.String },
  ChangedCountry: { country: Schema.String },
  PressedRow: { voiceId: Schema.String },
  SelectedVoice: { voiceId: Schema.String },
  FailedSelectVoice: { voiceId: Schema.String, message: Schema.String },
  ToggledStar: { voiceId: Schema.String, starred: Schema.Boolean },
  SavedStar: { voiceId: Schema.String, starred: Schema.Boolean },
  FailedSaveStar: { voiceId: Schema.String, message: Schema.String },
  PressedPreview: { voiceId: Schema.String, url: Schema.String },
  PressedPause: { voiceId: Schema.String },
  PreviewEnded: { voiceId: Schema.String },
  PreviewPaused: { voiceId: Schema.String },
});

type SettingsVoiceH = H<typeof SettingsVoiceMessage.Type>;

export class GetVoices extends Query.Service<GetVoices>()(
  "Settings/GetVoices",
  {
    success: VoiceList,
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/voice/voices", { method: "GET" }, VoiceList);
    }),
  );
}

export class SelectVoice extends Command.Service<SelectVoice>()(
  "Settings/SelectVoice",
  {
    args: { voiceId: Schema.String },
    success: SettingsVoiceMessage,
    invalidates: () => [GetVoices],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ voiceId }) =>
        api
          .request(
            "/voice/voices/selected",
            { method: "PUT", body: JSON.stringify({ voice_id: voiceId }) },
            Schema.Struct({ selected_voice_id: Schema.NullOr(Schema.String) }),
          )
          .pipe(
            Effect.match({
              onSuccess: () => SettingsVoiceMessage.SelectedVoice({ voiceId }),
              onFailure: (error: ApiError) =>
                SettingsVoiceMessage.FailedSelectVoice({
                  voiceId,
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

export class StarVoice extends Command.Service<StarVoice>()(
  "Settings/StarVoice",
  {
    args: { voiceId: Schema.String, starred: Schema.Boolean },
    success: SettingsVoiceMessage,
    invalidates: () => [GetVoices],
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ voiceId, starred }) =>
        api
          .request(
            `/voice/voices/${encodeURIComponent(voiceId)}/star`,
            { method: "PUT", body: JSON.stringify({ starred }) },
            Schema.Struct({}),
          )
          .pipe(
            Effect.match({
              onSuccess: () =>
                SettingsVoiceMessage.SavedStar({ voiceId, starred }),
              onFailure: (error: ApiError) =>
                SettingsVoiceMessage.FailedSaveStar({
                  voiceId,
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

/** `useVoicePreview`'s one shared, detached `<audio>`. */
let previewAudio: HTMLAudioElement | null = null;

const audioElement = (): HTMLAudioElement | null => {
  if (previewAudio === null && typeof Audio !== "undefined") {
    previewAudio = new Audio();
  }
  return previewAudio;
};

export class PlayVoice extends Command.Service<PlayVoice>()(
  "Settings/PlayVoice",
  {
    args: { voiceId: Schema.String, url: Schema.String },
    success: SettingsVoiceMessage,
    // Switching samples cancels the previous wait, as swapping the source
    // interrupts the sound.
    mode: "switch",
  },
) {
  static readonly layer = this.toLayer(({ voiceId, url }) => {
    const audio = audioElement();
    if (audio === null) {
      return Effect.succeed(SettingsVoiceMessage.PreviewEnded({ voiceId }));
    }

    return Effect.sync(() => {
      audio.src = url;
    }).pipe(
      Effect.flatMap(() =>
        Effect.promise(
          () =>
            new Promise<typeof SettingsVoiceMessage.Type>((resolve) => {
              const finish = () => {
                audio.onended = null;
                audio.onerror = null;
                resolve(SettingsVoiceMessage.PreviewEnded({ voiceId }));
              };
              audio.onended = finish;
              audio.onerror = finish;
              void audio.play().catch(finish);
            }),
        ),
      ),
    );
  });
}

export class PauseVoice extends Command.Service<PauseVoice>()(
  "Settings/PauseVoice",
  {
    args: { voiceId: Schema.String },
    success: SettingsVoiceMessage,
  },
) {
  static readonly layer = this.toLayer(({ voiceId }) =>
    Effect.sync(() => {
      previewAudio?.pause();
      return SettingsVoiceMessage.PreviewPaused({ voiceId });
    }),
  );
}

// ---------------------------------------------------------------------------
// Icons from @theexperiencecompany/gaia-icons (solid-rounded).
// ---------------------------------------------------------------------------

const svg = (
  h: SettingsVoiceH,
  className: string,
  paths: readonly string[],
  width = "24",
  height = "24",
) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", width)
    .attr("height", height)
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(paths.map((d) => h.path.key(d).attr("d", d)));

const STAR_PATH =
  "M11.9961 1.25C13.0454 1.25 13.8719 2.04253 14.3995 3.11191L16.1616 6.66516C16.215 6.77513 16.3417 6.92998 16.5321 7.07164C16.7223 7.21315 16.9086 7.29121 17.0311 7.3118L20.2207 7.84613C21.3729 8.03973 22.3386 8.60449 22.6521 9.5879C22.9653 10.5705 22.5064 11.5916 21.6778 12.4216L21.677 12.4225L19.1991 14.9209C19.1009 15.0199 18.9909 15.2064 18.9219 15.4494C18.8534 15.6908 18.8473 15.9107 18.8784 16.0527L18.8788 16.0547L19.5877 19.1454C19.8818 20.4317 19.7843 21.7073 18.8771 22.3742C17.9667 23.0433 16.7227 22.7467 15.5925 22.0736L12.6026 20.289C12.477 20.214 12.2614 20.1532 12.0011 20.1532C11.7427 20.1532 11.5226 20.2132 11.3888 20.291L11.3869 20.2921L8.40288 22.0732C7.27405 22.7487 6.03154 23.04 5.12111 22.3702C4.21449 21.7032 4.11214 20.43 4.40711 19.1447L5.1159 16.0547L5.11633 16.0527C5.14741 15.9107 5.14133 15.6908 5.0728 15.4494C5.0038 15.2064 4.89379 15.0199 4.79558 14.9209L2.31585 12.4206C1.49265 11.5906 1.03521 10.5704 1.34595 9.58925C1.65759 8.60525 2.62143 8.0398 3.77433 7.84606L6.96132 7.31219L6.96233 7.31202C7.07917 7.29175 7.2627 7.21456 7.45248 7.07268C7.64261 6.93054 7.76959 6.77535 7.82312 6.66516L7.82582 6.65967L9.58562 3.11097L9.58632 3.10957C10.119 2.04108 10.948 1.25 11.9961 1.25Z";

const PLAY_PATH =
  "M13.9405 6.337C15.5735 7.26468 16.8567 7.99369 17.7709 8.66148C18.6913 9.33386 19.3721 10.0366 19.6159 10.9632C19.7947 11.6426 19.7947 12.3574 19.6159 13.0368C19.3721 13.9634 18.6913 14.6661 17.7709 15.3385C16.8567 16.0063 15.5735 16.7353 13.9406 17.663L13.9406 17.663C12.3632 18.5591 11.033 19.3148 10.0232 19.7444C9.0053 20.1773 8.07729 20.3968 7.17536 20.1412C6.51252 19.9533 5.90941 19.5968 5.42356 19.1066C4.76419 18.4414 4.49951 17.5219 4.37429 16.4154C4.24998 15.3169 4.24999 13.879 4.25 12.0501V12.0501V11.9499V11.9499C4.24999 10.121 4.24998 8.68309 4.37429 7.58464C4.49951 6.4781 4.76419 5.55861 5.42356 4.89335C5.90941 4.40317 6.51252 4.04666 7.17536 3.85883C8.07729 3.60325 9.0053 3.82269 10.0232 4.25565C11.033 4.68516 12.3632 5.44084 13.9405 6.337Z";

const PAUSE_PATHS = [
  "M16.9506 3.25L17 3.25L17.0494 3.25H17.0494C17.7143 3.24996 18.2871 3.24993 18.7458 3.31161C19.2375 3.37771 19.7087 3.52677 20.091 3.90901C20.4732 4.29126 20.6223 4.76252 20.6884 5.25416C20.7501 5.71291 20.75 6.28577 20.75 6.95064V17.0494C20.75 17.7142 20.7501 18.2871 20.6884 18.7458C20.6223 19.2375 20.4732 19.7087 20.091 20.091C19.7087 20.4732 19.2375 20.6223 18.7458 20.6884C18.2871 20.7501 17.7142 20.75 17.0494 20.75H16.9506C16.2858 20.75 15.7129 20.7501 15.2542 20.6884C14.7625 20.6223 14.2913 20.4732 13.909 20.091C13.5268 19.7087 13.3777 19.2375 13.3116 18.7458C13.2499 18.2871 13.25 17.7143 13.25 17.0494V17.0494V6.95063V6.95058C13.25 6.28574 13.2499 5.71289 13.3116 5.25416C13.3777 4.76252 13.5268 4.29126 13.909 3.90901C14.2913 3.52677 14.7625 3.37771 15.2542 3.31161C15.7129 3.24993 16.2857 3.24996 16.9506 3.25H16.9506Z",
  "M6.95074 3.25L7.00011 3.25L7.04948 3.25H7.04954C7.71438 3.24996 8.28722 3.24993 8.74595 3.31161C9.23759 3.37771 9.70885 3.52677 10.0911 3.90901C10.4733 4.29126 10.6224 4.76252 10.6885 5.25416C10.7502 5.71291 10.7501 6.28577 10.7501 6.95064V17.0494C10.7501 17.7142 10.7502 18.2871 10.6885 18.7458C10.6224 19.2375 10.4733 19.7087 10.0911 20.091C9.70885 20.4732 9.23759 20.6223 8.74595 20.6884C8.28721 20.7501 7.71435 20.75 7.04948 20.75H6.95074C6.28587 20.75 5.71301 20.7501 5.25427 20.6884C4.76263 20.6223 4.29137 20.4732 3.90912 20.091C3.52687 19.7087 3.37781 19.2375 3.31172 18.7458C3.25004 18.2871 3.25007 17.7143 3.25011 17.0494V17.0494V6.95063V6.95058C3.25007 6.28574 3.25004 5.71289 3.31172 5.25416C3.37781 4.76252 3.52687 4.29126 3.90912 3.90901C4.29137 3.52677 4.76263 3.37771 5.25427 3.31161C5.713 3.24993 6.28584 3.24996 6.95068 3.25H6.95074Z",
];

const CHECK_PATH =
  "M1.25 12C1.25 17.9371 6.06294 22.75 12 22.75C17.9371 22.75 22.75 17.9371 22.75 12C22.75 6.06294 17.9371 1.25 12 1.25C6.06294 1.25 1.25 6.06294 1.25 12ZM16.6757 8.26285C17.0828 8.63604 17.1103 9.26861 16.7372 9.67573L11.2372 15.6757C11.0528 15.8768 10.7944 15.9938 10.5217 15.9998C10.249 16.0057 9.98576 15.9 9.79289 15.7071L7.29289 13.2071C6.90237 12.8166 6.90237 12.1834 7.29289 11.7929C7.68342 11.4024 8.31658 11.4024 8.70711 11.7929L10.4686 13.5544L15.2628 8.32428C15.636 7.91716 16.2686 7.88966 16.6757 8.26285Z";

const GLOBE_PATH =
  "M7.25 12.0005C7.25 12.7785 7.29495 13.5292 7.37546 14.25H1.48584C1.33131 13.5244 1.25 12.7717 1.25 12C1.25 11.2283 1.33131 10.4756 1.48584 9.75H7.37557C7.29499 10.4711 7.25 11.2222 7.25 12.0005ZM7.59963 8.25H1.92217C3.22631 4.74665 6.30496 2.10696 10.0655 1.4236C9.89663 1.76684 9.72044 2.13904 9.54221 2.51556L9.54185 2.51632L9.5415 2.51708C9.46884 2.67058 9.39584 2.8248 9.32285 2.97806C8.65771 4.37486 7.99095 6.15965 7.59963 8.25ZM9.1278 8.25H14.8722C14.5038 6.42901 13.9141 4.86448 13.3229 3.62296C13.234 3.43638 13.1452 3.24777 13.0572 3.06086C12.7332 2.37286 12.42 1.70777 12.1557 1.2511C12.1039 1.25037 12.052 1.25 12 1.25C11.948 1.25 11.8961 1.25037 11.8443 1.2511C11.58 1.70774 11.2668 2.37277 10.9429 3.06071L10.9428 3.06081L10.9428 3.06085C10.8548 3.24777 10.766 3.43638 10.6771 3.62296C10.0859 4.86448 9.49621 6.42901 9.1278 8.25ZM15.1143 9.75H8.88569C8.79889 10.4689 8.75 11.2202 8.75 12.0005C8.75 12.7805 8.79884 13.5314 8.88557 14.25H15.1144C15.2012 13.5314 15.25 12.7805 15.25 12.0005C15.25 11.2202 15.2011 10.4689 15.1143 9.75ZM16.4004 8.25C16.0091 6.15965 15.3423 4.37486 14.6771 2.97806C14.604 2.82454 14.5309 2.67007 14.4581 2.51632L14.4578 2.51556C14.2796 2.13904 14.1034 1.76684 13.9345 1.4236C17.695 2.10696 20.7737 4.74665 22.0778 8.25H16.4004ZM22.5142 9.75H16.6244C16.705 10.4711 16.75 11.2222 16.75 12.0005C16.75 12.7785 16.7051 13.5292 16.6245 14.25H22.5142C22.6687 13.5244 22.75 12.7717 22.75 12C22.75 11.2283 22.6687 10.4756 22.5142 9.75ZM10.6771 20.3781C10.0858 19.1363 9.49599 17.5714 9.12759 15.75H14.8724C14.504 17.5714 13.9142 19.1363 13.3229 20.3781C13.235 20.5626 13.1471 20.7492 13.06 20.9341C12.735 21.624 12.4208 22.2911 12.1557 22.7489C12.1039 22.7496 12.052 22.75 12 22.75C11.948 22.75 11.8961 22.7496 11.8443 22.7489C11.5792 22.2911 11.265 21.624 10.94 20.9341L10.9399 20.9338L10.9395 20.9329C10.8525 20.7484 10.7649 20.5623 10.6771 20.3781ZM16.4006 15.75H22.0778C20.7737 19.2533 17.6952 21.8929 13.9348 22.5764C14.1047 22.2312 14.282 21.8567 14.4613 21.4779C14.533 21.3264 14.6051 21.1742 14.6771 21.023C15.3424 19.6259 16.0093 17.8408 16.4006 15.75ZM1.92217 15.75H7.59944C7.99073 17.8408 8.6576 19.6259 9.32285 21.023C9.39489 21.1742 9.46694 21.3264 9.53866 21.4779C9.718 21.8567 9.89531 22.2312 10.0652 22.5764C6.30481 21.8929 3.22627 19.2533 1.92217 15.75Z";

const SEARCH_PATH =
  "M11 2C6.02944 2 2 6.02944 2 11C2 15.9706 6.02944 20 11 20C13.125 20 15.078 19.2635 16.6177 18.0319L20.2929 21.7071C20.6834 22.0976 21.3166 22.0976 21.7071 21.7071C22.0976 21.3166 22.0976 20.6834 21.7071 20.2929L18.0319 16.6177C19.2635 15.078 20 13.125 20 11C20 6.02944 15.9706 2 11 2ZM4 11C4 7.13401 7.13401 4 11 4C14.866 4 18 7.13401 18 11C18 14.866 14.866 18 11 18C7.13401 18 4 14.866 4 11Z";

const FEMALE_PATHS = [
  "M7.05025 3.05025C9.78392 0.316582 14.2161 0.316582 16.9497 3.05025C19.6834 5.78392 19.6834 10.2161 16.9497 12.9497C14.2161 15.6834 9.78392 15.6834 7.05025 12.9497C4.31658 10.2161 4.31658 5.78392 7.05025 3.05025ZM15.5355 4.46447C13.5829 2.51184 10.4171 2.51184 8.46447 4.46447C6.51184 6.41709 6.51184 9.58291 8.46447 11.5355C10.4171 13.4882 13.5829 13.4882 15.5355 11.5355C17.4882 9.58291 17.4882 6.41709 15.5355 4.46447Z",
  "M12 13C12.5523 13 13 13.4477 13 14V18H15C15.5523 18 16 18.4477 16 19C16 19.5523 15.5523 20 15 20H13V22C13 22.5523 12.5523 23 12 23C11.4477 23 11 22.5523 11 22V20L9 20C8.44772 20 8 19.5523 8 19C8 18.4477 8.44771 18 9 18L11 18V14C11 13.4477 11.4477 13 12 13Z",
];

const MALE_PATH =
  "M10 9C10 6.23858 12.2386 4 15 4C17.7614 4 20 6.23858 20 9C20 11.7614 17.7614 14 15 14C12.2386 14 10 11.7614 10 9ZM15 2C11.134 2 8 5.13401 8 9C8 10.5723 8.5184 12.0236 9.39362 13.1922L4.02136 18.5644C4.00099 18.165 4 17.6624 4 17V15C4 14.4477 3.55229 14 3 14C2.44772 14 2 14.4477 2 15V17L2 17.0658C1.99995 17.9523 1.99991 18.7161 2.08215 19.3278C2.17028 19.9833 2.36902 20.6117 2.87868 21.1213C3.38835 21.631 4.0167 21.8297 4.67221 21.9179C5.28387 22.0001 6.04769 22.0001 6.93417 22L9 22C9.55229 22 10 21.5523 10 21C10 20.4477 9.55229 20 9 20H7C6.33761 20 5.83498 19.999 5.43557 19.9786L10.8078 14.6064C11.9764 15.4816 13.4277 16 15 16C18.866 16 22 12.866 22 9C22 5.13401 18.866 2 15 2Z";

const GenderIcon = (h: SettingsVoiceH, gender: string) => {
  if (gender === "Female") {
    return svg(h, "h-3.5 w-3.5 shrink-0 text-pink-400", FEMALE_PATHS);
  }
  if (gender === "Male") {
    return svg(h, "h-3.5 w-3.5 shrink-0 text-blue-400", [MALE_PATH]);
  }
  return null;
};

const ChevronDown = (h: SettingsVoiceH) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(h.path.attr("d", "m6 9 6 6 6-6"));

const flagAvatar = (
  h: SettingsVoiceH,
  countryCode: string,
  accent: string,
  size: "h-4 w-4" | "h-5 w-5",
) =>
  h.span
    .class(
      `flex relative justify-center items-center box-border overflow-hidden align-middle text-white z-0 bg-default ${size} shrink-0 rounded-full`,
    )
    .children(
      h.img
        .attr("src", flagUrl(countryCode))
        .attr("alt", `${accent} flag`)
        .class("flex object-cover w-full h-full"),
    );

const globe = (h: SettingsVoiceH, className: string) =>
  svg(h, className, [GLOBE_PATH]);

// ---------------------------------------------------------------------------
// Filters.
// ---------------------------------------------------------------------------

const FILTER_BASE = `${INPUT_BASE_CLASS} sm:max-w-xs`;

const searchInput = (h: SettingsVoiceH, model: SettingsVoiceModel) =>
  h.div
    .attr("data-has-label", "false")
    .attr("data-has-value", model.search === "" ? "false" : "true")
    .class(FILTER_BASE)
    .children(
      h.div.class(INPUT_MAIN_WRAPPER_CLASS).children(
        h.div.class(INPUT_WRAPPER_CLASS).children(
          h.div.class(INPUT_INNER_WRAPPER_CLASS).children(
            svg(h, "h-4 w-4 text-zinc-500", [SEARCH_PATH]),
            h.input
              .attr("type", "text")
              .attr("aria-label", "Search voices")
              .attr("placeholder", "Search voices")
              .attr("data-has-start-content", "true")
              .value(model.search)
              .class(`${INPUT_CLASS} peer pe-6 input-search-cancel-button-none`)
              .on("input", ({ value }) =>
                SettingsVoiceMessage.ChangedSearch({ search: value }),
              ),
          ),
        ),
      ),
    );

const filterSelect = (
  h: SettingsVoiceH,
  options: {
    readonly ariaLabel: string;
    readonly buttonLabel: string;
    readonly placeholder: string;
    readonly shown: string;
    readonly selected: string;
    readonly start:
      | View.Input<typeof SettingsVoiceMessage.Type, never>
      | undefined;
    readonly items: readonly {
      readonly value: string;
      readonly label: string;
    }[];
    readonly maxWidth: string;
    readonly onChange: (value: string) => typeof SettingsVoiceMessage.Type;
  },
): View.Input<typeof SettingsVoiceMessage.Type, never> =>
  h.div
    .attr("data-invalid", "false")
    .attr("data-open", "false")
    .class(`group inline-flex flex-column w-full ${options.maxWidth}`)
    .children(
      h.div
        .attr("data-has-label", "false")
        .attr("data-has-value", "true")
        .class(INPUT_BASE_CLASS)
        .children(
          h.div.class(INPUT_MAIN_WRAPPER_CLASS).children(
            h.div.class(INPUT_WRAPPER_CLASS).children(
              h.div.class(INPUT_INNER_WRAPPER_CLASS).children(
                options.start,
                h.input
                  .attr("type", "text")
                  // The native select over it is the accessible combobox.
                  .attr("aria-hidden", "true")
                  .attr("tabindex", "-1")
                  .attr("placeholder", options.placeholder)
                  .attr("readonly", "")
                  .attr(
                    "data-has-start-content",
                    options.start === undefined ? "false" : "true",
                  )
                  .attr("data-has-end-content", "true")
                  .value(options.shown)
                  .class(INPUT_CLASS),
                h.div.class("relative flex h-full items-center -mr-2").children(
                  h.button
                    .attr("type", "button")
                    .attr("aria-label", options.buttonLabel)
                    .attr("tabindex", "-1")
                    .class(
                      `${BUTTON_ICON_SM.replace(
                        "text-tiny",
                        "text-medium",
                      )} bg-transparent text-default-foreground hover:bg-default/40 transition-transform duration-150 ease motion-reduce:transition-none`,
                    )
                    .children(ChevronDown(h)),
                ),
              ),
              h.select
                .attr("aria-label", options.ariaLabel)
                .value(options.selected)
                .class(
                  "absolute inset-0 z-20 h-full w-full cursor-pointer appearance-none border-0 bg-transparent p-0 opacity-0 outline-none",
                )
                .on("change", ({ value }) => options.onChange(value))
                .children(
                  options.items.map((item) =>
                    h.option
                      .key(item.value)
                      .attr("value", item.value)
                      .children(item.label),
                  ),
                ),
            ),
          ),
        ),
    );

const countrySelect = (
  h: SettingsVoiceH,
  model: SettingsVoiceModel,
  options: readonly { readonly accent: string; readonly countryCode: string }[],
) => {
  const selected = options.find(
    (option) => option.accent === model.countryFilter,
  );
  const shown =
    model.countryFilter === ALL_FILTER
      ? "All countries"
      : (selected?.accent ?? "Country");
  const start =
    model.countryFilter === ALL_FILTER
      ? undefined
      : selected?.countryCode
        ? flagAvatar(h, selected.countryCode, selected.accent, "h-4 w-4")
        : globe(h, "h-4 w-4 shrink-0 text-zinc-500");

  return filterSelect(h, {
    ariaLabel: "Filter by country",
    buttonLabel: "Show countries",
    placeholder: "Country",
    shown,
    selected: model.countryFilter,
    start,
    maxWidth: "sm:max-w-44",
    items: options.map((option) => ({
      value: option.accent,
      label: option.accent,
    })),
    onChange: (country) => SettingsVoiceMessage.ChangedCountry({ country }),
  });
};

const genderSelect = (
  h: SettingsVoiceH,
  model: SettingsVoiceModel,
  genders: readonly string[],
) =>
  filterSelect(h, {
    ariaLabel: "Filter by gender",
    buttonLabel: "Show genders",
    placeholder: "Gender",
    shown:
      model.genderFilter === ALL_FILTER ? "All genders" : model.genderFilter,
    selected: model.genderFilter,
    start:
      model.genderFilter === ALL_FILTER
        ? undefined
        : GenderIcon(h, model.genderFilter),
    maxWidth: "sm:max-w-40",
    items: [
      { value: ALL_FILTER, label: "All genders" },
      ...genders.map((gender) => ({ value: gender, label: gender })),
    ],
    onChange: (gender) => SettingsVoiceMessage.ChangedGender({ gender }),
  });

const Filters = (
  h: SettingsVoiceH,
  model: SettingsVoiceModel,
  voices: readonly VoiceOption[],
) => {
  const genders = [...new Set(voices.map((voice) => voice.gender))].sort(
    (a, b) => a.localeCompare(b),
  );
  const byAccent = new Map<string, string>();
  for (const voice of voices) {
    if (!byAccent.has(voice.accent)) {
      byAccent.set(voice.accent, voice.country_code);
    }
  }
  const countries = [...byAccent.entries()]
    .map(([accent, countryCode]) => ({ accent, countryCode }))
    .sort((a, b) => a.accent.localeCompare(b.accent));

  return h.div
    .class("flex flex-col gap-3 sm:flex-row sm:items-center")
    .children(
      searchInput(h, model),
      genderSelect(h, model, genders),
      countrySelect(h, model, countries),
    );
};

// ---------------------------------------------------------------------------
// Table.
// ---------------------------------------------------------------------------

const TABLE_BASE = "flex flex-col relative gap-4 w-full";
const TABLE_WRAPPER =
  "p-4 z-0 flex flex-col relative justify-between gap-4 shadow-small bg-content1 overflow-auto rounded-large w-full";
const TABLE = "min-w-full h-auto table-auto w-full";
const THEAD =
  "[&>tr]:first:rounded-lg after:content-[''] after:table-row after:h-[5px]";
const TBODY = "after:block";
const TR =
  "group/tr outline-solid outline-transparent focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2 cursor-pointer";
const TH_START =
  "group/th px-3 h-10 text-start align-middle bg-default-100 whitespace-nowrap text-foreground-500 text-tiny font-semibold first:rounded-s-lg last:rounded-e-lg outline-solid outline-transparent hover:text-foreground-400 focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2";
const TH_END = TH_START.replace("text-start", "text-right");
const TD_START =
  "py-2 px-3 relative align-middle whitespace-normal text-small font-normal outline-solid outline-transparent [&>*]:z-1 [&>*]:relative text-start focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-focus focus-visible:outline-offset-2 before:pointer-events-none before:content-[''] before:absolute before:z-0 before:inset-0 before:opacity-0 data-[selected=true]:before:opacity-100 group-data-[disabled=true]/tr:text-foreground-300 group-data-[disabled=true]/tr:cursor-not-allowed group-aria-[selected=false]/tr:group-hover/tr:before:bg-default-100 group-aria-[selected=false]/tr:group-hover/tr:before:opacity-70 first:before:rounded-s-lg last:before:rounded-e-lg before:bg-default/60 data-[selected=true]:text-default-foreground";
const TD_END = TD_START.replace("text-start", "text-end");

const STAR_BUTTON = `${BUTTON_ICON_SM} bg-transparent hover:bg-default/40`;
const PREVIEW_BUTTON = `${BUTTON_ICON_SM} bg-default/40 text-default-700`;

export const VOICE_COLUMNS = [
  { key: "voice", label: "Voice" },
  { key: "gender", label: "Gender" },
  { key: "language", label: "Language" },
  { key: "country", label: "Country" },
  { key: "preview", label: "Preview" },
] as const;

const VoiceRow = (
  h: SettingsVoiceH,
  voice: VoiceOption,
  model: SettingsVoiceModel,
  selectedId: string | null,
  isFirst: boolean,
  isLast: boolean,
  isOdd: boolean,
) => {
  const isSelected = voice.voice_id === selectedId;
  const isPlaying = voice.voice_id === model.playingVoiceId;
  const starred = model.starOverrides[voice.voice_id] ?? voice.starred;
  const previewUrl = voice.preview_url;

  return h.tr
    .key(voice.voice_id)
    .attr("data-disabled", "false")
    .attr("data-first", isFirst ? "true" : "false")
    .attr("data-focus-visible", "false")
    .attr("data-hover", "false")
    .attr("data-last", isLast ? "true" : "false")
    .attr("data-middle", !isFirst && !isLast ? "true" : "false")
    .attr("data-odd", isOdd ? "true" : "false")
    .attr("data-selected", isSelected ? "true" : "false")
    .attr("aria-selected", isSelected ? "true" : "false")
    .attr("tabindex", "0")
    .class(TR)
    .on("click", SettingsVoiceMessage.PressedRow({ voiceId: voice.voice_id }))
    .on("keydown", ({ key }) =>
      key === "Enter" || key === " "
        ? SettingsVoiceMessage.PressedRow({ voiceId: voice.voice_id })
        : undefined,
    )
    .children(
      h.td
        .attr("data-focus-visible", "false")
        .attr("data-selected", isSelected ? "true" : "false")
        .class(TD_START)
        .children(
          h.div.class("flex min-w-0 items-center gap-2").children(
            h.div
              // React stops the star's key events before they reach the row.
              .on("keydown", () => undefined)
              .children(
                h.button
                  .attr("type", "button")
                  .attr(
                    "aria-label",
                    starred ? `Unstar ${voice.name}` : `Star ${voice.name}`,
                  )
                  .class(
                    `${STAR_BUTTON} ${
                      starred
                        ? "text-yellow-400 hover:text-yellow-300"
                        : "text-zinc-600 hover:text-zinc-300"
                    }`,
                  )
                  .on(
                    "click",
                    SettingsVoiceMessage.ToggledStar({
                      voiceId: voice.voice_id,
                      starred: !starred,
                    }),
                  )
                  .children(svg(h, "h-4 w-4", [STAR_PATH])),
              ),
            h.div
              .class("min-w-0")
              .children(
                h.div
                  .class("flex items-center gap-1.5")
                  .children(
                    h.p
                      .class("truncate text-sm text-white")
                      .children(voice.name),
                    isSelected
                      ? svg(h, "h-4 w-4 shrink-0 text-primary", [CHECK_PATH])
                      : null,
                  ),
                h.p
                  .class("mt-0.5 text-xs text-zinc-500 truncate")
                  .children(voice.description),
              ),
          ),
        ),
      h.td
        .attr("data-focus-visible", "false")
        .attr("data-selected", isSelected ? "true" : "false")
        .class(TD_START)
        .children(
          h.div
            .class("flex items-center gap-1.5")
            .children(
              GenderIcon(h, voice.gender),
              h.span.class("text-sm text-zinc-400").children(voice.gender),
            ),
        ),
      h.td
        .attr("data-focus-visible", "false")
        .attr("data-selected", isSelected ? "true" : "false")
        .class(TD_START)
        .children(
          h.div
            .class("flex items-center gap-1.5")
            .children(
              h.span.class("text-sm text-zinc-400").children(voice.language),
              voice.languages.length > 1
                ? h.div
                    .class(
                      "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full cursor-default bg-zinc-800 text-zinc-400",
                    )
                    .children(
                      h.span
                        .class("flex-1 text-inherit font-normal px-1")
                        .children(`+${voice.languages.length - 1}`),
                    )
                : null,
            ),
        ),
      h.td
        .attr("data-focus-visible", "false")
        .attr("data-selected", isSelected ? "true" : "false")
        .class(TD_START)
        .children(
          h.div
            .class("flex items-center gap-2")
            .children(
              voice.country_code
                ? flagAvatar(h, voice.country_code, voice.accent, "h-5 w-5")
                : globe(h, "h-5 w-5 shrink-0 text-zinc-500"),
              h.span.class("text-sm text-zinc-400").children(voice.accent),
            ),
        ),
      h.td
        .attr("data-focus-visible", "false")
        .attr("data-selected", isSelected ? "true" : "false")
        .class(TD_END)
        .children(
          h.div
            .class("flex justify-end")
            // React stops the sample's key events before they reach the row.
            .on("keydown", () => undefined)
            .children(
              h.button
                .attr("type", "button")
                .attr(
                  "aria-label",
                  `${isPlaying ? "Pause" : "Play"} ${voice.name} preview`,
                )
                .disabled(previewUrl === null)
                .class(
                  `${PREVIEW_BUTTON}${
                    previewUrl === null ? ` ${BUTTON_DISABLED}` : ""
                  }${isPlaying ? " text-primary" : ""}`,
                )
                .on(
                  "click",
                  isPlaying
                    ? SettingsVoiceMessage.PressedPause({
                        voiceId: voice.voice_id,
                      })
                    : previewUrl === null
                      ? () => undefined
                      : SettingsVoiceMessage.PressedPreview({
                          voiceId: voice.voice_id,
                          url: previewUrl,
                        }),
                )
                .children(
                  isPlaying
                    ? svg(h, "h-4 w-4", PAUSE_PATHS)
                    : svg(h, "h-4 w-4", [PLAY_PATH]),
                ),
            ),
        ),
    );
};

const Table = (
  h: SettingsVoiceH,
  model: SettingsVoiceModel,
  voices: readonly VoiceOption[],
  selectedId: string | null,
  loading: boolean,
) => {
  const query = model.search.trim().toLowerCase();
  const rows = voices
    .filter((voice) => {
      if (
        model.genderFilter !== ALL_FILTER &&
        voice.gender !== model.genderFilter
      ) {
        return false;
      }
      if (
        model.countryFilter !== ALL_FILTER &&
        voice.accent !== model.countryFilter
      ) {
        return false;
      }
      if (
        query !== "" &&
        !voice.name.toLowerCase().includes(query) &&
        !voice.description.toLowerCase().includes(query)
      ) {
        return false;
      }
      return true;
    })
    .sort(
      (a, b) =>
        Number(model.starOverrides[b.voice_id] ?? b.starred) -
        Number(model.starOverrides[a.voice_id] ?? a.starred),
    );

  const isEmpty = rows.length === 0;

  return h.div.class(TABLE_BASE).children(
    h.div.class(TABLE_WRAPPER).children(
      h.table
        .attr("aria-label", "Available voices")
        .attr("role", "grid")
        .attr("aria-multiselectable", "false")
        .class(TABLE)
        .children(
          h.thead.class(THEAD).children(
            h.tr.class(TR).children(
              VOICE_COLUMNS.map((column) =>
                h.th
                  .key(column.key)
                  .class(column.key === "preview" ? TH_END : TH_START)
                  .children(column.label),
              ),
            ),
          ),
          h.tbody
            .attr("data-empty", isEmpty ? "true" : "false")
            .attr("data-loading", loading ? "true" : "false")
            .class(TBODY)
            .children(
              rows.map((voice, index) =>
                VoiceRow(
                  h,
                  voice,
                  model,
                  selectedId,
                  index === 0,
                  index === rows.length - 1,
                  (index + 1) % 2 === 0,
                ),
              ),
              loading
                ? h.tr.attr("role", "row").children(
                    h.td
                      .attr("colspan", String(VOICE_COLUMNS.length))
                      .attr("role", "gridcell")
                      .class(
                        "absolute inset-0 flex items-center justify-center text-foreground-400 align-middle text-center h-40",
                      )
                      .children(
                        h.div
                          .attr("aria-label", "Loading voices")
                          .class(
                            "relative inline-flex flex-col gap-2 items-center justify-center",
                          )
                          .children(
                            h.div
                              .class("relative flex w-5 h-5")
                              .children(
                                h.i.class(
                                  "absolute w-full h-full rounded-full border-2 border-b-default animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent",
                                ),
                                h.i.class(
                                  "absolute w-full h-full rounded-full border-2 border-b-default opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent",
                                ),
                              ),
                            h.span
                              .class(
                                "text-foreground dark:text-foreground-dark font-regular text-small",
                              )
                              .children("Loading voices"),
                          ),
                      ),
                    isEmpty
                      ? h.td.class(
                          "text-foreground-400 align-middle text-center h-40",
                        )
                      : null,
                  )
                : null,
              !loading && isEmpty
                ? h.tr
                    .attr("role", "row")
                    .children(
                      h.td
                        .attr("colspan", String(VOICE_COLUMNS.length))
                        .attr("role", "gridcell")
                        .class(
                          "text-foreground-400 align-middle text-center h-40",
                        )
                        .children("No voices match your filters"),
                    )
                : null,
            ),
        ),
    ),
  );
};

const Section = (
  h: SettingsVoiceH,
  model: SettingsVoiceModel,
  voices: readonly VoiceOption[],
  selectedId: string | null,
  loading: boolean,
) =>
  h.div
    .class("mx-auto w-full max-w-5xl space-y-6")
    .children(
      h.div.children(
        h.h1.class("text-lg font-medium text-white").children("Voice"),
        h.p
          .class("mt-1 text-sm text-zinc-500")
          .children(
            "Choose the voice GAIA speaks with in voice mode. Play a sample, then select a row to make it yours.",
          ),
      ),
      Filters(h, model, voices),
      Table(h, model, voices, selectedId, loading),
    );

const voicesOf = (result: AsyncResult.AsyncResult<VoiceList, ApiError>) =>
  AsyncResult.match(result, {
    onInitial: () => [] as readonly VoiceOption[],
    onFailure: () => [] as readonly VoiceOption[],
    onSuccess: ({ value }) => value.voices,
  });

const selectedOf = (result: AsyncResult.AsyncResult<VoiceList, ApiError>) =>
  AsyncResult.match(result, {
    onInitial: () => null,
    onFailure: () => null,
    onSuccess: ({ value }) => value.selected_voice_id,
  });

const SettingsVoiceDef = Html.component({
  name: "SettingsVoicePage",
  model: SettingsVoiceModel,
  message: SettingsVoiceMessage,
  queries: {
    voices: { query: GetVoices, args: () => ({}) },
  },
});

export const SettingsVoicePageNoDeps = SettingsVoiceDef.make({
  init: () => ({
    search: "",
    genderFilter: ALL_FILTER,
    countryFilter: ALL_FILTER,
    playingVoiceId: null,
    selectedOverride: null,
    starOverrides: {},
  }),

  update: {
    ChangedSearch: ($, { search }) => $.evolve({ search }),
    ChangedGender: ($, { gender }) => $.evolve({ genderFilter: gender }),
    ChangedCountry: ($, { country }) =>
      $.evolve({ countryFilter: country === "" ? ALL_FILTER : country }),
    PressedRow: ($, { voiceId }) => {
      const current = $.model.selectedOverride ?? selectedOf($.queries.voices);
      if (voiceId === current) return $.model;
      const voice = voicesOf($.queries.voices).find(
        (candidate) => candidate.voice_id === voiceId,
      );
      const url = voice?.preview_url ?? null;
      if (url === null) {
        return $.evolve({ selectedOverride: voiceId }).run(
          SelectVoice.make({ voiceId }),
        );
      }

      // Selecting also plays the sample, as `previewOnSelect` does.
      return $.evolve({
        selectedOverride: voiceId,
        playingVoiceId: voiceId,
      }).run(SelectVoice.make({ voiceId }), PlayVoice.make({ voiceId, url }));
    },
    // The server now holds the selection; keep painting it while the
    // invalidated list reloads.
    SelectedVoice: ($) => $.model,
    FailedSelectVoice: ($) => $.evolve({ selectedOverride: null }),
    ToggledStar: ($, { voiceId, starred }) =>
      $.evolve({
        starOverrides: { ...$.model.starOverrides, [voiceId]: starred },
      }).run(StarVoice.make({ voiceId, starred })),
    SavedStar: ($) => $.model,
    FailedSaveStar: ($, { voiceId }) => {
      const starOverrides = { ...$.model.starOverrides };
      delete starOverrides[voiceId];
      return $.evolve({ starOverrides });
    },
    PressedPreview: ($, { voiceId, url }) =>
      $.evolve({ playingVoiceId: voiceId }).run(
        PlayVoice.make({ voiceId, url }),
      ),
    PressedPause: ($, { voiceId }) =>
      $.evolve({ playingVoiceId: null }).run(PauseVoice.make({ voiceId })),
    PreviewEnded: ($, { voiceId }) =>
      $.model.playingVoiceId === voiceId
        ? $.evolve({ playingVoiceId: null })
        : $.model,
    PreviewPaused: ($, { voiceId }) =>
      $.model.playingVoiceId === voiceId
        ? $.evolve({ playingVoiceId: null })
        : $.model,
  },

  view: (h, model) =>
    SettingsShell(
      h,
      Section(
        h,
        model,
        voicesOf(h.queries.voices),
        model.selectedOverride ?? selectedOf(h.queries.voices),
        AsyncResult.isInitial(h.queries.voices),
      ),
    ),
});

export const SettingsVoicePage = SettingsVoicePageNoDeps.pipe(
  Component.provide([
    GetVoices.layer,
    SelectVoice.layer,
    StarVoice.layer,
    PlayVoice.layer,
    PauseVoice.layer,
  ]),
);
