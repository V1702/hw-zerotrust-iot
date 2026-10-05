"""Response-time SLA monitoring for the defense system (Task 8.3).

SLA targets (time to *initiate* a response):
    LOW / MEDIUM : <= 500 ms
    HIGH         : <= 200 ms
    CRITICAL     : <= 100 ms
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from loguru import logger

SLA_THRESHOLDS_MS = {
    "LOW": 500.0,
    "MEDIUM": 500.0,
    "HIGH": 200.0,
    "CRITICAL": 100.0,
}


@dataclass
class SLAResult:
    alert_id: str
    severity: str
    response_time_ms: float
    sla_threshold_ms: float
    compliant: bool
    timestamp: float = field(default_factory=time.time)
    #: R1: the enforcement itself FAILED (not merely slow). Never compliant.
    failed: bool = False


@dataclass
class SLAViolation:
    alert_id: str
    severity: str
    response_time_ms: float
    sla_threshold_ms: float
    over_by_ms: float
    timestamp: float = field(default_factory=time.time)


@dataclass
class SLAReport:
    total: int
    compliant: int
    violations: int
    compliance_rate: float
    by_severity: dict
    avg_response_ms: float
    failed: int = 0

    def to_dict(self) -> dict:
        return {"total": self.total, "compliant": self.compliant,
                "violations": self.violations, "failed": self.failed,
                "compliance_rate": self.compliance_rate,
                "by_severity": self.by_severity,
                "avg_response_ms": self.avg_response_ms}


class SLAMonitor:
    def __init__(self):
        self._results: list[SLAResult] = []
        self._violations: list[SLAViolation] = []

    def record_response(self, alert_id: str, response_time_ms: float,
                        severity: str, success: bool = True) -> SLAResult:
        threshold = SLA_THRESHOLDS_MS.get(severity.upper(), 500.0)
        compliant = bool(success) and response_time_ms <= threshold
        result = SLAResult(alert_id, severity.upper(), float(response_time_ms),
                           threshold, compliant, failed=not success)
        self._results.append(result)
        if not compliant:
            v = SLAViolation(alert_id, severity.upper(), float(response_time_ms),
                             threshold, round(response_time_ms - threshold, 3))
            self._violations.append(v)
            logger.warning(f"SLA VIOLATION: {severity} response {response_time_ms:.1f}ms "
                           f"> {threshold:.0f}ms (alert={alert_id})")
        return result

    def check_sla_compliance(self, last_n: int = 100) -> SLAReport:
        window = self._results[-last_n:]
        total = len(window)
        compliant = sum(1 for r in window if r.compliant)
        violations = total - compliant
        by_sev: dict[str, dict] = {}
        for r in window:
            d = by_sev.setdefault(r.severity, {"total": 0, "compliant": 0})
            d["total"] += 1
            d["compliant"] += int(r.compliant)
        avg = (sum(r.response_time_ms for r in window) / total) if total else 0.0
        return SLAReport(
            total=total, compliant=compliant, violations=violations,
            compliance_rate=(compliant / total) if total else 1.0,
            by_severity=by_sev, avg_response_ms=round(avg, 3),
            failed=sum(1 for r in window if r.failed),
        )

    def get_results(self) -> list[SLAResult]:
        return list(self._results)

    def get_sla_violations(self) -> list[SLAViolation]:
        return list(self._violations)

    def reset(self) -> None:
        self._results.clear()
        self._violations.clear()
