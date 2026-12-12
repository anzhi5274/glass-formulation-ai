"""pytest 根配置：保证在仓库根目录直接运行 ``pytest`` 时能 import ``src`` 包。

tests/ 下没有 __init__.py 时，pytest 默认只会把 tests/ 加入 sys.path，
显式把仓库根目录加进来即可确保 ``from src.models import ...`` 可用。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
