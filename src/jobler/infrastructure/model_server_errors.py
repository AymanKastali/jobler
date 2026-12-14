"""The errors that mean the model server did not answer, shared by the chat and embedding wrappers.

A refused connection arrives as httpx's own transport error (the Ollama client wraps only some of
them, in ConnectionError), an HTTP error, such as the 404 of a model that is not pulled, as the
client's ResponseError, and an answer that outlasts the timeout as TimeoutError.
"""

import httpx
from ollama import ResponseError

UNREACHABLE_MODEL_ERRORS = (ConnectionError, httpx.TransportError, ResponseError, TimeoutError)
