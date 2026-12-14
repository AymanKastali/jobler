"""Prompts are versioned files inside the package that uses them."""

import sys
from pathlib import Path

import pytest

from jobler.infrastructure.structured_llm import Prompt, load_prompt, refuse_unmatched_data

GREETING_TEXT = "Say hello to the person named between the <cv> tags.\n"


@pytest.fixture
def greeter_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An importable package `greeter` whose prompts the test writes."""
    (tmp_path / "greeter").mkdir()
    (tmp_path / "greeter" / "__init__.py").write_text("")
    monkeypatch.syspath_prepend(tmp_path)
    # Each test writes its own package, so none may reuse another test's imported one.
    monkeypatch.delitem(sys.modules, "greeter", raising=False)
    return tmp_path / "greeter"


def write_greeting_prompt(package: Path, text: str) -> None:
    prompt_directory = package / "prompts" / "greeting"
    prompt_directory.mkdir(parents=True)
    (prompt_directory / "v1.md").write_text(text)


def test_a_prompt_is_read_from_its_package_file(greeter_package: Path) -> None:
    write_greeting_prompt(greeter_package, GREETING_TEXT)

    prompt = load_prompt("greeter", "greeting", "v1", data_tags=("cv",))

    assert prompt == Prompt("greeting", "v1", GREETING_TEXT, ("cv",))


def test_a_prompt_that_never_names_its_data_tags_is_refused(greeter_package: Path) -> None:
    write_greeting_prompt(greeter_package, "Say hello to the person in the data.\n")

    with pytest.raises(ValueError, match="<cv>"):
        load_prompt("greeter", "greeting", "v1", data_tags=("cv",))


def test_a_prompt_missing_any_of_its_data_tags_is_refused(greeter_package: Path) -> None:
    write_greeting_prompt(greeter_package, "Compare the <profile> with the posting.\n")

    with pytest.raises(ValueError, match="<job>"):
        load_prompt("greeter", "greeting", "v1", data_tags=("profile", "job"))


def test_data_whose_tags_differ_from_the_prompts_is_refused() -> None:
    prompt = Prompt("judge", "v1", "Read <profile> and <job>.", ("profile", "job"))

    with pytest.raises(ValueError, match="profile"):
        refuse_unmatched_data(prompt, {"job": "SECRET posting"})
