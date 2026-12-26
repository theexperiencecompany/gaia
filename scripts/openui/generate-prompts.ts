/**
 * Render the OpenUI component vocabularies the backend's models read.
 *
 * - comms: the official @openuidev/react-ui library plus the GAIA-only components in
 *   apps/web/src/config/openui/promptSpecs.ts, to apps/api/app/agents/prompts/openui_generated.txt.
 * - the artifact model: one prompt per kind from @gaia/artifacts, to
 *   apps/api/app/agents/prompts/artifacts/<kind>.txt.
 *
 * Run via `mise openui:prompts`; CI's openui-prompts check fails on drift.
 */
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  createLibrary,
  defineComponent,
  generatePrompt,
  type PromptSpec,
} from "@openuidev/react-lang";
import { openuiExamples, openuiLibrary } from "@openuidev/react-ui/genui-lib";
import { GAIA_COMPONENT_SPECS } from "../../apps/web/src/config/openui/promptSpecs";
import { artifactPromptSpec } from "../../libs/artifacts/src/prompts";
import { ARTIFACT_KINDS } from "../../libs/shared/ts/src/artifacts/schema";

const PROMPTS_DIR = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../apps/api/app/agents/prompts",
);

// lang-core hardcodes this rule into every prompt; GAIA renders the user's real data, so it
// would tell the model to invent numbers. Throw if the wording moves, so a bump cannot bring it back.
const FABRICATE_DATA_RULE =
  "- When asked about data, generate realistic/plausible data\n";

/** The prompt text, without the invent-data rule and with no em/en dashes (banned in prompt prose). */
function render(spec: PromptSpec): string {
  const prompt = generatePrompt(spec);
  if (!prompt.includes(FABRICATE_DATA_RULE)) {
    throw new Error(
      "lang-core's plausible-data rule changed wording: re-check generatePrompt output",
    );
  }
  return prompt.replace(FABRICATE_DATA_RULE, "").replace(/[—–]/g, "-");
}

function write(path: string, prompt: string): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, prompt, "utf-8");
  console.log(`Wrote ${prompt.length} chars to ${path}`);
}

/** The long list of what a card, a tab or an accordion section can hold, spelled out in each signature. */
const CONTENT_UNION = /\(((?:[A-Z]\w+ \| ){9,}[A-Z]\w+)\)/g;
/** The validation rules every form input takes, named once for the same reason. */
const INPUT_RULES = /\{required\?: boolean, email\?: boolean[^}]*\}/g;
/** Two-way binding: the state a `$variable` holds is a part of the language comms is not taught. */
const BINDING = /\$binding<((?:[^<>]|<[^<>]*>)*)>/g;
/** What only runs with that state, an expression or a query: chat teaches none of them and has no tool provider. */
const NEEDS_STATE =
  /\$\w|@(?!ToAssistant|OpenUrl)[A-Z]|\b(?:data|rows)\.|Query| == |Modal/;
// react-ui's note counts Form's buttons as its third argument; the signature has them second.
const FORM_BUTTONS_NOTE = "as the third Form argument";
/** Opens and closes only through a `$variable`. */
const STATEFUL_COMPONENTS = new Set(["Modal"]);

/** Text up to its first sentence that does not hold in a chat reply; what follows one builds on it. */
function runnable(text: string): string {
  const sentences = text
    .replace(FORM_BUTTONS_NOTE, "as the second Form argument")
    .split(/(?<=[.;]) /);
  const stop = sentences.findIndex((sentence) => NEEDS_STATE.test(sentence));
  return (stop < 0 ? sentences : sentences.slice(0, stop))
    .join(" ")
    .replace(/;$/, "");
}

/** The components every such list has: named once, as Content. */
function sharedContent(spec: PromptSpec): string[] {
  const unions = Object.values(spec.components).flatMap(({ signature }) =>
    [...signature.matchAll(CONTENT_UNION)].map((match) =>
      match[1].split(" | "),
    ),
  );
  const [first = []] = unions;
  return first.filter((name) => unions.every((union) => union.includes(name)));
}

/** A list as Content, plus whatever else this one takes. */
function asContent(union: string, shared: string[]): string {
  const more = union.split(" | ").filter((name) => !shared.includes(name));
  return more.length > 0 ? `(${["Content", ...more].join(" | ")})` : "Content";
}

/** react-ui's spec with only what a chat reply can run, each repeated type spelled once. */
function staticSpec(spec: PromptSpec): PromptSpec {
  const shared = sharedContent(spec);
  return {
    ...spec,
    additionalRules: [`\`Content\` is one of: ${shared.join(", ")}`],
    components: Object.fromEntries(
      Object.entries(spec.components)
        .filter(([name]) => !STATEFUL_COMPONENTS.has(name))
        .map(([name, component]) => [
          name,
          {
            description:
              component.description && runnable(component.description),
            signature: component.signature
              .replace(CONTENT_UNION, (_, union: string) =>
                asContent(union, shared),
              )
              .replace(INPUT_RULES, "Rules")
              .replace(BINDING, "$1"),
          },
        ]),
    ),
    componentGroups: spec.componentGroups?.map((group) => ({
      ...group,
      components: group.components.filter(
        (name) => !STATEFUL_COMPONENTS.has(name),
      ),
      notes: group.notes?.map(runnable).filter(Boolean),
    })),
  };
}

/** react-ui's library merged with GAIA's specs; a spec's component fn never feeds the prompt. */
function commsSpec(): PromptSpec {
  const gaiaSpec = createLibrary({
    components: GAIA_COMPONENT_SPECS.map((spec) =>
      defineComponent({
        name: spec.name,
        description: spec.description,
        props: spec.props,
        component: () => null,
      }),
    ),
    componentGroups: [
      {
        name: "GAIA Components",
        components: GAIA_COMPONENT_SPECS.map((spec) => spec.name),
      },
    ],
  }).toSpec();
  const reactUiSpec = openuiLibrary.toSpec();
  return staticSpec({
    ...reactUiSpec,
    components: { ...reactUiSpec.components, ...gaiaSpec.components },
    componentGroups: [
      ...(reactUiSpec.componentGroups ?? []),
      ...(gaiaSpec.componentGroups ?? []),
    ],
    examples: openuiExamples.slice(0, 3),
    // comms writes OpenUI inside :::openui fences mixed with prose, framed by
    // OPENUI_SURFACE_POLICY (Python); react-ui's "your ENTIRE response" preamble would contradict it.
    preamble: "",
  });
}

write(resolve(PROMPTS_DIR, "openui_generated.txt"), render(commsSpec()));
for (const kind of ARTIFACT_KINDS) {
  write(
    resolve(PROMPTS_DIR, "artifacts", `${kind}.txt`),
    render(artifactPromptSpec(kind)),
  );
}
