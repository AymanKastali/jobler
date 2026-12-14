"""How a domain error becomes an HTTP error: each router keeps a table of error families."""

from fastapi import HTTPException

# What the Candidate is told for each error family: a status code and a detail. No detail repeats
# the Candidate's text or a Job's.
type ErrorResponses = dict[type[Exception], tuple[int, str]]

# Both the Profile draft and the Search ask the chat model, so both tell the Candidate this.
LLM_UNAVAILABLE_DETAIL = (
    "The model is unreachable. Check that Ollama is running and the model is pulled."
)


def http_error_for(error: Exception, responses: ErrorResponses) -> HTTPException:
    """The HTTP error of the first family in responses the error belongs to.

    A narrower error, such as a model that is not pulled, gets its family's answer.
    """
    for error_family, (status_code, detail) in responses.items():
        if isinstance(error, error_family):
            return HTTPException(status_code, detail)
    message = f"no response is defined for {type(error).__name__}"
    raise LookupError(message)
