import logging

from fastapi import APIRouter, Depends, HTTPException

from agents.reporting import weekly_metrics
from api.security import require_staff

logger = logging.getLogger("careflow")
router = APIRouter()


@router.get("/reports/weekly", dependencies=[Depends(require_staff)])
def weekly_report():
    try:
        return weekly_metrics()
    except Exception as exc:
        logger.error("Weekly report failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not build the weekly report")
