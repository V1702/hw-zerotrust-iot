"""Read-only operational metrics (Workstream D5).

Exposes the counters ``MonitoringPipeline`` already maintains in ``_stats``
plus the resolved ``core.model_registry.describe()`` configuration. Format is
**JSON**, not Prometheus text: the values an operator needs here include
non-numeric configuration (model version, backend, raw front-end source) that
Prometheus would force into labels or drop, and nothing in this deployment
scrapes Prometheus today.

**This route introduces no state.** It reads what the live pipeline has
already recorded. If monitoring was never armed it reports that plainly rather
than constructing a pipeline as a side effect -- a metrics endpoint that
changes what it measures is not a metrics endpoint.
"""
from fastapi import APIRouter

router = APIRouter()


@router.get("")
@router.get("/")
async def metrics() -> dict:
    """Live counters plus the resolved model configuration."""
    from core.model_registry import describe
    from gateway.startup import check_pki, get_monitoring_pipeline

    payload: dict = {"config": describe()}
    # Days-to-expiry (§2.7 P4). The payload is already JSON and additive, so
    # this is the one-liner the plan allowed for; it reuses check_pki() rather
    # than re-deriving expiry, so /ready and /metrics cannot disagree. The
    # route is authenticated, which is why reporting subject CNs here is fine.
    payload["pki"] = check_pki()

    pipeline = get_monitoring_pipeline()
    if pipeline is None:
        payload["monitoring"] = {
            "armed": False,
            "detail": "start_monitoring() has not run; counters unavailable",
        }
        return payload

    system = pipeline.get_system_stats()
    payload["monitoring"] = {"armed": True, **system}
    payload["devices"] = {
        device_id: pipeline.get_device_stats(device_id)
        for device_id in list(pipeline._stats.keys())
    }
    return payload
