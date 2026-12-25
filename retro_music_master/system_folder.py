"""ツール全体に共通の、個人用の情報の置き場所。

原則として、ツールのフォルダの外には情報を残さない。フォルダを消せば、ツールに関わる情報もすべて消える。
"""

import os
from pathlib import Path

# 試験で置き場所を替えるための環境変数
VARIABLE = "RMM_SYSTEM"


def system_folder() -> Path:
    """使う側が、必要になったときに作る。"""
    given = os.environ.get(VARIABLE)
    return Path(given) if given else Path(__file__).resolve().parents[1] / ".system"


def redirected() -> bool:
    """置き場所を替えているか。替えている間は、以前の保存先の情報を移さない。"""
    return bool(os.environ.get(VARIABLE))
