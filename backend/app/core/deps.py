"""Совместимость: зависимости объявлены в app.core.auth"""
from app.core.auth import get_current_admin, get_current_user, oauth2_scheme

__all__ = ["get_current_user", "get_current_admin", "oauth2_scheme"]
