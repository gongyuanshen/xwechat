from fastapi import APIRouter

from ..logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter()


@router.get("/api", summary="API 根端点")
async def api_root():
    """API 根端点"""
    logger.info("访问 API 根端点")
    return {"message": "xwechat API"}


@router.get("/api/health", summary="健康检查端点")
async def health_check():
    """健康检查端点"""
    logger.debug("健康检查请求")
    return {
        "status": "healthy", "service": "xwechat",
        "data_mode": "offline",
        "default_source": "decrypted",
    }
