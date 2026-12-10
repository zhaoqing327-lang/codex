"""ChromaStudio 测试。运行：python -m unittest discover -s tests -t ."""

import logging

# 测试会刻意制造各种失败场景：只保留错误级别日志，保持输出清爽
logging.getLogger("chromastudio").setLevel(logging.ERROR)
