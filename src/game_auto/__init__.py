"""Game Auto 包根（src 布局）。

仓库根（assets/、data/、app_config.json 等）与包代码分离：
本文件所在目录是包根，仓库根在向上四层（src/game_auto/__init__.py → src/game_auto → src → 仓库根）。

版本号唯一真相在本文件的 ``__version__``：
- 打包侧由 pyproject.toml 的 ``[tool.setuptools.dynamic]`` 静态读取（不 import 本包）；
- 运行时可用 ``game_auto.__version__`` 或 ``importlib.metadata.version("game-auto")``
  （后者只在做过 ``pip install -e .`` 的机器上存在）。
口径是 CalVer（与 docs/changelog/ 里的日期标题对齐），不是语义化版本——
本项目按天迭代，版本号的用途是"报 bug 时能落到哪批改动"，不是兼容性契约。
"""

# 发版时只改这一行；不要另建 version.py，避免出现第二份版本号。
__version__ = "2026.12.26"
