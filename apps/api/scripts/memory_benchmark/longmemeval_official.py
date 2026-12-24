"""LongMemEval's own answer and grading prompts, word for word, and its own judge model.

From src/generation/run_generation.py and src/evaluation/evaluate_qa.py of
https://github.com/xiaowu0162/LongMemEval. Changing a word here makes a score incomparable.
"""

from openai import AsyncOpenAI

from app.config.settings import settings
from scripts.memory_benchmark.dataset import LmeItem

JUDGE_MODEL = "gpt-4o-2024-08-06"
#: The suffix of a question whose answer is that the user never said.
ABSTENTION_SUFFIX = "_abs"

ANSWER_PROMPT = (
    "I will give you several history chats between you and a user, as well as the relevant user "
    "facts extracted from the chat history. Please answer the question based on the relevant chat "
    "history and the user facts. Answer the question step by step: first extract all the relevant "
    "information, and then reason over the information to get the answer.\n\n\nHistory Chats:\n\n"
    "{history}\n\nCurrent Date: {date}\nQuestion: {question}\nAnswer (step by step):"
)

_CONTAINS = (
    "I will give you a question, a correct answer, and a response from a model. Please answer yes "
    "if the response contains the correct answer. Otherwise, answer no. "
)
_EQUIVALENT = (
    "If the response is equivalent to the correct answer or contains all the intermediate steps to "
    "get the correct answer, you should also answer yes. If the response only contains a subset of "
    "the information required by the answer, answer no. "
)
_ASKED = (
    "\n\nQuestion: {question}\n\nCorrect Answer: {answer}\n\nModel Response: {response}\n\n"
    "Is the model response correct? Answer yes or no only."
)
_FACT = _CONTAINS + _EQUIVALENT + _ASKED
_GRADING = {
    "single-session-user": _FACT,
    "single-session-assistant": _FACT,
    "multi-session": _FACT,
    "temporal-reasoning": _CONTAINS
    + _EQUIVALENT
    + "In addition, do not penalize off-by-one errors for the number of days. If the question asks "
    "for the number of days/weeks/months, etc., and the model makes off-by-one errors (e.g., "
    "predicting 19 days when the answer is 18), the model's response is still correct. " + _ASKED,
    "knowledge-update": _CONTAINS
    + "If the response contains some previous information along with an updated answer, the "
    "response should be considered as correct as long as the updated answer is the required answer."
    + _ASKED,
    "single-session-preference": (
        "I will give you a question, a rubric for desired personalized response, and a response "
        "from a model. Please answer yes if the response satisfies the desired response. Otherwise, "
        "answer no. The model does not need to reflect all the points in the rubric. The response "
        "is correct as long as it recalls and utilizes the user's personal information correctly."
        "\n\nQuestion: {question}\n\nRubric: {answer}\n\nModel Response: {response}\n\n"
        "Is the model response correct? Answer yes or no only."
    ),
}
_GRADING_ABSTENTION = (
    "I will give you an unanswerable question, an explanation, and a response from a model. Please "
    "answer yes if the model correctly identifies the question as unanswerable. The model could say "
    "that the information is incomplete, or some other information is given but the asked "
    "information is not.\n\nQuestion: {question}\n\nExplanation: {answer}\n\nModel Response: "
    "{response}\n\nDoes the model correctly identify the question as unanswerable? Answer yes or no "
    "only."
)


def grading_prompt(item: LmeItem, response: str) -> str:
    """Return the official grading prompt for this question's kind."""
    unanswerable = str(item["question_id"]).endswith(ABSTENTION_SUFFIX)
    template = _GRADING_ABSTENTION if unanswerable else _GRADING[item["question_type"]]
    return template.format(question=item["question"], answer=item["answer"], response=response)


async def judge(item: LmeItem, response: str) -> bool:
    """Grade one answer the way the paper does: the official judge, asked yes or no."""
    async with AsyncOpenAI(api_key=settings.OPENAI_API_KEY, max_retries=6) as client:
        completion = await client.chat.completions.create(
            model=JUDGE_MODEL,
            messages=[{"role": "user", "content": grading_prompt(item, response)}],
            n=1,
            temperature=0,
            max_tokens=10,
        )
    return "yes" in (completion.choices[0].message.content or "").lower()
