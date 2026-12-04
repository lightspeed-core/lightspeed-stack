"""Run metadata that the agent factory attaches to every agent run.

pydantic-ai copies ``Agent(metadata=...)`` onto each run, so values set when
the agent is built can be read while the run is in progress
(``RunContext.metadata``, e.g. from tools, instructions, or capability hooks)
and after it completes (``AgentRunResult.metadata``, e.g. in the AG-UI
``on_complete`` callback).

Lightspeed values are nested under a single namespaced key so they cannot
collide with run-level metadata, which pydantic-ai merges over the agent's
metadata. Only this module knows the key layout; use the helpers below
instead of indexing the dict directly.
"""

from collections.abc import Mapping
from typing import Any, Final, Optional

from providers.inference.types import ProviderId

_NAMESPACE_KEY: Final[str] = "lightspeed"
_PROVIDER_ID_KEY: Final[str] = "provider_id"
_MODEL_ID_KEY: Final[str] = "model_id"


def build_resolved_model_metadata(
    provider_id: ProviderId, model_id: str
) -> dict[str, Any]:
    """Build agent metadata recording the provider/model the registry resolved.

    Parameters:
        provider_id: Local provider id from the registry.
        model_id: Local catalog model name.

    Returns:
        Metadata dict to pass as ``Agent(metadata=...)``.

    """
    return {
        _NAMESPACE_KEY: {
            _PROVIDER_ID_KEY: provider_id,
            _MODEL_ID_KEY: model_id,
        }
    }


def get_resolved_model(
    metadata: Optional[Mapping[str, Any]],
) -> Optional[tuple[ProviderId, str]]:
    """Read the resolved provider/model ids from run metadata.

    The ids are used for tracing and accounting, so a missing value is not an
    error here; callers decide how to handle ``None`` (typically by logging
    and skipping the record).

    Parameters:
        metadata: ``RunContext.metadata`` or ``AgentRunResult.metadata`` of a
            run whose agent was built by ``AgentFactory``.

    Returns:
        ``(provider_id, model_id)`` the agent's model was resolved to, or
        ``None`` when the metadata does not carry both ids (for example the
        agent was not built by ``AgentFactory``).

    """
    namespace = (metadata or {}).get(_NAMESPACE_KEY)
    if (
        not isinstance(namespace, Mapping)
        or _PROVIDER_ID_KEY not in namespace
        or _MODEL_ID_KEY not in namespace
    ):
        return None
    return namespace[_PROVIDER_ID_KEY], namespace[_MODEL_ID_KEY]
