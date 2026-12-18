"""Concurrent multi-source knowledge search with optional cross-encoder reranking."""

import asyncio
from dataclasses import replace
from typing import Optional

from sentence_transformers import CrossEncoder

from knowledge.reranker import rerank
from knowledge.sources.base import KnowledgeSource
from knowledge.types import KnowledgeMatch


def _apply_score_multipliers(
    ranked: list[KnowledgeMatch],
    sources: list[KnowledgeSource],
) -> list[KnowledgeMatch]:
    """Scale each ranked match by the multiplier of the source that found it.

    A source whose multiplier is 1 leaves its matches unchanged. When every
    source is 1, `ranked` itself is returned. The source name is
    ``KnowledgeMatch.source``, which each source sets on the matches it
    returns. Metadata is left unchanged.

    Args:
        ranked: Matches already ordered by rerank or raw similarity score.
        sources: Sources that produced `ranked`.

    Returns:
        `ranked` with each score multiplied by that source's
        `score_multiplier`. Order is unchanged.

    """
    multipliers = {source.name: source.score_multiplier for source in sources}
    if all(multiplier == 1.0 for multiplier in multipliers.values()):
        return ranked
    return [
        (
            match
            if (multiplier := multipliers.get(match.source or "", 1.0)) == 1.0
            else replace(match, score=match.score * multiplier)
        )
        for match in ranked
    ]


async def search_sources(
    sources: list[KnowledgeSource],
    prompt: str,
    reranker: Optional[CrossEncoder] = None,
    *,
    limit: Optional[int] = None,
) -> list[KnowledgeMatch]:
    """Search `sources` concurrently, rank the merge, then scale each score.

    Matches are merged as returned. Each source names itself on
    ``KnowledgeMatch.source``, and that name selects `score_multiplier`
    after ranking. Ranking uses the raw scores from `source.search`: the
    cross-encoder score when `reranker` is set, otherwise the similarity
    score. `limit` keeps the first matches in that ranked order.

    Args:
        sources: Knowledge sources to search together.
        prompt: Natural-language query forwarded to every source.
        reranker: Optional cross-encoder used to rerank the merged matches.
        limit: Maximum matches to return after ranking. ``None`` keeps all.

    Returns:
        Merged matches in ranked order, with scores scaled by each source's
        `score_multiplier`, truncated to `limit` when set.

    """
    results = await asyncio.gather(*(source.search(prompt) for source in sources))
    matches = [match for source_matches in results for match in source_matches]
    if reranker:
        ranked = await rerank(prompt, matches, reranker)
    else:
        ranked = sorted(matches, key=lambda match: match.score, reverse=True)
    weighted = _apply_score_multipliers(ranked, sources)
    if limit is None:
        return weighted
    return weighted[:limit]
