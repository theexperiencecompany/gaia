"""Workflow generation template."""

from langchain_core.prompts import PromptTemplate

from app.agents.prompts.workflow_prompts import WORKFLOW_GENERATION_USER_TEMPLATE

# Dynamic user-message template only; static generation instructions live in
# WORKFLOW_GENERATION_SYSTEM_PROMPT so OpenAI 12h prompt caching shares one
# byte-identical prefix across every user and workflow.
WORKFLOW_GENERATION_TEMPLATE = PromptTemplate(
    input_variables=[
        "description",
        "title",
        "trigger_context",
        "tools",
        "categories",
    ],
    template=WORKFLOW_GENERATION_USER_TEMPLATE,
)
