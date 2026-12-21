import logging
from typing import Dict, Any, List, Optional
from .treatment_service import get_archived_stats, get_archived_cases

logger = logging.getLogger(__name__)


def mask_hn_last_4(hn: str) -> str:
    """Mask HN keeping only the last 4 digits for PDPA compliance."""
    if not hn:
        return "HN****"
    digits = "".join(c for c in hn if c.isdigit())
    if len(digits) <= 4:
        return f"HN****{digits}"
    return f"HN****{digits[-4:]}"


def format_gender(sex_val: Any) -> str:
    s = str(sex_val).strip().lower()
    if s in ("1", "ชาย", "male", "m"):
        return "ชาย"
    if s in ("2", "หญิง", "female", "f"):
        return "หญิง"
    return "ไม่ระบุ"


async def get_daily_dashboard_stats() -> Dict[str, Any]:
    """Delegate daily statistics to rtsas_dashboard (treated_patient_archive inside Docker)."""
    return await get_archived_stats()


async def get_daily_treated_cases(target_date: Optional[str] = None, treated_only: bool = False) -> List[Dict[str, Any]]:
    """Delegate daily case list to rtsas_dashboard (treated_patient_archive inside Docker)."""
    return await get_archived_cases(target_date=target_date, treated_only=treated_only)
