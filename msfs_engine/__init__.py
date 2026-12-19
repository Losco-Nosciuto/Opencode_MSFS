"""OpenCode MSFS deterministic engine — M1 foundation.

Public modules are importable by other clients; the canonical CLI is available
as ``python -m msfs_engine``. M1 provides only the foundation services
(configuration, baseline manifest, structured errors/receipts, module
skeletons); mutation/contract services are intentionally deferred to later
milestones.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .config import EngineConfig, load_config
from .errors import ConfigError, EngineError

__all__ = ["ConfigError", "EngineConfig", "EngineError", "__version__", "load_config"]
