"""
BIZIT Organism Scheduler
========================
Registers all autonomous cycles with APScheduler.
The Organism runs continuously in the background as long as the
FastAPI server is alive.

Schedule:
  • ENRICH + VERIFY  → every 10 minutes  (keeps profiles fresh)
  • DEMAND           → every 5 minutes   (near real-time trend detection)
  • OUTREACH + AUDIT → every 30 minutes  (strategic cadence)
  • CRAWL            → every 60 minutes  (ghost listing discovery)
  • FULL cycle       → every hour        (comprehensive sweep)
"""

import logging
import os
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from organism.worker import (
    run_organism_cycle_sync,
    run_enrich_cycle,
    run_verify_cycle,
    run_demand_cycle,
    run_outreach_cycle,
    run_audit_cycle,
    run_crawl_cycle,
)
from organism.social_manager import run_social_cycle
from organism.project_monitor import run_project_stage_monitor
import asyncio

logger = logging.getLogger("organism.scheduler")

scheduler = BackgroundScheduler()


def _async_wrap(coro_fn):
    """Wrap an async function for synchronous APScheduler execution."""
    def wrapper():
        asyncio.run(coro_fn())
    return wrapper


def start_organism():
    """
    Initialise and start the Organism background scheduler.
    Called once on FastAPI startup.
    """
    if scheduler.running:
        logger.warning("[SCHEDULER] Already running, skipping start.")
        return

    # ── Near real-time: Demand signals every 5 min ──
    scheduler.add_job(
        _async_wrap(run_demand_cycle),
        trigger=IntervalTrigger(minutes=5),
        id="demand_cycle",
        name="Demand Signal Monitor",
        replace_existing=True,
    )

    # ── Regular cadence: Enrich every 10 min ──
    scheduler.add_job(
        _async_wrap(run_enrich_cycle),
        trigger=IntervalTrigger(minutes=10),
        id="enrich_cycle",
        name="Profile Auto-Enricher",
        replace_existing=True,
    )

    # ── Regular cadence: Verification every 15 min ──
    scheduler.add_job(
        _async_wrap(run_verify_cycle),
        trigger=IntervalTrigger(minutes=15),
        id="verify_cycle",
        name="Auto-Verification Engine",
        replace_existing=True,
    )

    # ── Strategic cadence: Outreach every 30 min ──
    scheduler.add_job(
        _async_wrap(run_outreach_cycle),
        trigger=IntervalTrigger(minutes=30),
        id="outreach_cycle",
        name="Proactive Outreach Engine",
        replace_existing=True,
    )

    # ── Full sweep: Audit every 30 min ──
    scheduler.add_job(
        _async_wrap(run_audit_cycle),
        trigger=IntervalTrigger(minutes=30),
        id="audit_cycle",
        name="Platform Health Audit",
        replace_existing=True,
    )

    # ── Expansion sweep: Crawl every 60 min ──
    scheduler.add_job(
        _async_wrap(run_crawl_cycle),
        trigger=IntervalTrigger(minutes=60),
        id="crawl_cycle",
        name="Ghost Listing Crawler",
        replace_existing=True,
    )

    # ── Promotional sweep: Social every 4 hours ──
    scheduler.add_job(
        _async_wrap(run_social_cycle),
        trigger=IntervalTrigger(hours=4),
        id="social_cycle",
        name="Social Media Manager",
        replace_existing=True,
    )

    # ── Marketing OS orchestrator: advance project stages + auto-dispatch every 10 min ──
    scheduler.add_job(
        _async_wrap(run_project_stage_monitor),
        trigger=IntervalTrigger(minutes=10),
        id="marketing_os_monitor",
        name="Marketing OS Project Stage Monitor",
        replace_existing=True,
    )

    # ── Review deadlines: reminders on day 3, 7, 12; day 14 pays agreed tracked sales or queues for the team ──
    def _run_escrow_auto_release_cycle():
        from database.database import SessionLocal
        from routers.marketing_network import process_auto_releases
        db = SessionLocal()
        try:
            res = process_auto_releases(db)
            if res.get("reminded", 0) or res.get("processed", 0) or res.get("sent_to_team", 0):
                logger.info(f"[REVIEW DEADLINES] reminded={res['reminded']} paid={res.get('processed', 0)} to_team={res.get('sent_to_team', 0)}")
        except Exception as e:
            logger.warning(f"[ESCROW ARBITER] Cycle error: {e}")
        finally:
            db.close()

    scheduler.add_job(
        _run_escrow_auto_release_cycle,
        trigger=IntervalTrigger(minutes=15),
        id="escrow_auto_release_cycle",
        name="Review deadlines (14 days)",
        replace_existing=True,
    )

    # ── Creator payouts: finish any BizitPay payout that didn't complete in one go ──
    async def _run_payout_retry_cycle():
        from database.database import SessionLocal as _Session
        from routers.marketing_network import process_pending_payouts
        db = _Session()
        try:
            done = await process_pending_payouts(db)
            if done:
                logger.info(f"[PAYOUTS] Completed {done} pending creator payouts")
        except Exception as e:
            logger.warning(f"[PAYOUTS] Retry cycle error: {e}")
        finally:
            db.close()

    scheduler.add_job(
        _async_wrap(_run_payout_retry_cycle),
        trigger=IntervalTrigger(minutes=10),
        id="creator_payout_retry_cycle",
        name="Creator payout retries (BizitPay)",
        replace_existing=True,
    )

    # ── Autonomous CPA Guard: scan live ad deployments & throttle budget if CPA breaches target ──
    async def _run_ad_cpa_guard_cycle():
        from routers.ads import run_autonomous_optimizer
        from fastapi import BackgroundTasks
        try:
            bg = BackgroundTasks()
            res = await run_autonomous_optimizer(bg)
            if res.get("campaigns_throttled", 0) > 0:
                logger.info(f"⚡ [CPA GUARD] Autonomously throttled {res['campaigns_throttled']} campaigns exceeding CAC ceiling.")
        except Exception as e:
            logger.warning(f"[CPA GUARD] Cycle error: {e}")

    scheduler.add_job(
        _async_wrap(_run_ad_cpa_guard_cycle),
        trigger=IntervalTrigger(minutes=15),
        id="ad_cpa_guard_cycle",
        name="Autonomous Ad CPA Guard & Throttle",
        replace_existing=True,
    )

    # ── Autonomous Omnichannel Dispatcher: scan & fire due scheduled posts every 60 seconds ──
    def _run_omnichannel_dispatch_cycle():
        import urllib.request
        import json
        cron_secret = os.getenv("CRON_SECRET", "").strip()
        if not cron_secret:
            return  # the web app refuses unauthenticated dispatch; nothing to do
        web_url = (os.getenv("WEB_INTERNAL_URL") or "http://localhost:3000").rstrip("/")
        try:
            req = urllib.request.Request(
                f"{web_url}/api/cron/omnichannel-dispatch",
                headers={"User-Agent": "MoniGrot-Organism-Scheduler/1.0",
                         "Authorization": f"Bearer {cron_secret}"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
                if data.get("dispatchedCount", 0) > 0:
                    logger.info(f"🚀 [OMNICHANNEL CRON] Autonomously dispatched {data['dispatchedCount']} scheduled posts across marketing hubs.")
        except Exception as e:
            # Next.js may be warming up or idle; silent pass with debug log
            logger.debug(f"[OMNICHANNEL CRON] Heartbeat checked: {e}")

    scheduler.add_job(
        _run_omnichannel_dispatch_cycle,
        trigger=IntervalTrigger(seconds=60),
        id="omnichannel_dispatch_cycle",
        name="Autonomous Omnichannel Dispatch Engine",
        replace_existing=True,
    )

    # ── Immediate boot cycle: run everything NOW on startup ──
    scheduler.add_job(
        run_organism_cycle_sync,
        id="boot_cycle",
        name="Boot Cycle (Immediate)",
        replace_existing=True,
    )


    scheduler.start()
    logger.info("✅ BIZIT Organism is ALIVE. Autonomous cycles active.")


def stop_organism():
    """Graceful shutdown — called on FastAPI shutdown."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("🛑 Organism scheduler stopped.")


def get_scheduler_status():
    """Return current scheduler status for the API."""
    jobs = []
    for job in scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "name": job.name,
            "next_run": str(job.next_run_time) if job.next_run_time else "immediate",
        })
    return {
        "running": scheduler.running,
        "jobs": jobs,
        "job_count": len(jobs),
    }
