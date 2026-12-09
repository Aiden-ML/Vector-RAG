"""Vector Billing & Quota Engine reference module for Tree-sitter AST code ingestion demo."""

from dataclasses import dataclass


@dataclass(frozen=True)
class QuotaPolicy:
    tier: str
    max_requests_per_minute: int
    max_monthly_tokens: int
    allow_sql_gateway: bool = True


DEFAULT_POLICIES: dict[str, QuotaPolicy] = {
    "starter": QuotaPolicy(tier="starter", max_requests_per_minute=30, max_monthly_tokens=500_000),
    "enterprise": QuotaPolicy(
        tier="enterprise",
        max_requests_per_minute=300,
        max_monthly_tokens=20_000_000,
        allow_sql_gateway=True,
    ),
}


class VectorQuotaEvaluator:
    """Evaluates per-user token budgets and read-only SQL gateway eligibility."""

    def __init__(self, policies: dict[str, QuotaPolicy] | None = None) -> None:
        self._policies = policies or DEFAULT_POLICIES

    def check_budget(self, tier: str, used_tokens: int, requested_tokens: int) -> dict[str, object]:
        policy = self._policies.get(tier, self._policies["starter"])
        projected = used_tokens + max(requested_tokens, 0)
        remaining = max(policy.max_monthly_tokens - projected, 0)
        return {
            "tier": policy.tier,
            "allowed": projected <= policy.max_monthly_tokens,
            "remaining_tokens": remaining,
            "allow_sql_gateway": policy.allow_sql_gateway,
        }


def compute_citation_precision(valid_citations: int, invalid_citations: int) -> float:
    """Compute exact citation accuracy score in [0.0, 1.0]."""
    total = valid_citations + invalid_citations
    if total <= 0:
        return 0.0
    return round(valid_citations / total, 4)
