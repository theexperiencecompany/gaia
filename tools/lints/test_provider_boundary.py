"""The provider-boundary rule: what it refuses, and the provider modules it leaves alone."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import provider_boundary
import pytest


def _details(tmp_path: Path, rel: str, source: str) -> list[str]:
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [violation.detail for violation in provider_boundary.check([path])]


@pytest.mark.parametrize(
    "source",
    [
        "from langchain_openai import ChatOpenAI\nllm = ChatOpenAI(model='m')\n",
        "from langchain_openai import ChatOpenAI as Wire\nllm = Wire(model='m')\n",
        "import langchain_openai\nllm = langchain_openai.ChatOpenAI(model='m')\n",
        "from langchain_openai.chat_models import base\nllm = base.ChatOpenAI(model='m')\n",
        "from langchain.chat_models import init_chat_model\nllm = init_chat_model('m')\n",
        "from langchain_google_genai import GoogleGenerativeAIEmbeddings as E\ne = E(model='m')\n",
        "from openai import AsyncOpenAI\nclient = AsyncOpenAI()\n",
        "import openai\nclient = openai.AsyncOpenAI()\n",
        "from google import genai\nclient = genai.Client()\n",
        "import anthropic\nclient = anthropic.AsyncAnthropic()\n",
        "from langchain_openai import ChatOpenAI\nclass Mine(ChatOpenAI):\n    pass\n",
        "from app.constants.llm import OPENAI_API_URL\nurl = OPENAI_API_URL\n",
        "url = 'https://openrouter.ai/api/v1/models'\n",
        "async def ask(c, base):\n    return await c.post(f'{base}/chat/completions')\n",
        "async def draw(c, base):\n    return await c.post(base + '/images/generations')\n",
    ],
)
def test_a_client_or_endpoint_outside_the_provider_modules_is_refused(
    tmp_path: Path, source: str
) -> None:
    assert len(_details(tmp_path, "app/services/helper.py", source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "from langchain_openai import ChatOpenAI\ndef f(m: object) -> bool:\n"
        "    return isinstance(m, ChatOpenAI)\n",
        "from app.agents.llm.recorded import ChatOpenAI\nllm = ChatOpenAI(model='m')\n",
        "import openai\nERRORS = (openai.RateLimitError, openai.APITimeoutError)\n",
        "import openai\nerror = openai.APITimeoutError(request=None)\n",
        "from google.genai.errors import APIError\ndef f(e: object) -> bool:\n"
        "    return isinstance(e, APIError)\n",
        '"""Posts to https://api.openai.com/v1/responses, as the docs say."""\n',
        "KEYS_PAGE = 'https://openrouter.ai/keys'\n",
        "HOST = 'api.openai.com'\n",
        "prefix = '/api/v1/embeddings/status'\n",
    ],
)
def test_types_errors_docs_and_recorded_clients_are_left_alone(tmp_path: Path, source: str) -> None:
    assert _details(tmp_path, "app/services/helper.py", source) == []


def test_even_a_provider_module_builds_the_recorded_class(tmp_path: Path) -> None:
    source = "from langchain_openai import ChatOpenAI\nllm = ChatOpenAI(model='m')\n"

    [detail] = _details(tmp_path, "app/agents/llm/client.py", source)

    assert detail == "builds langchain_openai.ChatOpenAI, whose calls no row records"


@pytest.mark.parametrize("module", sorted(provider_boundary.SUBCLASSING_MODULES))
def test_a_provider_module_may_correct_a_client_by_subclassing_it(
    tmp_path: Path, module: str
) -> None:
    source = (
        "from langchain_openai import ChatOpenAI\nclass Mine(ChatOpenAI):\n    pass\n"
        "recorded_call()\n"
    )

    assert _details(tmp_path, module, source) == []


_RAW = "from openai import AsyncOpenAI\nasync def ask():\n"


@pytest.mark.parametrize("module", sorted(provider_boundary.RAW_MODULES))
def test_a_raw_module_must_record_what_it_calls(tmp_path: Path, module: str) -> None:
    unrecorded = _RAW + "    return await AsyncOpenAI().images.generate()\n"
    recorded = (
        _RAW + "    async with recorded_call('m', None):\n"
        "        return await AsyncOpenAI().images.generate()\n"
    )

    # Two trees: the lints parse each path once per process.
    assert _details(tmp_path / "bare", module, unrecorded) == [
        "calls a provider and never opens recorded_call"
    ]
    assert _details(tmp_path / "recorded", module, recorded) == []


def test_every_module_the_rule_names_exists() -> None:
    """A renamed module would leave its exemption behind for whatever takes the path next."""
    app = Path(__file__).resolve().parents[2] / "apps/api"
    named = provider_boundary.RAW_MODULES | provider_boundary.SUBCLASSING_MODULES

    assert [module for module in sorted(named) if not (app / module).is_file()] == []


def test_a_file_outside_the_app_is_not_the_rules_business(tmp_path: Path) -> None:
    assert _details(tmp_path, "scripts/probe.py", "import openai\nc = openai.OpenAI()\n") == []
