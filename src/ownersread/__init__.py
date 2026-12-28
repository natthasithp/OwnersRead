# SPDX-License-Identifier: MIT
"""OwnersRead: reads whole books and documents into checked notes, and finds the answers in them."""
from .library import Busy, Library
from .reader import OwnersRead
from .search import SearchError
from .settings import Settings, SettingsError
from .source import SourceError

__version__ = "0.1.0"
__all__ = ["Busy", "Library", "OwnersRead", "SearchError", "Settings", "SettingsError", "SourceError"]
