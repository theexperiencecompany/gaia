# Chat Bubbles (bot)

Bot-side message rendering. This directory holds `ChatBubbleBot` (the outer chrome: avatar and actions), `TextBubble` (the renderer that decides what each message becomes) and the tool thread. The native GAIA tool cards are not here: each is one file in `libs/shared/ts/src/cards/`, drawn by the web and the phone alike. The sibling `../user/` holds the user-side bubble; `../actions/` holds the hover action rows.

For design tokens and the card styling contract: `DESIGN.md` (repo root). For the OpenUI lifecycle (LLM-emitted generic components): `apps/web/src/config/openui/CLAUDE.md`. Do not duplicate either here.

## Rendering architecture

`ChatBubbleBot` is layout-only: it picks `ImageBubble` when `image_data` exists, else `TextBubble`, and wraps it in the avatar + actions chrome. All routing logic lives in `TextBubble.tsx`.

`TextBubble` renders, in order:

1. **Tool cards** — `tool_data[]` entries are matched against `CARD_RENDERERS` (`libs/shared/ts/src/cards/renderers.tsx`) and rendered **outside** any bubble (see gotchas).
2. **Text** — the reply text is split into parts, each part further split into markdown vs OpenUI segments.

Two distinct paths produce visual blocks. Know which one applies:

| Path | Source | Where registered | Renders |
|---|---|---|---|
| **CARD_RENDERERS** | Structured `tool_data` streamed by a known GAIA tool | `CARD_RENDERERS` in `libs/shared/ts/src/cards/renderers.tsx`, keyed off the tool name | A native, hand-built card, the same on web and phone |
| **OpenUI** | `:::openui` fences inside the LLM's text response | `config/openui/genericLibrary.tsx` (not here) | A generic component from the OpenUI library |

A tool lives in exactly one path. If a tool has a `CARD_RENDERERS` entry, the backend suppresses OpenUI for it. See `config/openui/CLAUDE.md` for that contract.

## Text segmentation

The reply arrives as `bubbles`, split once by the server (`apps/api/app/utils/message_breaks.py`), live and settled alike, so a reply is the same bubbles live, after a reload and on every platform. A break inside a code block or `:::openui` block never splits it. Each part is then run through `parseOpenUISegments`:

- **Pure-markdown part** → one `imessage-bubble imessage-from-them` bubble with `MarkdownRenderer` inside. Grouping classes (`imessage-grouped-first/middle/last`) chain consecutive bubbles. Emoji-only parts drop the bubble and scale up the glyph.
- **Mixed part (markdown + openui)** → markdown segments each get their own compact bubble; openui segments render at the same DOM level as tool cards (no bubble wrapper).

`disclaimer` (a `Chip`) attaches only to the last markdown block.

## Adding a native tool card

1. **Backend** streams a `tool_data` entry with a new `tool_name`.
2. Give the tool its payload type in `libs/shared/ts/src/chat/types.ts` (from the generated API types, never re-declared), its entry in `TOOL_CARD_DEFINITIONS` (`tool-utils/tool-cards.ts`) and a fixture (`chat/fixtures.ts`). Add it to `GROUPED_TOOL_CARDS` (`apps/api/app/constants/chat.py`) only if multiple calls of it should merge into one card (then your renderer receives an array).
3. Build the card once, in `libs/shared/ts/src/cards/MyThingCard.tsx`. It may import only React, `@icons`, relative shared files and the card kit, never `@/…`, HeroUI or an HTML tag:
   - `@card-kit`: what it is drawn with (`Box`, `Text`, `Button`, `Chip`, …)
   - `@card-kit/app`: what it may ask of the app it is in (its API calls, opening a page, toasts)
   - `@card-kit/svg`: a mark of its own

   Both apps implement those three under `src/components/card-kit/`. A card never asks which app it is in: when the two must differ, the difference is a kit component or an app hook that both export under one name.
4. Add an entry to `CARD_RENDERERS`: `my_tool_name: (data) => <MyThingCard ... />`. Do NOT set a `key` on the returned element — sibling identity is owned by the keyed `<React.Fragment>` wrapper at the call site (stable keys the server puts on the item's `timeline`, not from payload content).
5. Look at it on both: `/dev/tool-gallery` on the web, `gaiamobile://dev/cards?tool=my_tool_name` in a development build of the phone app.

Styling: the dark-card pattern in `DESIGN.md` (outer `rounded-2xl bg-card p-4`, inner `rounded-2xl bg-inset p-3`, no borders) is the **default**, not a hard rule. A card with a deliberately distinct presentation may diverge — e.g. `SentNotificationCard.tsx` mimics an OS notification banner. `RateLimitCard.tsx` is a good reference for the default look.

## Gotchas

- **In a task's chat, what GAIA asks is the task's own ask card** (`AskCard`, from `features/tasks`), not the approval cards or a text bubble. `chatAsksOf` (`features/tasks/model/chatAsks.ts`) decides from the chat's log where each card stands, which rows it makes needless and what is left of it once answered. Ordinary chats keep `ApprovalGroupCard`.
- **Tool cards and OpenUI render outside the bubble, never inside.** `imessage-from-them` background is `card`, the same as a card's outer container, so a card placed inside the bubble is invisible. The mixed-part branch in `TextBubble` exists solely to lift openui segments out of the bubble. Cards are always siblings of bubbles, not children.
- **A tool with no entry in `CARD_RENDERERS`** silently renders nothing. If a card does not appear, look there first.
- **Card classes are read twice.** The web compiles them as they are; the phone splits them into box and text styles (`cards/native-classes.ts`). A class that only means something to a browser (`sticky`, a CSS mask) does nothing on the phone, so do not let a card depend on one.
- **`GROUPED_TOOL_CARDS` changes your data shape.** A grouped renderer gets `Data[]` (or `Data[][]` for already-batched payloads like `email_fetch_data`); flatten/dedup inside the renderer as the existing entries do.
- **Cards must dedup their own merged input.** Grouped streams can repeat items (see the `Set`-based dedup in `search_results`, `integration_connection_required`, `rate_limit_data`).
- **HeroUI for every primitive** (`Button`, `Chip`, `Separator`, `Tooltip`, `Spinner`), never raw HTML or icon-based spinners. **Icons only from `@icons`.** No Unicode glyphs (`→`, `•`, `×`) as UI — use icon components. These are house rules, not lint-caught.

## Which path do I use

| You have | Use |
|---|---|
| Structured data from a GAIA tool with a fixed shape | Native tool card (`CARD_RENDERERS` + a shared card) |
| Rich layout the LLM should assemble ad hoc from a fixed component vocabulary | OpenUI (`config/openui/`) |
| Plain prose, lists, code, opinions | Nothing — let it flow through `MarkdownRenderer` as a normal bubble |
