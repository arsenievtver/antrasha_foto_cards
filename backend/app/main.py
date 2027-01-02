import asyncio
import logging

from sqlalchemy.exc import ProgrammingError

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from prometheus_fastapi_instrumentator import Instrumentator

from app.config import DOTENV_LOADED_PATHS, settings
from app.logging_config import setup_logging
from app.database import SessionLocal
from app.routers import (
    admin,
    admin_a_clients,
    admin_ai_ingest,
    admin_collection_photo,
    admin_hero_banners,
    admin_home_v2,
    admin_mcp_keys,
    admin_modal_videos,
    admin_outlet_photo,
    admin_procurement,
    admin_procurement_ai,
    admin_promo_banners,
    admin_push,
    admin_ranking_eval,
    admin_staff_feedback,
    admin_warehouse_ai,
    admin_store_dashboard,
    admin_weekly_insight,
    admin_welcome_gift,
    auth,
    brands,
    feed,
    guest,
    gift_certificates,
    loyalty,
    moysklad_loyalty,
    moysklad_vendor,
    hero_banners,
    home_v2,
    modal_videos,
    interactions,
    internal_sync,
    promo_banners,
    push,
    ranking_eval,
    sessions,
    try_on_experiment,
    wardrobe,
    xfashion_public,
    ximilar,
)
from app.mcp_procurement.http import mcp_method_not_allowed, mcp_post
from app.services.ai_ingest_worker import reset_stale_processing_jobs
from app.services.gift_expiry_sms import run_expiry_sms_if_due
from app.services.store_dashboard.runner import reset_interrupted, run_refresh_if_due
from app.services.loyalty_client_sync import run_scheduled_if_due as run_loyalty_client_sync_if_due
from app.services.weekly_insight.runner import run_scheduled_if_due
from app.services.yc_photo_sync import run_sync_job_commit

log = logging.getLogger("app.main")


async def _yc_auto_sync_loop() -> None:
    interval_sec = max(60, settings.yc_auto_sync_interval_minutes * 60)
    await asyncio.sleep(45)
    while True:
        try:
            if settings.yc_s3_configured:
                await asyncio.to_thread(
                    lambda: run_sync_job_commit(
                        settings,
                        deactivate_not_in_bucket=True,
                    ),
                )
            else:
                log.warning("yc_auto_sync: пропуск — S3 ключи не заданы")
        except Exception:
            log.exception("yc_auto_sync: ошибка синхронизации с Object Storage")
        await asyncio.sleep(interval_sec)


async def _store_dashboard_loop() -> None:
    await asyncio.sleep(80)
    while True:
        try:
            await asyncio.to_thread(run_refresh_if_due, settings)
        except Exception:
            log.exception("store_dashboard: ошибка планировщика")
        await asyncio.sleep(5 * 60)


async def _weekly_insight_loop() -> None:
    await asyncio.sleep(120)
    while True:
        try:
            await asyncio.to_thread(run_scheduled_if_due, settings)
        except Exception:
            log.exception("weekly_insight: ошибка планировщика")
        await asyncio.sleep(15 * 60)


async def _loyalty_client_sync_loop() -> None:
    await asyncio.sleep(150)
    while True:
        try:
            await asyncio.to_thread(run_loyalty_client_sync_if_due, settings)
        except Exception:
            log.exception("loyalty_client_sync: ошибка планировщика")
        await asyncio.sleep(15 * 60)


async def _gift_expiry_sms_loop() -> None:
    await asyncio.sleep(90)
    while True:
        try:
            await asyncio.to_thread(run_expiry_sms_if_due, settings)
        except Exception:
            log.exception("gift_expiry_sms: ошибка планировщика")
        await asyncio.sleep(15 * 60)


async def lifespan(_app: FastAPI):
    setup_logging()
    log.info(
        "Antrasha API старт, LOG_LEVEL=%s, yc_auto_sync_interval_minutes=%s",
        settings.log_level,
        settings.yc_auto_sync_interval_minutes,
    )
    log.info(
        ".env подхвачен из (если список пуст — переменные только из окружения ОС): %s | "
        "FASHN_API_KEY задан=%s | API_XIMILAR (эксп.) задан=%s",
        [str(p) for p in DOTENV_LOADED_PATHS],
        settings.fashn_configured,
        settings.ximilar_configured,
    )
    db_boot = SessionLocal()
    try:
        try:
            reset_stale_processing_jobs(db_boot)
            reset_interrupted(db_boot)
        except ProgrammingError:
            db_boot.rollback()
            log.warning(
                "lifespan: reset_stale_processing_jobs пропущен — БД без миграций или нет таблицы ai_ingest_jobs; выполните alembic upgrade head",
            )
    finally:
        db_boot.close()

    # Очередь аутлета ведёт ai-ingest-worker: из процесса API заказы в Fashn зависали.
    tasks: list[asyncio.Task] = []
    if settings.yc_auto_sync_interval_minutes > 0:
        tasks.append(asyncio.create_task(_yc_auto_sync_loop()))
        log.info("Фоновая синхронизация Object Storage включена")
    if settings.weekly_insight_enabled and settings.moysklad_configured:
        tasks.append(asyncio.create_task(_weekly_insight_loop()))
        log.info("Недельный отчёт МойСклад: по понедельникам с %s:00 МСК", settings.weekly_insight_hour)
    if settings.moysklad_configured:
        tasks.append(asyncio.create_task(_store_dashboard_loop()))
        log.info("Дашборд магазина: утренняя база раз в сутки, сегодняшний день раз в 10 минут в часы бутика")
    if settings.gift_expiry_sms_enabled:
        tasks.append(asyncio.create_task(_gift_expiry_sms_loop()))
        log.info("SMS о сроке сертификата: за неделю, 10:00–18:00 МСК")
    if settings.loyalty_client_sync_enabled and settings.moysklad_configured:
        tasks.append(asyncio.create_task(_loyalty_client_sync_loop()))
        log.info("Клиенты кошелька: добор из МойСклад после %s:00 МСК", settings.loyalty_client_sync_hour)
    yield
    for task in tasks:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Antrasha API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(sessions.router)
app.include_router(guest.router)
app.include_router(xfashion_public.router)
app.include_router(brands.router)
app.include_router(feed.router)
app.include_router(wardrobe.router)
app.include_router(interactions.router)
app.include_router(auth.router)
app.include_router(gift_certificates.router)
app.include_router(loyalty.router)
app.include_router(moysklad_loyalty.router)
app.include_router(moysklad_vendor.router)
app.include_router(admin.router)
app.include_router(admin_promo_banners.router)
app.include_router(admin_hero_banners.router)
app.include_router(admin_modal_videos.router)
app.include_router(admin_home_v2.router)
app.include_router(admin_ai_ingest.router)
app.include_router(admin_collection_photo.router)
app.include_router(admin_outlet_photo.router)
app.include_router(admin_procurement.router)
app.include_router(admin_procurement_ai.router)
app.include_router(admin_mcp_keys.router)
app.include_router(admin_staff_feedback.router)
app.include_router(admin_a_clients.router)
app.include_router(admin_weekly_insight.router)
app.include_router(admin_store_dashboard.router)
app.add_api_route("/mcp", mcp_post, methods=["POST"], include_in_schema=False)
app.add_api_route(
    "/mcp",
    mcp_method_not_allowed,
    methods=["GET", "DELETE"],
    include_in_schema=False,
)
app.include_router(admin_push.router)
app.include_router(admin_welcome_gift.router)
app.include_router(admin_warehouse_ai.router)
app.include_router(promo_banners.router)
app.include_router(hero_banners.router)
app.include_router(modal_videos.router)
app.include_router(home_v2.router)
app.include_router(push.router)
app.include_router(ranking_eval.router)
app.include_router(admin_ranking_eval.router)
app.include_router(internal_sync.router)
app.include_router(ximilar.router)
app.include_router(try_on_experiment.router)

Instrumentator().instrument(app).expose(app)

_promo_media = settings.promo_banner_media_path
_promo_media.mkdir(parents=True, exist_ok=True)
app.mount(
    "/media/promo-banners",
    StaticFiles(directory=str(_promo_media)),
    name="promo-banner-media",
)

_hero_media = settings.hero_banner_media_path
_hero_media.mkdir(parents=True, exist_ok=True)
app.mount(
    "/media/hero-banners",
    StaticFiles(directory=str(_hero_media)),
    name="hero-banner-media",
)

_home_v2_media = settings.home_v2_media_path
_home_v2_media.mkdir(parents=True, exist_ok=True)
app.mount(
    "/media/home-v2",
    StaticFiles(directory=str(_home_v2_media)),
    name="home-v2-media",
)

_modal_video_media = settings.modal_video_media_path
_modal_video_media.mkdir(parents=True, exist_ok=True)
app.mount(
    "/media/modal-videos",
    StaticFiles(directory=str(_modal_video_media)),
    name="modal-video-media",
)


@app.get("/health")
def health() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "max_notify_configured": settings.max_notify_configured,
    }
