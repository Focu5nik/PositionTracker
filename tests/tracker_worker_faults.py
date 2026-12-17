import os
import time
from pathlib import Path

from celery.exceptions import SoftTimeLimitExceeded
from tracker.check_delivery import worker as delivery_worker
from tracker.check_delivery.celery_app import app as app
from tracker.providers.contract import TemporaryProviderError
from tracker.providers.fake import FakeProvider
from tracker.providers.router import PROVIDERS

from apps.tracker_contract.catalog import CatalogCode


class FaultingProvider(FakeProvider):
    def search(self, request):
        mode = os.environ["POSITIONTRACKER_TEST_WORKER_FAULT"]
        calls = Path(os.environ["POSITIONTRACKER_TEST_CALLS"])
        first = not calls.exists()
        with calls.open("a", encoding="utf-8") as log:
            log.write(f"{os.getpid()}\n")
        if mode == "always-lost" or (mode == "lost" and first):
            os._exit(77)
        if mode == "temporary" and first:
            raise TemporaryProviderError("Simulated provider failure")
        if mode == "timeout" and first:
            try:
                time.sleep(8)
            except SoftTimeLimitExceeded:
                time.sleep(8)
        return super().search(request)


class AvailableQuota:
    def wait_seconds(self, catalog, queue_class):
        return 0.0


PROVIDERS[CatalogCode.FAKE_MAPS] = FaultingProvider
if os.environ.get("POSITIONTRACKER_TEST_WORKER_FAULT") == "temporary":
    delivery_worker.worker_quota = AvailableQuota
app.conf.worker_lost_wait = 0.5
