"""Knowledge source settings for an agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from configuration import configuration
from constants import OKP_RAG_ID
from knowledge.sources.okp import OkpProductFilter
from models.api.requests import AGUIForwardedProps, QueryRequest
from models.api.requests.responses import ResponsesRequest
from responses.models import InputToolFileSearch, ToolChoiceAllowedTools


def _enabled_for_request(requested: list[str] | None, item_id: str) -> bool:
    """Return whether one configured id stays enabled for this request.

    ``None`` leaves every configured id enabled. An empty list disables every
    id. Otherwise an id stays enabled when it appears in the request.

    Parameters:
        requested: Ids from the query, or ``None`` when the field was omitted.
        item_id: Configured id being considered.

    Returns:
        ``True`` when the id should stay enabled.

    """
    if requested is None:
        return True
    return item_id in requested


def _configured_knowledge_ids() -> list[str]:
    """Return knowledge source ids declared in the loaded RAG configuration.

    Returns:
        BYOK store ids, plus any retrieval source id that is not already a
        store, such as OKP.

    """
    rag = configuration.rag
    ids = [store.rag_id for store in rag.byok.stores]
    retrieval_ids = [
        *rag.retrieval.inline.sources,
        *rag.retrieval.tool.sources,
    ]
    for source_id in retrieval_ids:
        if source_id not in ids:
            ids.append(source_id)
    return ids


def _allowlist_includes_file_search(entries: list[dict[str, Any]]) -> bool:
    """Return whether an allowed-tools list names file search.

    Args:
        entries: Rows from ``tool_choice.tools``.

    Returns:
        True when any row has ``type`` ``file_search``.

    """
    return any(entry.get("type") == "file_search" for entry in entries)


def _knowledge_selection_from_responses_request(
    request: ResponsesRequest,
) -> tuple[Optional[list[str]], Optional[int]]:
    """Resolve knowledge source ids and the file-search match cap.

    ``None`` ids leave every configured source enabled. An empty list
    disables every source.

    Omitted ``tools`` leave every source enabled unless ``tool_choice`` is
    an allowed-tools filter that does not include file search. An explicit
    tools list without a file search tool disables every source.

    Args:
        request: Incoming Responses request.

    Returns:
        Requested source ids and an optional ``max_num_results`` from the
        file search tool.

    """
    if request.tools is None:
        if isinstance(request.tool_choice, ToolChoiceAllowedTools) and (
            not _allowlist_includes_file_search(request.tool_choice.tools)
        ):
            return [], None
        return None, None

    file_search = next(
        (tool for tool in request.tools if isinstance(tool, InputToolFileSearch)),
        None,
    )
    if file_search is None:
        return [], None
    tool_max_matches = (
        file_search.max_num_results
        if "max_num_results" in file_search.model_fields_set
        else None
    )
    return list(file_search.vector_store_ids), tool_max_matches


@dataclass
class KnowledgeSourceSettings:
    """Settings for a knowledge source."""

    id: str
    enabled: bool = True


@dataclass
class OKPKnowledgeSourceSettings(KnowledgeSourceSettings):
    """Settings for an OKP knowledge source.

    Attributes:
        products: Product restrictions from the query. ``None`` leaves the
            registered source unrestricted.

    """

    products: Optional[list[OkpProductFilter]] = None


@dataclass
class KnowledgeSettings:
    """Settings for a knowledge source."""

    sources: list[KnowledgeSourceSettings] = field(default_factory=list)
    tool_max_matches: Optional[int] = None

    @classmethod
    def from_query_request(cls, request: QueryRequest) -> KnowledgeSettings:
        """Build knowledge source settings for every configured source.

        Parameters:
            request: Incoming query. ``vector_store_ids`` of ``None`` leaves
                every source enabled. An empty list disables every source.
                Otherwise only the named sources stay enabled.

        Returns:
            One knowledge source setting per configured source, with
            ``enabled`` set from the request. The OKP setting also carries
            ``request.okp_products``.

        """
        sources: list[KnowledgeSourceSettings] = []
        for source_id in _configured_knowledge_ids():
            enabled = _enabled_for_request(request.vector_store_ids, source_id)
            if source_id == OKP_RAG_ID:
                sources.append(
                    OKPKnowledgeSourceSettings(
                        id=source_id,
                        enabled=enabled,
                        products=request.okp_products,
                    )
                )
            else:
                sources.append(KnowledgeSourceSettings(id=source_id, enabled=enabled))
        return cls(sources=sources)

    @classmethod
    def from_responses_request(cls, request: ResponsesRequest) -> KnowledgeSettings:
        """Build knowledge source settings for every configured source.

        Parameters:
            request: Incoming Responses request. Omitted ``tools`` leaves
                every source enabled unless ``tool_choice`` is an
                allowed-tools filter that does not include file search.
                Otherwise only ids named by the file search tool stay
                enabled. A tools list with no file search tool disables
                every source. An explicit ``max_num_results`` on that tool
                sets ``tool_max_matches``. The model default is ignored so
                an omitted limit stays unset. ``okp_products`` is stored on
                the OKP source.

        Returns:
            One knowledge source setting per configured source, with
            ``enabled`` set from the request. The OKP setting also carries
            ``request.okp_products``.

        """
        requested, tool_max_matches = _knowledge_selection_from_responses_request(
            request
        )

        sources: list[KnowledgeSourceSettings] = []
        for source_id in _configured_knowledge_ids():
            enabled = _enabled_for_request(requested, source_id)
            if source_id == OKP_RAG_ID:
                sources.append(
                    OKPKnowledgeSourceSettings(
                        id=source_id,
                        enabled=enabled,
                        products=request.okp_products,
                    )
                )
            else:
                sources.append(KnowledgeSourceSettings(id=source_id, enabled=enabled))
        return cls(sources=sources, tool_max_matches=tool_max_matches)

    @classmethod
    def from_agui_request(cls, request: AGUIForwardedProps) -> KnowledgeSettings:
        """Build knowledge source settings for an AG-UI request.

        Parameters:
            request: Lightspeed options from the AG-UI request's
                ``forwardedProps``. ``vector_store_ids`` of ``None`` leaves
                every source enabled. An empty list disables every source.
                Otherwise only the named sources stay enabled.

        Returns:
            One knowledge source setting per configured source, with
            ``enabled`` set from the request. The OKP setting also carries
            ``request.okp_products``.

        """
        sources: list[KnowledgeSourceSettings] = []
        for source_id in _configured_knowledge_ids():
            enabled = _enabled_for_request(request.vector_store_ids, source_id)
            if source_id == OKP_RAG_ID:
                sources.append(
                    OKPKnowledgeSourceSettings(
                        id=source_id,
                        enabled=enabled,
                        products=request.okp_products,
                    )
                )
            else:
                sources.append(KnowledgeSourceSettings(id=source_id, enabled=enabled))
        return cls(sources=sources)
