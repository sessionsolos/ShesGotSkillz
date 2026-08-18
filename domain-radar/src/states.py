"""Domain lifecycle states.

UNKNOWN exists so that a failed lookup can never be mistaken for AVAILABLE
(design principle 3: fail loud, not silent).
"""

AVAILABLE = "AVAILABLE"
DYING = "DYING"
EXPIRING_SOON = "EXPIRING_SOON"
REGISTERED = "REGISTERED"
UNKNOWN = "UNKNOWN"

ALL = (AVAILABLE, DYING, EXPIRING_SOON, REGISTERED, UNKNOWN)

# States worth waking someone up for.
CATCHABLE = (AVAILABLE, DYING)

# EPP statuses that mean the registry is unwinding the registration.
DYING_STATUSES = frozenset(
    {
        "pending delete",
        "pendingdelete",
        "redemption period",
        "redemptionperiod",
        "pending restore",
        "pendingrestore",
    }
)


def is_catchable(state: str) -> bool:
    return state in CATCHABLE
