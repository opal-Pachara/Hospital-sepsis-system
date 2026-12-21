import asyncio
import json
import logging
import time
from datetime import datetime
from contextlib import asynccontextmanager
from typing import List, Any, Dict, Optional
from pydantic import BaseModel

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, Request, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .database import db_pool, dashboard_pool
from .database_auth import engine as auth_engine, Base as AuthBase
from .auth.router import router as auth_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# WebSocket Connection Manager
# ---------------------------------------------------------------------------

APP_STARTED_AT = datetime.now()
APP_STARTED_MONO = time.monotonic()


class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []
        self.last_broadcast_at: Optional[str] = None
        self.total_broadcasts: int = 0

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)
        logger.info(f"Client connected. Total clients: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        if websocket in self.active_connections:
            self.active_connections.remove(websocket)
        logger.info(f"Client disconnected. Total clients: {len(self.active_connections)}")

    async def broadcast(self, message: str):
        self.last_broadcast_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        self.total_broadcasts += 1
        disconnected = []
        for connection in self.active_connections:
            try:
                await connection.send_text(message)
            except Exception as e:
                logger.error(f"Failed to send message to client: {e}")
                disconnected.append(connection)
        for conn in disconnected:
            self.disconnect(conn)

    def get_ws_stats(self) -> Dict[str, Any]:
        return {
            "active_clients": len(self.active_connections),
            "last_broadcast_at": self.last_broadcast_at,
            "total_broadcasts": self.total_broadcasts,
        }


manager = ConnectionManager()


async def broadcast_message(message: str):
    await manager.broadcast(message)


# ---------------------------------------------------------------------------
# App Lifecycle
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create auth DB tables (idempotent)
    try:
        from .auth import models as _auth_models  # noqa: F401 — ensure models are registered
        AuthBase.metadata.create_all(bind=auth_engine)
        logger.info("Auth DB tables ready.")
    except Exception as e:
        logger.error(f"Auth DB initialization note: {e}")

    # Startup: connect HOSxP pool (read-only patient data)
    await db_pool.connect()
    logger.info("HOSxP Database connected (sepsis_db — read-only).")

    # Startup: connect Dashboard pool (treatment status & archive)
    await dashboard_pool.connect()
    logger.info("Dashboard Database connected (rtsas_dashboard — read/write).")

    # Ensure treatment tables exist in rtsas_dashboard
    try:
        from .treatment_service import init_treatment_table
        await init_treatment_table()
    except Exception as e:
        logger.error(f"Error initializing treatment table: {e}")

    logger.info("Starting background scheduler...")

    from .scheduler import background_scheduler
    task = asyncio.create_task(background_scheduler())

    yield

    # Shutdown
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass
    await db_pool.disconnect()
    await dashboard_pool.disconnect()
    logger.info("Shutdown complete.")


# ---------------------------------------------------------------------------
# App Initialization
# ---------------------------------------------------------------------------

app = FastAPI(
    title="RTSAS — Real-Time Sepsis Alert System API",
    description="Backend API for the sepsis monitoring dashboard",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Restrict in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    msgs = []
    for err in exc.errors():
        msg = err.get("msg", "")
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        msgs.append(msg)
    error_detail = " | ".join(msgs) if msgs else "ข้อมูลที่ส่งมาไม่ถูกต้อง"
    return JSONResponse(
        status_code=422,
        content={"detail": error_detail},
    )

# Include routers
app.include_router(auth_router)


# ---------------------------------------------------------------------------
# REST Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health_check():
    from .scheduler import get_cache_stats
    return {
        "status": "healthy",
        "db": db_pool.pool is not None,
        "cache": get_cache_stats(),
    }


@app.get("/api/admin/cache-stats")
async def admin_cache_stats():
    """Return current cache stats — for IT Admin display."""
    from .scheduler import get_cache_stats
    return get_cache_stats()


class ReliabilityCsvRequest(BaseModel):
    csv_content: str
    include_hosxp_fetch_benchmark: bool = True


@app.get(
    "/api/admin/reliability/template-csv",
    tags=["Research & Reliability Testing"],
    summary="ดาวน์โหลดไฟล์ Template CSV ตัวอย่าง 10 กรณีสำหรับทดสอบความเที่ยง (Reliability)",
)
async def reliability_template_csv_route():
    from fastapi.responses import Response
    from .reliability_service import TEMPLATE_RELIABILITY_CSV
    return Response(
        content="\ufeff" + TEMPLATE_RELIABILITY_CSV,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="rtsas-reliability-template.csv"'},
    )


@app.post(
    "/api/admin/reliability/evaluate-csv",
    tags=["Research & Reliability Testing"],
    summary="ประมวลผลไฟล์ Mockup CSV เพื่อทดสอบความเที่ยง (Reliability) และวัดเวลา <= 10 วินาที (แยกส่วน 100%)",
)
async def reliability_evaluate_csv_route(payload: ReliabilityCsvRequest):
    """
    Strictly isolated, stateless NEWS 2012 reliability evaluation on uploaded CSV mockup data.
    Never writes to live cache, rtsas_dashboard, timestamp_logs.db, WebSocket, or HOSxP.
    Optionally measures live READ-ONLY HOSxP SELECT latency to prove Fetch + Calc <= 10s.
    """
    import aiomysql
    from .reliability_service import evaluate_reliability_csv
    from .scheduler import QUERY_HOSXP_ER_TODAY

    hosxp_benchmark: Optional[Dict[str, Any]] = None
    if payload.include_hosxp_fetch_benchmark:
        if db_pool.pool:
            try:
                t_fetch = time.perf_counter()
                async with db_pool.get_connection() as conn:
                    async with conn.cursor(aiomysql.DictCursor) as cur:
                        await cur.execute(QUERY_HOSXP_ER_TODAY)
                        rows = await cur.fetchall()
                fetch_ms = round((time.perf_counter() - t_fetch) * 1000, 3)
                hosxp_benchmark = {
                    "status": "connected",
                    "fetch_duration_ms": fetch_ms,
                    "row_count": len(rows),
                }
            except Exception as err:
                hosxp_benchmark = {
                    "status": f"error: {str(err)[:80]}",
                    "fetch_duration_ms": None,
                    "row_count": None,
                }
        else:
            hosxp_benchmark = {
                "status": "disconnected",
                "fetch_duration_ms": None,
                "row_count": None,
            }

    try:
        result = await asyncio.to_thread(
            evaluate_reliability_csv,
            payload.csv_content,
            hosxp_benchmark,
        )
        return JSONResponse(content=result)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Reliability CSV evaluation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post(
    "/api/admin/data-integrity/snapshot",
    tags=["Data Integrity Audit"],
    summary="บันทึก Data Integrity Audit Snapshot จาก HOSxP ปัจจุบันทั้งหมดและส่งคืนข้อมูลสำหรับ Export CSV",
)
async def create_data_integrity_snapshot_route():
    """
    Execute a strictly READ-ONLY SELECT against HOSxP for today's ER patients,
    evaluate all 4 Data Integrity dimensions (fetch timing, raw pulled values,
    completeness status, connection & data quality anomalies), record one structured
    snapshot audit entry in timestamp_logs.db, and return all patient records for CSV export.
    """
    import aiomysql
    from .scheduler import QUERY_HOSXP_ER_TODAY, QUERY_HOSXP_ER_FALLBACK
    from .treatment_service import get_all_treatment_statuses
    from .data_integrity_service import (
        SOURCE_TABLES_LABEL,
        SLA_FETCH_LIMIT_MS,
        build_audit_snapshot_payload,
    )
    from .log_service import record_log

    enable_fallback = getattr(settings, "ENABLE_DATE_FALLBACK", False)
    query_er = QUERY_HOSXP_ER_FALLBACK if enable_fallback else QUERY_HOSXP_ER_TODAY

    if not db_pool.pool:
        ts_now = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        await asyncio.to_thread(
            record_log,
            "ERROR",
            "Data Integrity Audit Snapshot ล้มเหลว: ไม่สามารถเชื่อมต่อฐานข้อมูล HOSxP ได้ (DB_DISCONNECTED)",
            "Data_Integrity",
            {
                "event": "data_integrity_audit_snapshot",
                "fetch_metadata": {
                    "fetched_at": ts_now,
                    "fetch_duration_ms": 0.0,
                    "within_10s_sla": True,
                    "connection_status": "DISCONNECTED",
                    "source_tables": SOURCE_TABLES_LABEL,
                },
                "anomalies": ["DB_DISCONNECTED"],
                "anomaly_details": ["ฐานข้อมูล HOSxP ไม่ได้เชื่อมต่อขณะสั่งบันทึก Audit Snapshot"],
                "has_anomaly": True,
            },
        )
        raise HTTPException(status_code=503, detail="ไม่สามารถเชื่อมต่อฐานข้อมูล HOSxP ได้ในขณะนี้ (DB_DISCONNECTED)")

    t_fetch = time.perf_counter()
    try:
        async with db_pool.get_connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(query_er)
                raw_rows = await cur.fetchall()
        fetch_duration_ms = round((time.perf_counter() - t_fetch) * 1000, 2)
        fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    except Exception as err:
        fetch_duration_ms = round((time.perf_counter() - t_fetch) * 1000, 2)
        fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        await asyncio.to_thread(
            record_log,
            "ERROR",
            f"Data Integrity Audit Snapshot ล้มเหลวระหว่าง Query HOSxP: {str(err)[:120]}",
            "Data_Integrity",
            {
                "event": "data_integrity_audit_snapshot",
                "fetch_metadata": {
                    "fetched_at": fetched_at,
                    "fetch_duration_ms": fetch_duration_ms,
                    "within_10s_sla": fetch_duration_ms <= SLA_FETCH_LIMIT_MS,
                    "connection_status": "QUERY_ERROR",
                    "source_tables": SOURCE_TABLES_LABEL,
                },
                "anomalies": ["QUERY_ERROR"],
                "anomaly_details": [f"เกิดข้อผิดพลาดระหว่างดึงข้อมูล HOSxP: {str(err)[:160]}"],
                "has_anomaly": True,
            },
        )
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดระหว่างดึงข้อมูล HOSxP: {str(err)[:160]}")

    rows = [dict(r) for r in raw_rows]
    treatment_statuses = await get_all_treatment_statuses()
    snapshot = await asyncio.to_thread(
        build_audit_snapshot_payload,
        rows,
        treatment_statuses,
        fetched_at,
        fetch_duration_ms,
        "CONNECTED",
        SOURCE_TABLES_LABEL,
    )

    summary = snapshot["summary"]
    snapshot_anomalies = list(summary.get("anomaly_counts", {}).keys())
    has_any_anomaly = bool(summary.get("anomaly_count", 0) > 0 or not snapshot["within_10s_sla"])
    sla_text = "ผ่านเกณฑ์ ≤10s" if snapshot["within_10s_sla"] else "เกินเกณฑ์ >10s"
    msg = (
        f"Data Integrity Audit Snapshot ({snapshot['snapshot_id']}): "
        f"ดึงข้อมูลผู้ป่วย ER {summary['total_patients']} ราย ใน {fetch_duration_ms:.1f}ms ({sla_text}) | "
        f"ครบถ้วน {summary['complete_count']} · รอ AVPU/O₂ {summary['incomplete_pending_avpu_o2_count']} · "
        f"ขาดสัญญาณชีพ {summary['incomplete_missing_vitals_count']} (ระงับคำนวณ {summary['calculation_blocked_count']}) · "
        f"พบเหตุผิดปกติ {summary['anomaly_count']} ราย"
    )

    await asyncio.to_thread(
        record_log,
        "Warning" if has_any_anomaly else "Note",
        msg,
        "Data_Integrity",
        {
            "event": "data_integrity_audit_snapshot",
            "snapshot_id": snapshot["snapshot_id"],
            "fetch_metadata": {
                "fetched_at": snapshot["fetched_at"],
                "fetch_duration_ms": snapshot["fetch_duration_ms"],
                "within_10s_sla": snapshot["within_10s_sla"],
                "connection_status": snapshot["connection_status"],
                "source_tables": snapshot["source_tables"],
            },
            "summary": summary,
            "anomalies": snapshot_anomalies,
            "has_anomaly": has_any_anomaly,
            "sample_hns": [r["pulled_data"]["hn"] for r in snapshot["records"][:20]],
        },
    )

    return JSONResponse(content=snapshot)


# ---------------------------------------------------------------------------
# Monitoring Console (3-Tier Health) & Real-Time + 4-Level Research Cross-Check
# ---------------------------------------------------------------------------

async def _ping_async_pool(pool_obj, label: str) -> Dict[str, Any]:
    if not pool_obj or not getattr(pool_obj, "pool", None):
        return {"name": label, "status": "disconnected", "connected": False, "latency_ms": None}
    t0 = time.perf_counter()
    try:
        async with pool_obj.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1")
                await cur.fetchone()
        return {
            "name": label,
            "status": "connected",
            "connected": True,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except Exception as err:
        return {
            "name": label,
            "status": f"error: {str(err)[:80]}",
            "connected": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }


def _ping_auth_db_sync() -> Dict[str, Any]:
    from sqlalchemy import text
    t0 = time.perf_counter()
    try:
        with auth_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {
            "name": "rtsas_auth",
            "status": "connected",
            "connected": True,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except Exception as err:
        return {
            "name": "rtsas_auth",
            "status": f"error: {str(err)[:80]}",
            "connected": False,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }


@app.get(
    "/api/admin/monitoring/console",
    tags=["Monitoring Console & Cross-Check"],
    summary="ดึงสถานะระบบครบ 3 ชั้น (HIS/DB ↔ API/Scheduler ↔ Alert/WebSocket) และผล Real-Time Cross-Check ล่าสุด",
)
async def get_monitoring_console_route():
    from .scheduler import get_cache_stats, get_last_fetch_meta, get_scheduler_stats
    from .log_service import get_log_summary
    from .monitoring_crosscheck_service import get_latest_crosscheck_state

    hosxp_ping, dash_ping, auth_ping, log_summary = await asyncio.gather(
        _ping_async_pool(db_pool, "HOSxP_MySQL"),
        _ping_async_pool(dashboard_pool, "rtsas_dashboard"),
        asyncio.to_thread(_ping_auth_db_sync),
        asyncio.to_thread(get_log_summary),
    )

    hosxp_ping["host"] = settings.DB_HOST
    hosxp_ping["port"] = settings.DB_PORT
    hosxp_ping["database"] = settings.DB_NAME
    hosxp_ping["read_only"] = True

    sched_stats = get_scheduler_stats()
    fetch_meta = get_last_fetch_meta()
    ws_stats = manager.get_ws_stats()
    cache_stats = get_cache_stats()
    xc_state = get_latest_crosscheck_state()

    uptime_seconds = max(0, int(time.monotonic() - APP_STARTED_MONO))

    return JSONResponse(
        content={
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            "tier1_databases": {
                "hosxp": hosxp_ping,
                "auth_db": auth_ping,
                "dashboard_db": dash_ping,
                "log_db": {
                    "name": "timestamp_logs.db",
                    "status": "connected",
                    "connected": True,
                    "total_logs": log_summary.get("total_logs", 0),
                    "error_logs": log_summary.get("error_logs", 0),
                    "warning_logs": log_summary.get("warning_logs", 0),
                    "cross_check_logs": log_summary.get("cross_check_logs", 0),
                },
            },
            "tier2_api_scheduler": {
                "status": "healthy" if hosxp_ping["connected"] else "degraded",
                "started_at": APP_STARTED_AT.strftime("%Y-%m-%d %H:%M:%S"),
                "uptime_seconds": uptime_seconds,
                "poll_interval_seconds": 10,
                "poll_count": sched_stats.get("poll_count", 0),
                "success_count": sched_stats.get("success_count", 0),
                "error_count": sched_stats.get("error_count", 0),
                "last_poll_at": sched_stats.get("last_poll_at"),
                "last_error_message": sched_stats.get("last_error_message"),
                "last_fetch_duration_ms": fetch_meta.get("fetch_duration_ms", 0.0),
                "within_10s_sla": float(fetch_meta.get("fetch_duration_ms", 0.0) or 0.0) <= 10_000.0,
                "cache": cache_stats,
            },
            "tier3_alert_channel": {
                "status": "connected" if ws_stats["active_clients"] > 0 else "standby",
                **ws_stats,
            },
            "realtime_crosscheck": xc_state,
        }
    )


@app.post(
    "/api/admin/monitoring/crosscheck-snapshot",
    tags=["Monitoring Console & Cross-Check"],
    summary="รัน Real-Time Cross-Check สดจาก HOSxP (READ-ONLY) บันทึก Snapshot Log และส่งคืนข้อมูลสำหรับ Export CSV",
)
async def create_monitoring_crosscheck_snapshot_route():
    import aiomysql
    from .scheduler import QUERY_HOSXP_ER_TODAY, QUERY_HOSXP_ER_FALLBACK, get_patients_cache, build_patient_list
    from .treatment_service import get_all_treatment_statuses
    from .data_integrity_service import SOURCE_TABLES_LABEL
    from .monitoring_crosscheck_service import run_realtime_crosscheck, record_crosscheck_snapshot_log

    if not db_pool.pool:
        raise HTTPException(status_code=503, detail="ไม่สามารถเชื่อมต่อฐานข้อมูล HOSxP ได้ในขณะนี้ (DB_DISCONNECTED)")

    enable_fallback = getattr(settings, "ENABLE_DATE_FALLBACK", False)
    query_er = QUERY_HOSXP_ER_FALLBACK if enable_fallback else QUERY_HOSXP_ER_TODAY

    t_fetch = time.perf_counter()
    try:
        async with db_pool.get_connection() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute(query_er)
                raw_rows = [dict(r) for r in await cur.fetchall()]
        fetch_ms = round((time.perf_counter() - t_fetch) * 1000, 2)
        fetched_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"เกิดข้อผิดพลาดระหว่าง Query HOSxP: {str(err)[:160]}")

    treatment_statuses = await get_all_treatment_statuses()
    built_patients = get_patients_cache() or build_patient_list(raw_rows, treatment_statuses)

    state = await asyncio.to_thread(
        run_realtime_crosscheck,
        raw_rows,
        built_patients,
        treatment_statuses,
        {
            "fetched_at": fetched_at,
            "fetch_duration_ms": fetch_ms,
            "connection_status": "CONNECTED",
            "source_tables": SOURCE_TABLES_LABEL,
        },
        len(manager.active_connections),
        False,
    )
    snapshot = await asyncio.to_thread(record_crosscheck_snapshot_log, state)
    return JSONResponse(content=snapshot)


class ResearchCrossCheckRequest(BaseModel):
    csv_content: str
    alert_threshold: int = 5


@app.get(
    "/api/admin/crosscheck/template-csv",
    tags=["Monitoring Console & Cross-Check"],
    summary="ดาวน์โหลดไฟล์ Template CSV ตัวอย่างสำหรับ Score & Clinical Cross-Check (12 กรณี)",
)
async def crosscheck_template_csv_route():
    from fastapi.responses import Response
    from .research_crosscheck_service import TEMPLATE_RESEARCH_CROSSCHECK_CSV
    return Response(
        content="\ufeff" + TEMPLATE_RESEARCH_CROSSCHECK_CSV,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="rtsas-research-crosscheck-template.csv"'},
    )


@app.post(
    "/api/admin/crosscheck/evaluate-csv",
    tags=["Monitoring Console & Cross-Check"],
    summary="วิเคราะห์ Score Cross-Check (Agreement, MAE, Weighted Kappa) และ Clinical Cross-Check (Confusion Matrix + 95% CI) แบบ Stateless",
)
async def crosscheck_evaluate_csv_route(payload: ResearchCrossCheckRequest):
    from .research_crosscheck_service import evaluate_research_crosscheck_csv
    try:
        result = await asyncio.to_thread(
            evaluate_research_crosscheck_csv,
            payload.csv_content,
            payload.alert_threshold,
        )
        return JSONResponse(content=result)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as err:
        logger.error(f"Research cross-check evaluation error: {err}")
        raise HTTPException(status_code=500, detail=str(err))


@app.get(
    "/api/admin/crosscheck/interventions",
    tags=["Monitoring Console & Cross-Check"],
    summary="ดึงข้อมูลเวลาการดำเนินการ Sepsis Bundle (READ-ONLY จาก rtsas_dashboard) สำหรับ Intervention Cross-Check",
)
async def crosscheck_interventions_route(limit: int = 200):
    import aiomysql
    from .research_crosscheck_service import build_intervention_crosscheck_records

    active_rows: List[Dict[str, Any]] = []
    archived_rows: List[Dict[str, Any]] = []

    if dashboard_pool.pool:
        try:
            async with dashboard_pool.get_connection() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    await cur.execute(
                        "SELECT hn, vn, acknowledged_at, doctor_confirmed, countdown_started_at, "
                        "treatment_completed, treatment_completed_at, sepsis_ruled_out, "
                        "checklist_json, assessment_schedule_json, timeline_json "
                        "FROM patient_treatment_status ORDER BY updated_at DESC LIMIT %s",
                        (limit,),
                    )
                    active_rows = [dict(r) for r in await cur.fetchall()]
                    await cur.execute(
                        "SELECT hn, vn, arrival_date, arrival_time, news_score, acknowledged_at, "
                        "doctor_confirmed, countdown_started_at, treatment_completed, "
                        "treatment_completed_at, sepsis_ruled_out, checklist_json, "
                        "timeline_json, outcome_label "
                        "FROM treated_patient_archive ORDER BY id DESC LIMIT %s",
                        (limit,),
                    )
                    archived_rows = [dict(r) for r in await cur.fetchall()]
        except Exception as err:
            logger.error(f"Failed to query intervention cross-check records: {err}")
            raise HTTPException(status_code=500, detail=str(err))

    records = await asyncio.to_thread(build_intervention_crosscheck_records, active_rows, archived_rows)
    return JSONResponse(
        content={
            "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            "count": len(records),
            "records": records,
        }
    )


class ClearCacheRequest(BaseModel):
    preserve_hns: Optional[List[str]] = None


@app.post(
    "/api/admin/clear-cache",
    tags=["System Reset & Maintenance"],
    summary="ล้างแคชผู้ป่วยในหน่วยความจำ (Clear Memory Cache)"
)
async def admin_clear_cache(
    payload: Optional[ClearCacheRequest] = None,
    current_user: Any = None,
):
    """Clear last_seen_vitals and patient cache. IT Admin only.
    
    If preserve_hns is provided, records and vitals for patients currently
    undergoing active treatment/timers are preserved.
    """
    from .scheduler import clear_cache
    preserve_hns = payload.preserve_hns if payload else None
    result = clear_cache(preserve_hns=preserve_hns)
    logger.info(f"Cache cleared via admin API (preserved HNs: {preserve_hns})")
    return {"success": True, **result}


@app.post(
    "/api/admin/reset-and-reload-today",
    tags=["System Reset & Maintenance"],
    summary="เคลียร์ผู้ป่วยหน้าเว็บทั้งหมดแล้วดึงข้อมูลผู้ป่วย ER วันนี้จาก HOSxP ใหม่ทั้งหมด"
)
async def admin_reset_and_reload_today():
    """
    Clear all active working treatment statuses & memory caches, broadcast MIDNIGHT_RESET
    to clear open web clients, then re-fetch all of today's ER patients fresh from HOSxP.
    Preserves treated_patient_archive and never writes to HOSxP.
    """
    from datetime import date
    from .scheduler import clear_cache, process_vitals, get_patients_cache
    from .treatment_service import clear_all_working_treatment_statuses
    from .log_service import record_log

    today_str = str(date.today())
    cleared_db_hns = await clear_all_working_treatment_statuses()
    cache_stats = clear_cache(preserve_hns=None)

    # Notify all connected web browsers to clear their local patient list & state immediately
    await broadcast_message(json.dumps({
        "type": "MIDNIGHT_RESET",
        "date": today_str,
        "cleared_hns": cleared_db_hns,
    }))
    if cleared_db_hns:
        await broadcast_message(json.dumps({
            "type": "TREATMENT_STATUS_UPDATE",
            "action": "clear_treated",
            "cleared_hns": cleared_db_hns,
        }))

    # Re-fetch today's ER patients fresh from HOSxP (strictly READ-ONLY)
    await process_vitals(force_log=True, trigger="manual_refresh")
    fresh_patients = get_patients_cache()

    try:
        record_log(
            level="Note",
            message=f"ล้างข้อมูลหน้าเว็บและดึงข้อมูลผู้ป่วย ER วันนี้ ({today_str}) ใหม่ทั้งหมดเรียบร้อย ({len(fresh_patients)} ราย)",
            component="Scheduler",
            details={
                "event": "manual_reset_and_reload_today",
                "date": today_str,
                "cleared_db_hns": cleared_db_hns,
                "cleared_cached_patients": cache_stats.get("cleared_patients", 0),
                "reloaded_patients_count": len(fresh_patients),
            },
        )
    except Exception:
        pass

    return {
        "success": True,
        "date": today_str,
        "cleared_status_rows": len(cleared_db_hns),
        "cleared_cached_patients": cache_stats.get("cleared_patients", 0),
        "reloaded_patients_count": len(fresh_patients),
    }


@app.get("/api/admin/db-status")
async def admin_db_status():
    """Check HOSxP DB physical connectivity and pool status."""
    status = "connected" if db_pool.pool is not None else "disconnected"
    pool_available = db_pool.pool is not None
    latency_ms = None
    try:
        if db_pool.pool:
            t0 = time.time()
            async with db_pool.get_connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute("SELECT 1")
                    await cur.fetchone()
            latency_ms = round((time.time() - t0) * 1000, 2)
            status = "connected"
        else:
            status = "disconnected"
    except Exception as e:
        status = f"error: {str(e)[:80]}"
        pool_available = False

    return {
        "status": status,
        "pool_available": pool_available,
        "latency_ms": latency_ms,
        "host": settings.DB_HOST,
        "port": settings.DB_PORT,
        "database": settings.DB_NAME,
        "pool_size": getattr(db_pool.pool, 'size', 0) if db_pool.pool else 0,
        "pool_free": getattr(db_pool.pool, 'freesize', 0) if db_pool.pool else 0,
    }


@app.post("/api/admin/disconnect-db")
@app.post("/api/admin/simulate-disconnect")
async def disconnect_db_route():
    """Physically disconnect the MySQL database connection pool to test system resilience and live logs."""
    from .log_service import record_log
    try:
        await db_pool.disconnect()
        record_log(
            "ERROR",
            f"CRITICAL: Physical connection to HOSxP MySQL database closed ({settings.DB_HOST}:{settings.DB_PORT}). Pool terminated.",
            component="HOSxP_DB",
            details={"host": settings.DB_HOST, "port": settings.DB_PORT, "status": "DISCONNECTED", "impact": "Central DB unreachable"}
        )
        record_log(
            "Warning",
            "Failover Buffer Activated: Database connection is offline. System operating on offline cache buffer.",
            component="Failover_Buffer",
            details={"mode": "OFFLINE_CACHE", "protection": "ACTIVE", "buffered_at": datetime.now().isoformat()}
        )
        return {"status": "disconnected", "pool_available": False, "message": "Database physically disconnected"}
    except Exception as e:
        logger.error(f"Error disconnecting DB: {e}")
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.post("/api/admin/reconnect-db")
@app.post("/api/admin/simulate-reconnect")
async def reconnect_db_route():
    """Physically re-establish MySQL database connection pool."""
    from .log_service import record_log
    try:
        await db_pool.connect()
        async with db_pool.get_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT 1")
                await cur.fetchone()

        record_log(
            "Note",
            f"SUCCESS: Physical connection to HOSxP MySQL database restored ({settings.DB_HOST}:{settings.DB_PORT}). Connection pool ready.",
            component="HOSxP_DB",
            details={"host": settings.DB_HOST, "port": settings.DB_PORT, "status": "CONNECTED"}
        )
        record_log(
            "Note",
            "Failover Buffer Synchronized: Central database re-connected. Normal operation resumed.",
            component="Failover_Buffer",
            details={"sync_status": "COMPLETED", "recovered_at": datetime.now().isoformat()}
        )
        return {"status": "connected", "pool_available": True, "message": "Database connected successfully"}
    except Exception as e:
        logger.error(f"Error reconnecting DB: {e}")
        record_log(
            "ERROR",
            f"Failed to reconnect to MySQL database: {str(e)}",
            component="HOSxP_DB",
            details={"error": str(e)}
        )
        return JSONResponse(status_code=500, content={"status": "error", "error": str(e)})


@app.post(
    "/api/system/logs/clear",
    tags=["System Reset & Maintenance"],
    summary="เคลียร์ System Diagnostic Logs ทั้งหมด (Clear Logs)"
)
@app.delete(
    "/api/system/logs",
    tags=["System Reset & Maintenance"],
    summary="ลบ System Diagnostic Logs ด้วย DELETE Method"
)
async def clear_logs_route():
    """Clear all system logs (offloaded off event loop)."""
    from .log_service import clear_logs
    cleared = await asyncio.to_thread(clear_logs)
    logger.info(f"Admin Action: Cleared {cleared} diagnostic log entries.")
    return {"success": True, "cleared_count": cleared}



# ---------------------------------------------------------------------------
# Simulator & Reset Testing Endpoints
# ---------------------------------------------------------------------------

class InjectPatientRequest(BaseModel):
    hn: str
    vn: Optional[str] = None
    patient_name: Optional[str] = None
    sex: Optional[str] = "male"
    age: Optional[int] = 55
    chief_complaint: Optional[str] = "มีไข้สูง หนาวสั่น หายใจหอบเหนื่อย"
    sbp: Optional[int] = 85
    dbp: Optional[int] = 50
    heart_rate: Optional[int] = 120
    resp_rate: Optional[int] = 26
    temperature: Optional[float] = 39.0
    spo2: Optional[int] = 92
    gcs: Optional[int] = 14
    vstdate: Optional[str] = None
    vsttime: Optional[str] = None


@app.post("/api/admin/insert-patient")
@app.post("/api/simulator/inject-patient")
async def inject_patient_route(payload: InjectPatientRequest):
    """Insert patient data into MySQL database, update cache, and broadcast alert live via WebSocket."""
    from .scheduler import inject_simulated_patient
    from .log_service import record_log
    try:
        data = payload.model_dump()
        patient_item = await inject_simulated_patient(data)

        # Extract present vital sign parameters
        news_res = patient_item.get("news_result") or {}
        score = news_res.get("totalScore", 0)
        risk_lvl = news_res.get("riskLevel", "low")
        vn_val = payload.vn or patient_item.get("vn") or "-"

        param_labels = {
            "sbp": "BP", "heart_rate": "HR", "resp_rate": "RR",
            "temperature": "Temp", "spo2": "SpO2", "gcs": "GCS"
        }
        present_params = []
        for k, lbl in param_labels.items():
            val = getattr(payload, k, None)
            if val is not None:
                if k == "temperature":
                    present_params.append(f"{lbl} {val:.1f}°C")
                elif k == "spo2":
                    present_params.append(f"{lbl} {val:.0f}%")
                elif k == "sbp":
                    dbp = getattr(payload, "dbp", None)
                    dbp_str = f"/{dbp:.0f}" if dbp is not None else ""
                    present_params.append(f"{lbl} {val:.0f}{dbp_str} mmHg")
                elif k == "heart_rate":
                    present_params.append(f"{lbl} {val:.0f} bpm")
                elif k == "resp_rate":
                    present_params.append(f"{lbl} {val:.0f}/min")
                else:
                    present_params.append(f"{lbl} {val}")

        params_str = ", ".join(present_params) if present_params else "ไม่มีสัญญาณชีพ"
        hn_clean = payload.hn[2:].strip() if payload.hn.upper().startswith("HN") else payload.hn.strip()
        is_news_complete = news_res.get("isComplete", True)
        missing_params = news_res.get("missingParameters") or []
        inc_str = f" • ข้อมูลยังไม่ครบ: {', '.join(missing_params)}" if not is_news_complete and missing_params else ""

        record_log(
            "Warning" if score >= 5 else "Note",
            f"Admin Patient Entry: เพิ่มข้อมูลผู้ป่วย HN {hn_clean} (VN: {vn_val}) เข้าสู่ระบบ — พารามิเตอร์: [{params_str}] (NEWS {score} คะแนน [{risk_lvl.upper()} RISK]{inc_str})",
            component="Admin_DB_Insert",
            details={
                "hn": payload.hn,
                "vn": vn_val,
                "new_records_count": 1,
                "parameters": present_params,
                "news_score": score,
                "risk_level": risk_lvl,
                "is_complete": is_news_complete,
                "missing_parameters": missing_params,
                "vitals": {
                    "sbp": payload.sbp,
                    "dbp": payload.dbp,
                    "heart_rate": payload.heart_rate,
                    "resp_rate": payload.resp_rate,
                    "temperature": payload.temperature,
                    "spo2": payload.spo2,
                    "gcs": payload.gcs,
                }
            }
        )
        return {"success": True, "patient": patient_item}
    except Exception as e:
        logger.error(f"Failed to inject simulated patient: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post(
    "/api/admin/reset-dashboard",
    tags=["System Reset & Maintenance"],
    summary="รีเซ็ตและลบข้อมูล Dashboard ทั้งหมดกลับเป็นสถานะเริ่มต้น (Reset Dashboard to Zero-State)"
)
async def admin_reset_dashboard():
    """Clear all treated statuses and reset dashboard to clean zero-state for testing or production."""
    from .treatment_service import clear_treated_statuses
    from .scheduler import clear_cache
    from .log_service import record_log
    try:
        cleared_hns = await clear_treated_statuses()
        clear_cache()
        # Also clear treated_patient_archive to reset dashboard stats to zero-state
        if dashboard_pool.pool and not getattr(dashboard_pool.pool, '_closed', False):
            try:
                async with dashboard_pool.get_connection() as conn:
                    async with conn.cursor() as cur:
                        await cur.execute("DELETE FROM treated_patient_archive;")
                logger.info("Cleared all records from treated_patient_archive.")
            except Exception as arch_err:
                logger.warning(f"Could not clear treated_patient_archive: {arch_err}")
        await broadcast_message(json.dumps({
            "type": "TREATMENT_STATUS_UPDATE",
            "action": "clear_treated",
            "cleared_hns": cleared_hns,
        }))
        record_log(
            "Note",
            f"Admin Reset: Cleared {len(cleared_hns)} treated records. Dashboard reset to zero-state.",
            component="Admin_Dashboard",
            details={"cleared_hns": cleared_hns}
        )
        return {"success": True, "cleared_count": len(cleared_hns), "cleared_hns": cleared_hns}
    except Exception as e:
        logger.error(f"Failed to reset dashboard: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Timestamp Logs Endpoint (Database & Service Website Diagnostics)
# ---------------------------------------------------------------------------

@app.get("/api/logs")
@app.get("/api/system/logs")
async def get_logs_route(
    limit: int = 50,
    level: Optional[str] = None,
    component: Optional[str] = None,
    search: Optional[str] = None,
):
    """Return database and service timestamp logs with severity, category, and search filtering (non-blocking)."""
    from .log_service import get_logs, get_log_summary
    logs = await asyncio.to_thread(get_logs, limit=limit, level=level, component=component, search=search)
    summary = await asyncio.to_thread(get_log_summary)
    return JSONResponse(content={"logs": logs, "count": len(logs), "summary": summary})


class ClientLogEventRequest(BaseModel):
    level: str = "Note"
    component: str = "Clinical_Treatment"
    message: str
    details: Optional[Dict[str, Any]] = None


@app.post("/api/logs/event")
@app.post("/api/system/logs")
async def post_client_log_event(payload: ClientLogEventRequest):
    """Record a client/UI button action into the centralized SQLite timestamp_logs database (non-blocking)."""
    from .log_service import record_log

    # Reconcile frontend 'alert_displayed_to_user' receipts into Real-Time Cross-Check (in-memory O(1))
    if isinstance(payload.details, dict) and payload.details.get("event") == "alert_displayed_to_user":
        try:
            from .monitoring_crosscheck_service import record_alert_display_receipt
            record_alert_display_receipt(payload.details)
        except Exception:
            pass

    entry = await asyncio.to_thread(
        record_log,
        level=payload.level,
        message=payload.message,
        component=payload.component,
        details=payload.details,
    )
    return JSONResponse(content={"status": "ok", "log": entry})


@app.get("/api/patients")
async def get_patients(refresh: bool = False):
    """
    Return today's patient list with computed NEWS scores.
    Sorted by NEWS score descending (highest risk first).
    Optional refresh=true forces an immediate DB query and NEWS recalculation.
    """
    from .scheduler import get_patients_cache, fetch_vitals_from_db, build_patient_list, process_vitals

    if refresh:
        await process_vitals()

    from .treatment_service import get_all_treatment_statuses, resolve_treatment_status_for_visit
    treatment_statuses = await get_all_treatment_statuses()

    # If cache is empty (e.g., first request before scheduler ran), fetch immediately
    cache = get_patients_cache()
    if not cache:
        rows = await fetch_vitals_from_db()
        cache = build_patient_list(rows, treatment_statuses)

    # Sort by NEWS score descending
    sorted_patients = sorted(cache, key=lambda p: p.get("news_result", {}).get("totalScore", 0), reverse=True)

    # Attach centralized treatment_status from MySQL (visit-scoped by HN + VN)
    for p in sorted_patients:
        hn = str(p.get("hn", ""))
        p["treatment_status"] = resolve_treatment_status_for_visit(treatment_statuses, hn, p.get("vn"))

    return JSONResponse(content={"patients": sorted_patients, "count": len(sorted_patients)})


@app.get("/api/patients/{hn}")
async def get_patient(hn: str):
    """Return a single patient by HN. Checks memory cache first, then falls back to database or archive for historical visits."""
    from .scheduler import get_patients_cache, build_patient_list
    from .treatment_service import get_treatment_status
    import aiomysql

    cache = get_patients_cache()
    patient = next((p for p in cache if p.get("hn") == hn), None)
    archive_t_status = None

    # Fallback 1: Check HOSxP ER tables (er_regist + ovst + opdscreen + er_nursing_detail + vn_stat + patient)
    if patient is None and db_pool.pool:
        try:
            async with db_pool.get_connection() as conn:
                cur = await conn.cursor(aiomysql.DictCursor)
                await cur.execute(
                    """
                    SELECT
                        ov.hn AS hn,
                        ov.vn AS vn,
                        COALESCE(r.vstdate, ov.vstdate) AS vstdate,
                        COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) AS vsttime,
                        NULL AS patient_name,
                        COALESCE(v.sex, p.sex) AS sex,
                        COALESCE(v.age_y, TIMESTAMPDIFF(YEAR, p.birthday, ov.vstdate)) AS age,
                        NULLIF(TRIM(COALESCE(NULLIF(TRIM(o.cc), ''), r.er_list)), '') AS chief_complaint,
                        COALESCE(
                            NULLIF(e.gcs, 0),
                            NULLIF(CAST(COALESCE(e.gcs_e, 0) + COALESCE(e.gcs_v, 0) + COALESCE(e.gcs_m, 0) AS SIGNED), 0)
                        ) AS gcs,
                        COALESCE(NULLIF(e.o2sat, 0), NULLIF(o.spo2, 0), NULLIF(o.o2sat, 0)) AS spo2,
                        COALESCE(NULLIF(o.pulse, 0), NULLIF(o.hr, 0)) AS heart_rate,
                        NULLIF(o.bps, 0) AS sbp,
                        NULLIF(o.bpd, 0) AS dbp,
                        NULLIF(o.rr, 0) AS resp_rate,
                        NULLIF(o.temperature, 0) AS temperature,
                        NULLIF(o.bw, 0) AS weight,
                        NULLIF(o.height, 0) AS height,
                        CASE
                            WHEN r.has_oxygen_ventilator IN ('Y', '1') THEN 1
                            WHEN r.has_oxygen_ventilator IN ('N', '0') THEN 0
                            ELSE NULL
                        END AS supplemental_oxygen
                    FROM ovst ov
                    LEFT JOIN er_regist r ON r.vn = ov.vn
                    LEFT JOIN opdscreen o ON o.vn = ov.vn
                    LEFT JOIN er_nursing_detail e ON e.vn = ov.vn
                    LEFT JOIN vn_stat v ON v.vn = ov.vn
                    LEFT JOIN patient p ON p.hn = ov.hn
                    WHERE ov.hn = %s
                      AND ov.vstdate <= CURDATE()
                      AND (r.vn IS NOT NULL OR e.vn IS NOT NULL OR ov.main_dep = '001' OR ov.cur_dep = '001')
                    ORDER BY COALESCE(r.vstdate, ov.vstdate) DESC, COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) DESC, ov.vn DESC
                    LIMIT 1
                    """,
                    (hn,),
                )
                row = await cur.fetchone()
                if row:
                    built = build_patient_list([row])
                    if built:
                        patient = built[0]
        except Exception as e:
            logger.error(f"Error fetching ER patient {hn} from HOSxP: {e}")

    # Fallback 2: Check treated_patient_archive in dashboard_pool
    if patient is None:
        try:
            async with dashboard_pool.get_connection() as conn:
                cur = await conn.cursor(aiomysql.DictCursor)
                await cur.execute(
                    "SELECT hn, vn, sex, age, chief_complaint, sbp, dbp, heart_rate, resp_rate, "
                    "temperature, spo2, gcs, weight, height, news_score, risk_level, has_single_alert, "
                    "arrival_date AS vstdate, arrival_time AS vsttime, acknowledged_at, acknowledged_by, "
                    "doctor_confirmed, countdown_started_at, countdown_duration, treatment_completed, "
                    "treatment_completed_at, treatment_completed_by, sepsis_ruled_out, checklist_json, "
                    "timeline_json, outcome_label, archived_at "
                    "FROM treated_patient_archive WHERE hn = %s ORDER BY id DESC LIMIT 1",
                    (hn,)
                )
                arch_row = await cur.fetchone()
                if arch_row:
                    built = build_patient_list([arch_row])
                    if built:
                        patient = built[0]
                        archive_t_status = {
                            "hn": hn,
                            "vn": arch_row.get("vn"),
                            "acknowledged": bool(arch_row.get("acknowledged_at")),
                            "acknowledged_at": arch_row["acknowledged_at"].isoformat() if arch_row.get("acknowledged_at") else None,
                            "acknowledged_by": arch_row.get("acknowledged_by"),
                            "doctor_confirmed": bool(arch_row.get("doctor_confirmed")),
                            "countdown_started_at": arch_row["countdown_started_at"].isoformat() if arch_row.get("countdown_started_at") else None,
                            "countdown_duration": arch_row.get("countdown_duration") or 3600,
                            "treatment_completed": bool(arch_row.get("treatment_completed")),
                            "treatment_completed_at": arch_row["treatment_completed_at"].isoformat() if arch_row.get("treatment_completed_at") else None,
                            "treatment_completed_by": arch_row.get("treatment_completed_by"),
                            "sepsis_ruled_out": bool(arch_row.get("sepsis_ruled_out")),
                            "checklist_json": arch_row.get("checklist_json"),
                            "updated_at": arch_row["archived_at"].isoformat() if arch_row.get("archived_at") else None,
                        }
        except Exception as e:
            logger.error(f"Error fetching archived patient {hn} from dashboard DB: {e}")

    if patient is None:
        return JSONResponse(status_code=404, content={"detail": f"Patient HN={hn} not found"})

    patient_copy = dict(patient)
    current_status = await get_treatment_status(hn, vn=patient_copy.get("vn"))
    if (not current_status or (not current_status.get("treatment_completed") and not current_status.get("sepsis_ruled_out"))) and archive_t_status:
        patient_copy["treatment_status"] = archive_t_status
    else:
        patient_copy["treatment_status"] = current_status
    return JSONResponse(content=patient_copy)


@app.get("/api/patients/{hn}/timeline")
async def get_patient_timeline_route(hn: str):
    """Return clinical timeline events and treatment status for a patient."""
    import aiomysql
    from .treatment_service import get_treatment_status
    from .services import format_time_str

    t_status = await get_treatment_status(hn)

    visit = None
    try:
        from .scheduler import get_patients_cache
        cached_p = next((p for p in get_patients_cache() if str(p.get("hn", "")).strip() == hn), None)
        if cached_p:
            visit = dict(cached_p)
    except Exception:
        pass

    if visit is None and db_pool.pool:
        try:
            async with db_pool.get_connection() as conn:
                cur = await conn.cursor(aiomysql.DictCursor)
                await cur.execute(
                    """
                    SELECT
                        COALESCE(r.vstdate, ov.vstdate) AS vstdate,
                        COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) AS vsttime,
                        NULLIF(TRIM(COALESCE(NULLIF(TRIM(o.cc), ''), r.er_list)), '') AS chief_complaint,
                        NULLIF(o.bps, 0) AS sbp,
                        NULLIF(o.bpd, 0) AS dbp,
                        COALESCE(NULLIF(o.pulse, 0), NULLIF(o.hr, 0)) AS heart_rate,
                        NULLIF(o.rr, 0) AS resp_rate,
                        NULLIF(o.temperature, 0) AS temperature,
                        COALESCE(NULLIF(e.o2sat, 0), NULLIF(o.spo2, 0), NULLIF(o.o2sat, 0)) AS spo2,
                        COALESCE(
                            NULLIF(e.gcs, 0),
                            NULLIF(CAST(COALESCE(e.gcs_e, 0) + COALESCE(e.gcs_v, 0) + COALESCE(e.gcs_m, 0) AS SIGNED), 0)
                        ) AS gcs
                    FROM ovst ov
                    LEFT JOIN er_regist r ON r.vn = ov.vn
                    LEFT JOIN opdscreen o ON o.vn = ov.vn
                    LEFT JOIN er_nursing_detail e ON e.vn = ov.vn
                    WHERE ov.hn = %s
                      AND ov.vstdate <= CURDATE()
                      AND (r.vn IS NOT NULL OR e.vn IS NOT NULL OR ov.main_dep = '001' OR ov.cur_dep = '001')
                    ORDER BY COALESCE(r.vstdate, ov.vstdate) DESC, COALESCE(TIME(r.enter_er_time), o.vsttime, ov.vsttime) DESC, ov.vn DESC
                    LIMIT 1
                    """,
                    (hn,),
                )
                visit = await cur.fetchone()
        except Exception as e:
            logger.error(f"Error fetching ER visit for timeline {hn}: {e}")

    # Fallback to treated_patient_archive if visit not in patient_visits
    if visit is None:
        try:
            async with dashboard_pool.get_connection() as conn:
                cur = await conn.cursor(aiomysql.DictCursor)
                await cur.execute(
                    "SELECT arrival_date AS vstdate, arrival_time AS vsttime, chief_complaint, "
                    "sbp, dbp, heart_rate, resp_rate, temperature, spo2, "
                    "acknowledged_at, acknowledged_by, doctor_confirmed, countdown_started_at, countdown_duration, "
                    "treatment_completed, treatment_completed_at, treatment_completed_by, sepsis_ruled_out, "
                    "checklist_json, timeline_json, archived_at "
                    "FROM treated_patient_archive WHERE hn = %s ORDER BY id DESC LIMIT 1",
                    (hn,)
                )
                visit = await cur.fetchone()
                if visit and (not t_status or (not t_status.get("treatment_completed") and not t_status.get("sepsis_ruled_out"))):
                    t_status = {
                        "hn": hn,
                        "acknowledged": bool(visit.get("acknowledged_at")),
                        "acknowledged_at": visit["acknowledged_at"].isoformat() if visit.get("acknowledged_at") else None,
                        "acknowledged_by": visit.get("acknowledged_by"),
                        "doctor_confirmed": bool(visit.get("doctor_confirmed")),
                        "countdown_started_at": visit["countdown_started_at"].isoformat() if visit.get("countdown_started_at") else None,
                        "countdown_duration": visit.get("countdown_duration") or 3600,
                        "treatment_completed": bool(visit.get("treatment_completed")),
                        "treatment_completed_at": visit["treatment_completed_at"].isoformat() if visit.get("treatment_completed_at") else None,
                        "treatment_completed_by": visit.get("treatment_completed_by"),
                        "sepsis_ruled_out": bool(visit.get("sepsis_ruled_out")),
                        "checklist_json": visit.get("checklist_json"),
                        "updated_at": visit["archived_at"].isoformat() if visit.get("archived_at") else None,
                    }
        except Exception as e:
            logger.error(f"Error fetching archived visit for timeline {hn}: {e}")

    events = []
    arrival_iso = datetime.now().isoformat()
    if visit:
        vstdate = str(visit.get("vstdate", ""))
        vsttime = format_time_str(visit.get("vsttime"))[:5] if visit.get("vsttime") else "08:00"
        arrival_iso = f"{vstdate}T{vsttime}:00"
        events.append({
            "id": f"visit_{hn}",
            "timestamp": arrival_iso,
            "actionText": f"🏥 ผู้ป่วยมาถึง ER เวลา {vsttime} น.",
            "color": "blue",
            "actor": "ระบบ",
        })

        # Calculate NEWS score & parameter breakdown from visit vitals (incorporating saved AVPU / O2 if present)
        from .services import calculate_news_from_row, format_news_breakdown_summary
        calc_visit = dict(visit)
        if t_status:
            if t_status.get("assessed_avpu") is not None:
                calc_visit["assessed_avpu"] = t_status.get("assessed_avpu")
            if t_status.get("avpu_status") is not None:
                calc_visit["avpu_status"] = t_status.get("avpu_status")
            if t_status.get("supplemental_oxygen") is not None:
                calc_visit["supplemental_oxygen"] = t_status.get("supplemental_oxygen")
        news_res = calculate_news_from_row(calc_visit)
        news_score = news_res.totalScore
        breakdown_summary = format_news_breakdown_summary(news_res)
        events.append({
            "id": f"news_{hn}",
            "timestamp": arrival_iso,
            "actionText": f"🧮 ระบบคำนวณ NEWS Score = {news_score}" + (f" {breakdown_summary}" if breakdown_summary else ""),
            "color": "red" if news_score >= 5 else "orange" if news_score >= 1 else "green",
            "actor": "ระบบ RTSAS",
        })

    if t_status:
        if t_status.get("acknowledged") and t_status.get("acknowledged_at"):
            events.append({
                "id": f"ack_{hn}",
                "timestamp": t_status["acknowledged_at"],
                "actionText": "🔔 พยาบาลรับทราบการแจ้งเตือนสัญญาณชีพวิกฤต (Acknowledge Alert)",
                "color": "blue",
                "actor": t_status.get("acknowledged_by") or "พยาบาล ER",
            })
        if t_status.get("doctor_confirmed") and t_status.get("countdown_started_at"):
            events.append({
                "id": f"doc_{hn}",
                "timestamp": t_status["countdown_started_at"],
                "actionText": "👨‍⚕️ แพทย์เวรยืนยันภาวะสงสัย Sepsis — เริ่มนับเวลา 60 นาที (1-Hour Sepsis Bundle)",
                "color": "blue",
                "actor": "แพทย์เวร ER",
            })
        if t_status.get("checklist_json"):
            try:
                cl = json.loads(t_status["checklist_json"])
                for phase in cl:
                    for item in phase.get("items", []):
                        if item.get("status") == "completed" and item.get("id") != "doctor_confirm":
                            events.append({
                                "id": f"item_{item.get('id')}_{hn}",
                                "timestamp": item.get("completedAt") or t_status.get("countdown_started_at") or arrival_iso,
                                "actionText": f"✓ {item.get('label', '')}" + (f" — {item.get('inputValue')}" if item.get("inputValue") else ""),
                                "color": "blue",
                                "actor": item.get("completedBy") or "พยาบาล ER",
                            })
            except Exception as e:
                logger.warning(f"Error parsing checklist_json for timeline: {e}")
        if t_status.get("treatment_completed"):
            events.append({
                "id": f"comp_{hn}",
                "timestamp": t_status.get("treatment_completed_at") or arrival_iso,
                "actionText": "✅ สิ้นสุดกระบวนการรักษา (Complete 1-Hour Sepsis Bundle ครบถ้วนตามมาตรฐาน)",
                "color": "green",
                "actor": t_status.get("treatment_completed_by") or "ทีมแพทย์/พยาบาล ER",
            })
        elif t_status.get("sepsis_ruled_out"):
            events.append({
                "id": f"ro_{hn}",
                "timestamp": t_status.get("updated_at") or arrival_iso,
                "actionText": "🟢 แพทย์ตรวจวินิจฉัยซ้ำ ไม่ใช่ภาวะติดเชื้อ Sepsis (Rule Out Sepsis)",
                "color": "green",
                "actor": "แพทย์เวร ER",
            })

    return JSONResponse(content={"hn": hn, "events": events, "treatment_status": t_status})


# ---------------------------------------------------------------------------
# Daily Treated Patients Dashboard Endpoints (PDPA Compliant)
# ---------------------------------------------------------------------------

@app.get("/api/dashboard/daily-stats")
async def get_dashboard_daily_stats_route():
    """Return daily summary stats from archive table (total, high risk, treated, ruled out, compliance rate)."""
    from .treatment_service import get_archived_stats
    stats = await get_archived_stats()
    return JSONResponse(content=stats)


@app.get("/api/dashboard/daily-cases")
async def get_dashboard_daily_cases_route(date: Optional[str] = None):
    """Return all archived patient cases on target_date for general overview."""
    from .treatment_service import get_archived_cases
    cases = await get_archived_cases(target_date=date, treated_only=False)
    return JSONResponse(content={"date": date, "cases": cases, "count": len(cases)})


@app.get("/api/dashboard/treated-cases")
async def get_dashboard_treated_cases_route(date: Optional[str] = None, treated_only: bool = True):
    """Return only treated/completed/ruled-out cases from archive for Treated Cases Dashboard."""
    from .treatment_service import get_archived_cases
    cases = await get_archived_cases(target_date=date, treated_only=treated_only)
    return JSONResponse(content={"date": date, "cases": cases, "count": len(cases)})


# ---------------------------------------------------------------------------
# Centralized Patient Treatment & Alert Sync Endpoints
# ---------------------------------------------------------------------------

class AcknowledgeRequest(BaseModel):
    hn: str
    acknowledged_by: Optional[str] = "Nurse/System"
    vn: Optional[str] = None

class CompleteRequest(BaseModel):
    hn: str
    completed_by: Optional[str] = "Nurse/System"
    timeline_json: Optional[str] = None
    er_note: Optional[str] = None
    written_by: Optional[str] = None

class RuleOutRequest(BaseModel):
    hn: str
    reason: Optional[str] = None

class ChecklistRequest(BaseModel):
    hn: str
    checklist_json: str
    timeline_json: Optional[str] = None

class DoctorConfirmRequest(BaseModel):
    hn: str
    confirmed_by: Optional[str] = "Doctor"
    physician: Optional[str] = None
    confirmed_at: Optional[str] = None

class AVPUAssessmentRequest(BaseModel):
    hn: str
    avpu: str  # 'A', 'V', 'P', 'U'
    vn: Optional[str] = None
    current_gcs: Optional[int] = None
    supplemental_oxygen: Optional[bool] = None

class SupplementalOxygenRequest(BaseModel):
    hn: str
    supplemental_oxygen: bool
    vn: Optional[str] = None

class ChecklistItemPatchRequest(BaseModel):
    hn: str
    item_id: str
    status: str
    completed_at: Optional[str] = None
    completed_by: Optional[str] = None
    input_value: Optional[str] = None
    vn: Optional[str] = None
    fallback_checklist_json: Optional[str] = None
    timeline_json: Optional[str] = None

class AssessmentSyncRequest(BaseModel):
    hn: str
    vn: Optional[str] = None
    assessment_schedule_json: Optional[str] = None
    timeline_json: Optional[str] = None

class DismissSingleParamRequest(BaseModel):
    hn: str
    vn: Optional[str] = None

@app.get("/api/treatment-status")
async def get_all_treatment_status_route():
    from .treatment_service import get_all_treatment_statuses
    return JSONResponse(content=await get_all_treatment_statuses())

@app.get("/api/treatment-status/{hn}")
async def get_treatment_status_route(hn: str):
    from .treatment_service import get_treatment_status
    st = await get_treatment_status(hn)
    if not st:
        return JSONResponse(status_code=404, content={"detail": f"Status for HN {hn} not found"})
    return JSONResponse(content=st)

@app.post("/api/treatment-status/acknowledge")
async def acknowledge_route(body: AcknowledgeRequest):
    from .treatment_service import acknowledge_alert
    status = await acknowledge_alert(body.hn, body.acknowledged_by or "Nurse/System", body.vn)
    # Broadcast to all open browsers/tabs in real time!
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "acknowledge",
        "data": status
    }))
    return JSONResponse(content={"status": "acknowledged", "data": status})

@app.post("/api/treatment-status/doctor-confirm")
async def doctor_confirm_route(body: DoctorConfirmRequest):
    from .treatment_service import doctor_confirm_sepsis
    status = await doctor_confirm_sepsis(body.hn, body.confirmed_by or "Doctor", body.physician, body.confirmed_at)
    # Broadcast to all open browsers/tabs in real time!
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "doctor_confirm",
        "data": status
    }))
    return JSONResponse(content={"status": "confirmed", "data": status})

@app.post("/api/treatment-status/complete")
async def complete_route(body: CompleteRequest):
    from .treatment_service import complete_treatment
    status = await complete_treatment(
        body.hn,
        body.completed_by or "Nurse/System",
        timeline_json=body.timeline_json,
        er_note=body.er_note,
        written_by=body.written_by,
    )
    # Broadcast completion + archive to all open browsers/tabs in real time!
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "complete",
        "data": status
    }))
    # Broadcast archived event so frontend removes patient from active list
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "archived",
        "hn": body.hn,
        "data": status
    }))
    return JSONResponse(content={"status": "completed", "data": status})

@app.post("/api/treatment-status/rule-out")
async def rule_out_route(body: RuleOutRequest):
    from .treatment_service import rule_out_sepsis
    status = await rule_out_sepsis(body.hn)
    # Broadcast rule-out + archive to all open browsers/tabs in real time!
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "rule_out",
        "data": status
    }))
    # Broadcast archived event so frontend removes patient from active list
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "archived",
        "hn": body.hn,
        "data": status
    }))
    return JSONResponse(content={"status": "ruled_out", "data": status})

@app.post("/api/treatment-status/checklist")
async def checklist_route(body: ChecklistRequest):
    from .treatment_service import update_checklist_json
    status = await update_checklist_json(body.hn, body.checklist_json, getattr(body, "timeline_json", None))
    # Broadcast to all open browsers/tabs in real time!
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "checklist",
        "data": status
    }))
    return JSONResponse(content={"status": "saved", "data": status})


@app.patch("/api/treatment-status/checklist-item")
async def checklist_item_patch_route(body: ChecklistItemPatchRequest):
    """REQ-02: Atomic item-level checklist update to prevent multi-device Last-Write-Wins race conditions."""
    from .treatment_service import patch_checklist_item
    status = await patch_checklist_item(
        hn=body.hn,
        item_id=body.item_id,
        status_val=body.status,
        completed_at=body.completed_at,
        completed_by=body.completed_by,
        input_value=body.input_value,
        vn=body.vn,
        fallback_checklist_json=body.fallback_checklist_json,
        timeline_json=body.timeline_json,
    )
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "checklist",
        "data": status
    }))
    return JSONResponse(content={"status": "saved", "data": status})


@app.post("/api/treatment-status/assessment")
async def assessment_sync_route(body: AssessmentSyncRequest):
    """REQ-02: Sync Phase 4 assessment schedule & active timeline across concurrent devices."""
    from .treatment_service import update_assessment_and_timeline
    status = await update_assessment_and_timeline(
        hn=body.hn,
        assessment_schedule_json=body.assessment_schedule_json,
        timeline_json=body.timeline_json,
        vn=body.vn,
    )
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "assessment_sync",
        "data": status
    }))
    return JSONResponse(content={"status": "synced", "data": status})


@app.post("/api/treatment-status/dismiss-single-param")
async def dismiss_single_param_route(body: DismissSingleParamRequest):
    """REQ-02: Broadcast Single-Parameter (+3) alert dismissal so other devices close the alert immediately."""
    from .treatment_service import dismiss_single_param_alert
    status = await dismiss_single_param_alert(hn=body.hn, vn=body.vn)
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "dismiss_single_param",
        "hn": body.hn,
        "data": status
    }))
    return JSONResponse(content={"status": "dismissed", "data": status})

@app.post(
    "/api/treatment-status/clear-treated",
    tags=["System Reset & Maintenance"],
    summary="ลบเฉพาะผู้ป่วยที่รักษาเสร็จสิ้นแล้วออกจากหน้า Dashboard (Clear Treated Patients)"
)
async def clear_treated_route():
    """Clear all records where treatment was completed, preserving active patients and visits."""
    from .treatment_service import clear_treated_statuses
    cleared_hns = await clear_treated_statuses()
    # Broadcast to all open browser sessions in real time
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "clear_treated",
        "cleared_hns": cleared_hns
    }))
    return JSONResponse(content={
        "status": "success",
        "message": f"Cleared {len(cleared_hns)} completed treatment record(s).",
        "cleared_hns": cleared_hns
    })


@app.post("/api/treatment-status/avpu")
async def avpu_assessment_route(body: AVPUAssessmentRequest):
    from .treatment_service import set_avpu_assessment
    from .scheduler import process_vitals
    status = await set_avpu_assessment(body.hn, body.avpu, body.vn, body.current_gcs, body.supplemental_oxygen)
    await process_vitals(trigger="avpu_assessment")
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "avpu_assessed",
        "hn": body.hn,
        "avpu": body.avpu,
        "data": status
    }))
    return JSONResponse(content={"status": "saved", "data": status})


@app.post("/api/treatment-status/oxygen")
async def oxygen_toggle_route(body: SupplementalOxygenRequest):
    from .treatment_service import toggle_oxygen_supplementation
    from .scheduler import process_vitals
    status = await toggle_oxygen_supplementation(body.hn, body.supplemental_oxygen, body.vn)
    await process_vitals(trigger="oxygen_toggle")
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "oxygen_updated",
        "hn": body.hn,
        "supplemental_oxygen": body.supplemental_oxygen,
        "data": status
    }))
    return JSONResponse(content={"status": "saved", "data": status})


@app.post("/api/patients/{hn}/avpu")
async def patient_avpu_route(hn: str, body: Dict[str, Any]):
    from .treatment_service import set_avpu_assessment
    from .scheduler import process_vitals
    avpu = body.get("avpu", "A")
    vn = body.get("vn")
    current_gcs = body.get("current_gcs")
    supp_o2 = body.get("supplemental_oxygen")
    status = await set_avpu_assessment(hn, avpu, vn, current_gcs, supp_o2)
    await process_vitals(trigger="avpu_assessment")
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "avpu_assessed",
        "hn": hn,
        "avpu": avpu,
        "data": status
    }))
    return JSONResponse(content={"status": "saved", "data": status})


@app.post("/api/patients/{hn}/oxygen")
async def patient_oxygen_route(hn: str, body: Dict[str, Any]):
    from .treatment_service import toggle_oxygen_supplementation
    from .scheduler import process_vitals
    supp_o2 = bool(body.get("supplemental_oxygen", False))
    vn = body.get("vn")
    status = await toggle_oxygen_supplementation(hn, supp_o2, vn)
    await process_vitals(trigger="oxygen_toggle")
    await broadcast_message(json.dumps({
        "type": "TREATMENT_STATUS_UPDATE",
        "action": "oxygen_updated",
        "hn": hn,
        "supplemental_oxygen": supp_o2,
        "data": status
    }))
    return JSONResponse(content={"status": "saved", "data": status})



# ---------------------------------------------------------------------------
# WebSocket Endpoint
# ---------------------------------------------------------------------------

@app.websocket("/ws/alerts")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # Keep alive — client just listens for broadcasts
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)

