"""Domain exceptions, translated to HTTP responses in :mod:`main`."""


class RagError(Exception):
    """Base class for all application errors."""


class UnsupportedFileTypeError(RagError):
    """The uploaded file has an extension we cannot ingest."""


class FileTooLargeError(RagError):
    """The uploaded file exceeds the configured size limit."""


class CorruptDocumentError(RagError):
    """The file is damaged, password-protected or otherwise unreadable."""


class DuplicateDocumentError(RagError):
    """An identical file has already been uploaded."""


class EmptyDocumentError(RagError):
    """No text could be extracted from the uploaded file."""


class InvalidChunkingError(RagError):
    """Chunk size / overlap combination is invalid."""


class DocumentNotFoundError(RagError):
    """The requested document does not exist."""


class ConversationNotFoundError(RagError):
    """The requested conversation does not exist."""


class WebSearchError(RagError):
    """The web search provider failed or is unreachable."""


class ModelNotFoundError(RagError):
    """The requested Ollama model is not available locally."""


class OllamaUnavailableError(RagError):
    """The Ollama server cannot be reached."""


class OllamaTimeoutError(RagError):
    """Ollama accepted the request but stayed silent for too long."""


class OllamaResponseError(RagError):
    """Ollama answered with an error (e.g. the model does not fit in memory)."""


class EmbeddingDimensionError(RagError):
    """The embedding model returns vectors of a different length than configured."""


class QuestionTooLongError(RagError):
    """The question alone does not fit in the model's context window."""
