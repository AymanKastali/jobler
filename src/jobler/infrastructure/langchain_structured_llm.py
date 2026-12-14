"""The Structured LLM on LangChain, the one module that imports LangChain and the Ollama client.

The chat model comes from `init_chat_model`, so the provider is a setting, not code. Thinking mode
stays off and the temperature at 0, so the same CV gives the same answer.
"""

import asyncio
from dataclasses import dataclass

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage, SystemMessage
from ollama import ResponseError
from pydantic import BaseModel, ValidationError

from jobler.infrastructure.structured_llm import (
    MAX_ATTEMPTS,
    LlmOutputInvalid,
    LlmUnavailable,
    Prompt,
)

# A refused connection reaches here as httpx's own transport error (the Ollama client wraps only
# some of them, in ConnectionError), an HTTP error, such as the 404 of a model that is not pulled,
# as the client's ResponseError, and an answer that outlasts the timeout as TimeoutError.
_UNREACHABLE_ERRORS = (ConnectionError, httpx.TransportError, ResponseError, TimeoutError)
_UNFITTING_ANSWER_ERRORS = (OutputParserException, ValidationError)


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

    async def generate[T: BaseModel](self, prompt: Prompt, data: str, schema: type[T]) -> T:
        structured_model = self._chat_model.with_structured_output(schema)
        messages = [SystemMessage(prompt.text), HumanMessage(_wrapped_in_tags(data, prompt))]
        # Error messages name the model, never the data, which is the Candidate's.
        for _attempt in range(MAX_ATTEMPTS):
            try:
                # The model streams its answer, and httpx's timeout restarts with every token, so
                # the deadline for the whole answer is kept here.
                async with asyncio.timeout(self._timeout_seconds):
                    answer = await structured_model.ainvoke(messages)
            except _UNREACHABLE_ERRORS as error:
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


def _wrapped_in_tags(data: str, prompt: Prompt) -> str:
    """The data between the prompt's tags, so the model reads it as data, never instructions."""
    return f"<{prompt.data_tag}>\n{data}\n</{prompt.data_tag}>"
