"""Vector 数据中台与 Agent 后端。"""

import os

# 避免 Haystack 在只读或非 root 容器中向 ~/.haystack 写入遥测数据。
os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")
