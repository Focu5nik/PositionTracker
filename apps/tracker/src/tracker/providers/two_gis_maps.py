from .contract import ProviderNotImplementedError, SearchRequest, SearchResult


class TwoGisMapsProvider:
    def search(self, request: SearchRequest) -> SearchResult:
        raise ProviderNotImplementedError("2gis_maps")
