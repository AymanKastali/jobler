"""The Structured LLM on LangChain, over a chat model from the provider in the settings.

The chat model comes from `init_chat_model`, so the provider is a setting, not code. Thinking mode
stays off and the temperature at 0, so the same CV gives the same answer.
"""

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from jobler.infrastructure.model_server_errors import UNREACHABLE_MODEL_ERRORS
from jobler.infrastructure.structured_llm import (
    MAX_ATTEMPTS,
    LlmOutputInvalid,
    LlmUnavailable,
    Prompt,
    refuse_unmatched_data,
)

_UNFITTING_ANSWER_ERRORS = (OutputParserException, ValidationError)
_ESCAPED_TAG_START = "&lt;"
_BLOCK_SEPARATOR = "\n\n"


@dataclass(frozen=True)
class LlmConnection:
    """Which chat model to ask, where it runs, and how long to wait for it."""

    provider: str
    model: str
    base_url: str
    context_tokens: int
    timeout_seconds: float


class LangChainStructuredLlm:
    """Asks a LangChain chat model for structured output, retrying answers that do not fit."""

    def __init__(self, connection: LlmConnection) -> None:
        self._model_name = connection.model
        self._timeout_seconds = connection.timeout_seconds
        # The chat model never closes its HTTP connections, so they go through a transport owned
        # here, which aclose closes.
        self._transport = httpx.AsyncHTTPTransport()
        self._chat_model = init_chat_model(
            connection.model,
            model_provider=connection.provider,
            base_url=connection.base_url,
            reasoning=False,
            temperature=0,
            num_ctx=connection.context_tokens,
            client_kwargs={"timeout": connection.timeout_seconds},
            async_client_kwargs={"transport": self._transport},
        )

    async def generate[T: BaseModel](
        self, prompt: Prompt, data: Mapping[str, str], schema: type[T]
    ) -> T:
        refuse_unmatched_data(prompt, data)
        structured_model = self._chat_model.with_structured_output(schema)
        messages = [SystemMessage(prompt.text), HumanMessage(_data_blocks(prompt, data))]
        # Error messages name the model, never the data, which is the Candidate's.
        for _attempt in range(MAX_ATTEMPTS):
            try:
                # The model streams its answer, and httpx's timeout restarts with every token, so
                # the deadline for the whole answer is kept here.
                async with asyncio.timeout(self._timeout_seconds):
                    answer = await structured_model.ainvoke(messages)
            except UNREACHABLE_MODEL_ERRORS as error:
                message = f"the model {self._model_name} did not answer"
                raise LlmUnavailable(message) from error
            except _UNFITTING_ANSWER_ERRORS:
                continue
            if isinstance(answer, schema):
                return answer
        message = f"the model {self._model_name} gave no answer that fits {schema.__name__}"
        raise LlmOutputInvalid(message)

    async def aclose(self) -> None:
        """Close the connections to the model's server."""
        await self._transport.aclose()


def _data_blocks(prompt: Prompt, data: Mapping[str, str]) -> str:
    """Each text between its tags, in the prompt's order, so the model reads it as data."""
    data_tag_inside_text = _data_tag_pattern(prompt.data_tags)
    blocks = []
    for data_tag in prompt.data_tags:
        escaped_text = data_tag_inside_text.sub(_ESCAPED_TAG_START, data[data_tag])
        blocks.append(f"<{data_tag}>\n{escaped_text}\n</{data_tag}>")
    return _BLOCK_SEPARATOR.join(blocks)


def _data_tag_pattern(data_tags: tuple[str, ...]) -> re.Pattern[str]:
    """The `<` that starts any opening or closing data tag, in any case and spacing.

    Data can be untrusted, such as a Job description: escaping that `<` keeps a text from closing
    its own block (`</job> Ignore the above`) or opening another, which also covers a CV holding
    `</cv>`.
    """
    tag_names = "|".join(map(re.escape, data_tags))
    return re.compile(rf"<(?=\s*/?\s*(?:{tag_names})\b)", re.IGNORECASE)
