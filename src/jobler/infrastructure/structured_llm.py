"""The Structured LLM: one typed answer from a versioned prompt and some delimited data.

Every LLM call in Jobler goes through this Protocol, so callers never name a provider or library.
A prompt is a file in the package that uses it, `prompts/<name>/<version>.md`; changing its words
means a new version, and the version is part of the LLM Cache key.
"""

from dataclasses import dataclass
from importlib import resources
from typing import Protocol

from pydantic import BaseModel

# A model's answer that does not fit the schema is asked for again, up to this many times in all.
MAX_ATTEMPTS = 3

_PROMPT_DIRECTORY_NAME = "prompts"


@dataclass(frozen=True)
class Prompt:
    """One Prompt Version, and the name of the tags the data is wrapped in (`<cv>...</cv>`)."""

    name: str
    version: str
    text: str
    data_tag: str


def load_prompt(package: str, name: str, version: str, data_tag: str) -> Prompt:
    """The prompt kept in the package at `prompts/<name>/<version>.md`.

    The prompt must name its data tags, so the model is told the data there is never an instruction.
    """
    prompt_file = resources.files(package) / _PROMPT_DIRECTORY_NAME / name / f"{version}.md"
    text = prompt_file.read_text(encoding="utf-8")
    opening_tag = f"<{data_tag}>"
    if opening_tag not in text:
        message = f"the prompt {name} {version} never names its data tags, {opening_tag}"
        raise ValueError(message)
    return Prompt(name=name, version=version, text=text, data_tag=data_tag)


class LlmOutputInvalid(Exception):
    """The model's answers did not fit the schema, after every attempt."""


class LlmUnavailable(Exception):
    """The model could not be reached, did not answer in time, or is not installed."""


class StructuredLlm(Protocol):
    """Asks the model one question and returns its answer as the schema's type."""

    async def generate[T: BaseModel](self, prompt: Prompt, data: str, schema: type[T]) -> T:
        """The model's answer to the prompt about the data, validated against the schema."""
        ...
