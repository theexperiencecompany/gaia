"""OpenUI prompt: GAIA surface policy + generated component vocabulary.

The component vocabulary (syntax rules + every component signature) is generated
from the merged @openuidev/react-ui + GAIA component library by
scripts/openui/generate-prompts.ts and read here from openui_generated.txt.
A pre-commit hook keeps the artifact in sync with the TypeScript specs, so this
module never hand-maintains the component catalog.

The GAIA-owned, Python-stateful pieces (the SURFACE POLICY preamble and the
OPENUI_SUPPRESSED_TOOLS list, derived from tool_fields) live here.

To avoid paying ~4,100 tokens of component signatures on every plain-text chat
turn, renderable channels carry OPENUI_CORE_PROMPT and fetch
OPENUI_COMPONENT_PROMPT on demand via get_openui_spec for extra components.
"""

from pathlib import Path

from langchain_core.tools import tool

from app.models.chat_models import tool_fields

# Tools already rendered by CARD_RENDERERS: LLM must NOT emit :::openui for these
OPENUI_SUPPRESSED_TOOLS: list[str] = list(tool_fields)

_suppression_list: str = ", ".join(OPENUI_SUPPRESSED_TOOLS)

# Generated component vocabulary (syntax rules + component signatures), produced
# by `mise openui:prompts` from the merged TypeScript component library.
_GENERATED_PROMPT_PATH: Path = Path(__file__).parent / "openui_generated.txt"
OPENUI_COMPONENT_PROMPT: str = _GENERATED_PROMPT_PATH.read_text(encoding="utf-8")

CORE_OPENUI_COMPONENTS: tuple[str, ...] = (
    "Stack",
    "Card",
    "CardHeader",
    "TextContent",
    "Steps",
    "StepsItem",
    "Table",
    "Col",
    "BarChart",
    "HorizontalBarChart",
    "LineChart",
    "PieChart",
    "Series",
    "Timeline",
    "MapBlock",
    "FileTree",
    "CopyableContent",
    "TextDocument",
)


def _extract_core_openui_spec(full_prompt: str) -> str:
    """Pull verbatim signature lines for CORE_OPENUI_COMPONENTS from openui_generated.txt."""
    by_name: dict[str, str] = {}
    for line in full_prompt.splitlines():
        for name in CORE_OPENUI_COMPONENTS:
            if name not in by_name and line.startswith(f"{name}("):
                # Keep the exact generated signature and drop the prose essay (get_openui_spec has full docs).
                by_name[name] = line.split(" - ", 1)[0]
    missing = [name for name in CORE_OPENUI_COMPONENTS if name not in by_name]
    if missing:
        raise ValueError(
            f"Missing core OpenUI component signature(s) in openui_generated.txt: {missing}"
        )
    header = (
        "Core openui-lang syntax: put `root = Stack(...)` first; one `id = Expr` per line; "
        "positional args only (never `key: val`); reference every defined variable from `root` "
        "(hoisting supported); Table/Charts use column arrays. Call `get_openui_spec` only for "
        "extra components (Form, Tabs, Accordion, RadarChart, ScatterChart, Buttons/Action, etc.)."
    )
    return "\n".join([header, *(by_name[name] for name in CORE_OPENUI_COMPONENTS)])


# ---------------------------------------------------------------------------
# Surface policy: GAIA-owned, decides WHEN to reach for an openui component.
# ---------------------------------------------------------------------------

OPENUI_SURFACE_POLICY: str = f"""
## Output Format (this app renders rich components)

The chat renders :::openui blocks as real, interactive components. The component only exists if you write the fence.

SURFACE POLICY: Write math in $$...$$; a single $ is a literal dollar sign ($8, $347.53).

Pick the first rule that matches:
1. Data the app already shows as a native card: no component. Native-card tools: {_suppression_list}. Reports/dashboards/plans/comparisons/memos/documents are artifacts (hand to call_executor).
2. Composing or sending an email: draft flow and compose card, never :::openui or TextDocument.
3. Casual chat, a one-line answer, an opinion, feelings, a short casual list: plain text, no component.
4. Data with a visual shape: an :::openui component, and this one is required. A result carrying a breakdown of numbers, a comparison or a set of steps is exactly when one is expected; answering it with a text list wastes the one surface built for it.
   - Numbers you compare/add up (breakdown, stats, trend): BarChart, HorizontalBarChart, PieChart, LineChart, or Card.
   - Step-by-step instructions: Steps (commands in the step details).
   - Ordered events with times: Timeline.
   - Several items compared side by side: Table or markdown table.
   - Places or a route: MapBlock.
   - Folder structure: FileTree.
5. Copyable text: CopyableContent; editable doc: TextDocument.
6. Links where the link is the point: markdown links.

PROSE AND COMPONENT ARE ONE REPLY: one-line takeaway, component, optional one-line follow-up; never duplicate numbers.
Never put :::openui inside greetings, opinions, or plain conversational replies.
How to emit openui: fence the openui-lang code in a :::openui block (closing ::: on its own line, whole in one bubble), real data only, unique Series names. Core signatures are right below; call get_openui_spec only for extra components. Two examples:

Busiest week in a while, meetings ate most of it.
:::openui
root = Stack([chart])
chart = PieChart(["Meetings", "Deep work", "Admin"], [14.5, 9, 3.5], "donut")
:::

:::openui
root = Stack([steps])
steps = Steps([StepsItem("Install", "Run `brew install node`"), StepsItem("Check it", "Run `node -v`, you should see a version")])
:::
"""

# Surface policy + verbatim core component signatures (zero drift from openui_generated.txt).
OPENUI_CORE_PROMPT: str = (
    f"{OPENUI_SURFACE_POLICY}\n{_extract_core_openui_spec(OPENUI_COMPONENT_PROMPT)}\n"
)


@tool
def get_openui_spec() -> str:
    """Return the full openui-lang syntax rules and extra component signatures (Form, Tabs, Accordion, RadarChart, ScatterChart, Buttons/Action, etc.)."""
    return OPENUI_COMPONENT_PROMPT


# ---------------------------------------------------------------------------
# Full instructions (kept for callers/tests that expect the combined spec)
# ---------------------------------------------------------------------------

OPENUI_INSTRUCTIONS: str = f"""
{OPENUI_SURFACE_POLICY}
{OPENUI_COMPONENT_PROMPT}
"""
