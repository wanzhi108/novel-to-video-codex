"""架构收敛第二阶段 · 第三批迁移的回归测试。

迁移内容：`scripts/main.py` 的字幕三助手
（`_seconds_to_srt_time` / `_smart_break_text` / `_get_role_color`）→ `post/subtitles.py`
（公开名 `seconds_to_srt_time` / `smart_break_text` / `role_color`，main.py 用旧名别名导入）。

本测试固定四件事：
1. **行为等价**：与迁移前从 main.py AST 捕获的黄金快照（tests/golden/subtitle_helpers_baseline.json）逐字一致；
2. **确实搬走**：main.py 顶层不再定义这三个函数（防止"复制一份"的伪迁移）；
3. **调用面零改动**：main.py 仍以旧名别名使用（3 / 2 / 2 处）；
4. **post/subtitles.py 仍是纯逻辑**：不含网络/子进程/文件读写。
"""
import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

GOLDEN = ROOT / "tests" / "golden" / "subtitle_helpers_baseline.json"
MAIN = ROOT / "scripts" / "main.py"
TARGET = ROOT / "post" / "subtitles.py"

OLD_TO_NEW = {
    "_seconds_to_srt_time": "seconds_to_srt_time",
    "_smart_break_text": "smart_break_text",
    "_get_role_color": "role_color",
}


def _golden() -> dict:
    assert GOLDEN.exists(), "缺少迁移黄金快照（tests/golden/subtitle_helpers_baseline.json）"
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_outputs_match_golden_snapshot():
    """迁移后 post.subtitles 的公开函数输出必须与迁移前 main.py 逐字一致。"""
    from post import subtitles

    base = _golden()
    for new_name, cases in (
        ("seconds_to_srt_time", base["seconds_to_srt_time"]),
        ("smart_break_text", base["smart_break_text"]),
        ("role_color", base["role_color"]),
    ):
        fn = getattr(subtitles, new_name)
        for case in cases:
            got = fn(*case["args"])
            assert got == case["out"], (
                f"{new_name} {case['label']!r} 输出漂移: {got!r} != {case['out']!r}"
            )


def test_symbols_no_longer_defined_in_main():
    """防伪迁移：main.py 顶层不能再定义这三个函数。"""
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    still = defined & set(OLD_TO_NEW)
    assert not still, f"main.py 仍定义已被迁出的函数: {sorted(still)}"


def test_main_imports_aliases_from_post_subtitles():
    """main.py 必须以旧名别名从 post.subtitles 导入。"""
    src = MAIN.read_text(encoding="utf-8")
    assert "from post.subtitles import" in src, "main.py 未接入 post.subtitles"
    for old, new in OLD_TO_NEW.items():
        assert f"{new} as {old}" in src, f"缺少别名导入 {new} as {old}"
        assert f"def {old}(" not in src, f"main.py 里仍有 {old} 的旧定义"


def test_call_sites_not_churned():
    """调用面零改动的证据：旧名在 main.py 中仍被使用（迁移后实测 2 / 1 / 1 处）。"""
    src = MAIN.read_text(encoding="utf-8")
    assert src.count("_seconds_to_srt_time(") >= 2, "_seconds_to_srt_time 调用点数量异常"
    assert src.count("_smart_break_text(") >= 1, "_smart_break_text 调用点数量异常"
    assert src.count("_get_role_color(") >= 1, "_get_role_color 调用点数量异常"


def test_target_module_stays_pure_no_io():
    """post/subtitles.py 仍是纯逻辑：不应出现网络/子进程/文件读写。"""
    src = TARGET.read_text(encoding="utf-8")
    for bad in ("subprocess", "requests.", "urllib", "httpx", "open(", "socket"):
        assert bad not in src, f"post/subtitles.py 引入了 I/O 依赖: {bad}"
