"""
Database dependency re-export.
Kept in the dependencies package for consistent import paths in endpoints.
"""

from app.db.session import get_db

__all__ = ["get_db"]
