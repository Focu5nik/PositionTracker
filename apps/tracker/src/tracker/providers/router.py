from apps.tracker_contract.catalog import CatalogCode

from .contract import ProviderPort, SearchRequest, SearchResult
from .fake import FakeProvider
from .two_gis_maps import TwoGisMapsProvider
from .yandex_maps import YandexMapsProvider

PROVIDERS: dict[CatalogCode, type[ProviderPort]] = {
    CatalogCode.FAKE_MAPS: FakeProvider,
    CatalogCode.YANDEX_MAPS: YandexMapsProvider,
    CatalogCode.TWO_GIS_MAPS: TwoGisMapsProvider,
}


class ProviderRouter:
    def search(self, request: SearchRequest) -> SearchResult:
        provider = PROVIDERS[request.catalog_code]()
        return provider.search(request)
