"""Bezpieczne URI SQLite dla lokalnych i sieciowych ścieżek."""
import os
from urllib.parse import quote

def sqlite_readonly_uri(path):
    """URI SQLite dla ścieżki lokalnej, mapowanego dysku i udziału UNC."""
    normalized = os.path.abspath(os.fspath(path)).replace("\\", "/")
    encoded = quote(normalized, safe="/:")
    return ("file://" if normalized.startswith("//") else "file:") + encoded + "?mode=ro"
