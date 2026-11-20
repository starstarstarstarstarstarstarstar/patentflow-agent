"""Patent data providers and a factory that builds one from settings."""

from __future__ import annotations

from patentflow.config import Settings
from patentflow.providers.base import PatentProvider
from patentflow.providers.http import ProviderAuthError, ProviderError

PROVIDERS = ("offline", "uspto_bulk_xml", "uspto_odp", "patentsview")


def get_provider(settings: Settings, name: str | None = None) -> PatentProvider:
    name = (name or settings.provider).lower()
    if name == "offline":
        from patentflow.providers.offline import OfflineFixtureProvider

        return OfflineFixtureProvider(settings.offline_corpus)
    if name == "uspto_bulk_xml":
        from patentflow.providers.uspto_bulk import UsptoBulkXmlProvider

        return UsptoBulkXmlProvider(settings.bulk_index_path)
    if name == "uspto_odp":
        from patentflow.providers.uspto_odp import UsptoOdpProvider
        from patentflow.retrieval.index import CorpusIndex

        bulk = CorpusIndex(settings.bulk_index_path) if settings.bulk_index_path.exists() else None
        key = settings.uspto_odp_api_key.get_secret_value() if settings.uspto_odp_api_key else None
        return UsptoOdpProvider(
            base_url=settings.uspto_odp_base_url,
            api_key=key,
            timeout_s=settings.http_timeout_s,
            max_retries=settings.http_max_retries,
            requests_per_minute=settings.uspto_odp_requests_per_minute,
            cache_dir=settings.cache_dir / "odp",
            bulk_index=bulk,
        )
    if name == "uspto_file_wrapper":
        from patentflow.prosecution.run import FileWrapperProvider

        return FileWrapperProvider()
    if name == "patentsview":
        from patentflow.providers.uspto_odp import RetiredPatentsViewProvider

        return RetiredPatentsViewProvider()
    raise ProviderError(f"unknown provider {name!r}; choose one of {', '.join(PROVIDERS)}")


__all__ = ["PROVIDERS", "PatentProvider", "ProviderAuthError", "ProviderError", "get_provider"]
