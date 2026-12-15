from django.db import transaction
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect


@method_decorator([transaction.non_atomic_requests, never_cache], name="dispatch")
class MonitoringView(View):
    pass


@method_decorator(
    [transaction.non_atomic_requests, never_cache, csrf_protect], name="dispatch"
)
class MonitoringWriteView(View):
    pass
