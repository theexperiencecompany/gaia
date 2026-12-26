"""Tests for openui_prompts — spec-driven, independent of implementation details."""

import pathlib

import pytest

# Anchor to the app root by walking up to the directory that owns the ``app``
# package, so the file can live anywhere in the tests tree.
_APP_ROOT = next(
    parent
    for parent in pathlib.Path(__file__).resolve().parents
    if (parent / "app" / "config" / "settings.py").exists()
)

_GENERATED_PROMPT_PATH = _APP_ROOT / "app" / "agents" / "prompts" / "openui_generated.txt"


def test_generated_prompt_artifact_exists_and_nonempty() -> None:
    """Regenerate with mise openui:prompts if this fails."""
    assert _GENERATED_PROMPT_PATH.exists(), (
        f"{_GENERATED_PROMPT_PATH} missing — run `mise openui:prompts`"
    )
    content = _GENERATED_PROMPT_PATH.read_text(encoding="utf-8")
    assert len(content) > 500, "generated openui prompt is suspiciously short"


@pytest.mark.parametrize(
    "untaught", ["$", "@Each", "@Filter", "@Set", "@Run", "data.rows", "Modal("]
)
def test_the_guide_teaches_nothing_a_chat_reply_cannot_run(untaught: str) -> None:
    """Chat has no state, expressions or queries; react-ui's own notes assume all three."""
    assert untaught not in _GENERATED_PROMPT_PATH.read_text(encoding="utf-8")


def test_suppressed_tools_match_tool_fields() -> None:
    from app.agents.prompts.openui_prompts import OPENUI_SUPPRESSED_TOOLS
    from app.models.chat_models import tool_fields

    for tool in tool_fields:
        assert tool in OPENUI_SUPPRESSED_TOOLS, f"{tool} missing from OPENUI_SUPPRESSED_TOOLS"


def test_no_extra_suppressed_tools() -> None:
    from app.agents.prompts.openui_prompts import OPENUI_SUPPRESSED_TOOLS
    from app.models.chat_models import tool_fields

    tool_fields_set = set(tool_fields)
    for tool in OPENUI_SUPPRESSED_TOOLS:
        assert tool in tool_fields_set, f"{tool} in OPENUI_SUPPRESSED_TOOLS but not in tool_fields"


def test_instructions_renders_each_suppressed_tool() -> None:
    from app.agents.prompts.openui_prompts import (
        OPENUI_INSTRUCTIONS,
        OPENUI_SUPPRESSED_TOOLS,
    )

    for tool in OPENUI_SUPPRESSED_TOOLS:
        assert tool in OPENUI_INSTRUCTIONS, f"Tool {tool} not mentioned in OPENUI_INSTRUCTIONS"


def test_instructions_contains_stable_component_anchors() -> None:
    """Smoke check that the merged vocabulary made it into the prompt; full coverage is enforced by the generator."""
    from app.agents.prompts.openui_prompts import OPENUI_INSTRUCTIONS

    anchors = [
        # react-ui library
        "Stack",
        "Card",
        "Table",
        "BarChart",
        "Steps",
        "RadialChart",
        # GAIA-only
        "MapBlock",
        "Timeline",
        "TextDocument",
        "CopyableContent",
    ]
    for name in anchors:
        assert name in OPENUI_INSTRUCTIONS, (
            f"Component {name} not documented in OPENUI_INSTRUCTIONS"
        )


def test_instructions_contains_surface_policy() -> None:
    from app.agents.prompts.openui_prompts import OPENUI_INSTRUCTIONS

    assert "SURFACE POLICY" in OPENUI_INSTRUCTIONS


def test_instructions_is_nonempty_string() -> None:
    from app.agents.prompts.openui_prompts import OPENUI_INSTRUCTIONS

    assert isinstance(OPENUI_INSTRUCTIONS, str)
    assert len(OPENUI_INSTRUCTIONS) > 500


def test_suppressed_tools_is_list_of_strings() -> None:
    from app.agents.prompts.openui_prompts import OPENUI_SUPPRESSED_TOOLS

    assert isinstance(OPENUI_SUPPRESSED_TOOLS, list)
    for item in OPENUI_SUPPRESSED_TOOLS:
        assert isinstance(item, str)


def test_core_openui_prompt_extracts_verbatim_signatures_and_stays_compact() -> None:
    from app.agents.prompts.openui_prompts import (
        CORE_OPENUI_COMPONENTS,
        OPENUI_COMPONENT_PROMPT,
        OPENUI_CORE_PROMPT,
        _extract_core_openui_spec,
    )

    assert len(CORE_OPENUI_COMPONENTS) == 18
    assert len(OPENUI_CORE_PROMPT) < 6_000
    full_sigs = {line.split(" - ", 1)[0] for line in OPENUI_COMPONENT_PROMPT.splitlines()}
    for name in CORE_OPENUI_COMPONENTS:
        matching = [line for line in OPENUI_CORE_PROMPT.splitlines() if line.startswith(f"{name}(")]
        assert len(matching) == 1, f"expected 1 signature line for {name}, got {len(matching)}"
        assert matching[0] in full_sigs, f"signature for {name} drifted from openui_generated.txt"

    with pytest.raises(ValueError, match="Missing core OpenUI component signature"):
        _extract_core_openui_spec("Stack(children: any[]) - Flex container")


def test_enable_openui_removed_from_settings() -> None:
    """Use AST parsing to avoid triggering the module-level get_settings() call, which requires live Infisical credentials."""
    import ast

    settings_path = _APP_ROOT / "app" / "config" / "settings.py"
    source = settings_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(settings_path))

    for node in ast.walk(tree):
        # Check annotated assignments (e.g. ENABLE_OPENUI: bool = True)
        if isinstance(node, ast.AnnAssign):
            target = node.target
            if isinstance(target, ast.Name) and target.id == "ENABLE_OPENUI":
                pytest.fail(
                    "ENABLE_OPENUI annotated field found in settings.py — it should have been removed"
                )
        # Check plain assignments (e.g. ENABLE_OPENUI = True)
        if isinstance(node, ast.Assign):
            for assigned in node.targets:
                if isinstance(assigned, ast.Name) and assigned.id == "ENABLE_OPENUI":
                    pytest.fail(
                        "ENABLE_OPENUI assignment found in settings.py — it should have been removed"
                    )
