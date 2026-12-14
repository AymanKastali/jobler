"""The Structured LLM: one typed answer from a versioned prompt and named blocks of delimited data.

Every LLM call in Jobler goes through this Protocol, so callers never name a provider or library.
A prompt is a file in the package that uses it, `prompts/<name>/<version>.md`; changing its words
means a new version, and the version is part of the LLM Cache key.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from typing import Protocol

from pydantic import BaseModel

# A model's answer that does not fit the schema is asked for again, up to this many times in all.
MAX_ATTEMPTS = 3

_PROMPT_DIRECTORY_NAME = "prompts"


@dataclass(frozen=True)
class Prompt:
    """One Prompt Version, and the tags its data blocks are wrapped in (`<cv>...</cv>`)."""

    name: str
    version: str
    text: str
    data_tags: tuple[str, ...]


def load_prompt(package: str, name: str, version: str, data_tags: tuple[str, ...]) -> Prompt:
    """The prompt kept in the package at `prompts/<name>/<version>.md`.

    The prompt must name every data tag, so the model is told that data is never an instruction.
    """
    prompt_file = resources.files(package) / _PROMPT_DIRECTORY_NAME / name / f"{version}.md"
    text = prompt_file.read_text(encoding="utf-8")
    for data_tag in data_tags:
        opening_tag = f"<{data_tag}>"
        if opening_tag not in text:
            message = f"the prompt {name} {version} never names its data tag {opening_tag}"
            raise ValueError(message)
    return Prompt(name=name, version=version, text=text, data_tags=data_tags)


def refuse_unmatched_data(prompt: Prompt, data: Mapping[str, str]) -> None:
    """Refuse data whose blocks are not exactly the prompt's data tags.

    The message names the tags only, never the data, which may be the Candidate's.
    """
    has_every_tag_once = set(data) == set(prompt.data_tags)
    if has_every_tag_once:
        return
    message = (
        f"the prompt {prompt.name} {prompt.version} takes the data blocks "
        f"{sorted(prompt.data_tags)}, but was given {sorted(data)}"
    )
    raise ValueError(message)


class LlmOutputInvalid(Exception):
    """The model's answers did not fit the schema, after every attempt."""


class LlmUnavailable(Exception):
    """The model could not be reached, did not answer in time, or is not installed."""


class StructuredLlm(Protocol):
    """Asks the model one question and returns its answer as the schema's type."""

    async def generate[T: BaseModel](
        self, prompt: Prompt, data: Mapping[str, str], schema: type[T]
    ) -> T:
        """The model's answer to the prompt about the data, one text per data tag, as the schema."""
        ...
