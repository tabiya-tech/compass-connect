"""
The prompts of the two LLM stages, built from a pinned flow bundle and nothing else.

No module in this package contains flow-specific text: every topic, experience type, rule and local
term is read from the bundle, so a new flow needs a new YAML file and no prompt code.

A system prompt is session-static (spec section 6.1): it is built once per bundle and reused for every
turn of every session that pinned the same specs, which is what lets a provider serve it from its
prefix cache. :func:`cached_by_bundle` is the small cache that guarantees it.
"""
from typing import Callable

from app.conversation_flows.config.loader import FlowBundle

BundleCacheKey = tuple[str, str, str]
"""``(flow_hash, experience_types_hash, region_context_hash)``: the identity of a pinned bundle."""


def bundle_cache_key(bundle: FlowBundle) -> BundleCacheKey:
    """The content hashes that identify ``bundle``. Two bundles with the same key build the same prompt."""
    return bundle.flow.hash, bundle.experience_types.hash, bundle.region_context.hash


def cached_by_bundle(builder: Callable[[FlowBundle], str]) -> Callable[[FlowBundle], str]:
    """
    Memoize a system-prompt builder on the content hashes of its bundle.

    A :class:`~app.conversation_flows.config.loader.FlowBundle` cannot be an ``lru_cache`` key, because
    a region context carries a glossary dict and so is not hashable. Its hashes are the better key
    anyway: they are exactly what a session pins.

    The cache is unbounded on purpose. A deployment only ever loads the handful of bundles its spec
    files describe, and a changed spec file is only picked up after a restart.
    """
    cache: dict[BundleCacheKey, str] = {}

    def cached(bundle: FlowBundle) -> str:
        key = bundle_cache_key(bundle)
        prompt = cache.get(key)
        if prompt is None:
            prompt = builder(bundle)
            cache[key] = prompt
        return prompt

    cached.cache_clear = cache.clear  # type: ignore[attr-defined]  # mirrors functools.lru_cache, for tests
    cached.__doc__ = builder.__doc__
    cached.__name__ = builder.__name__
    return cached
