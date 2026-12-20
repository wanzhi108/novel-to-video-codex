"""架构收敛第二阶段 · 第二批迁移的回归测试。

迁移内容：`scripts/main.py` 的两个 LLM 输出 JSON 提取助手
（`extract_json_array` / `extract_json_object`）→ `app/json_extract.py`。

本测试固定四件事：
1. **行为等价**：与迁移前从 main.py AST 捕获的黄金快照（tests/golden/json_extract_baseline.json）逐字一致；
2. **确实搬走**：main.py 里不再有这两个定义（防止"复制一份"的伪迁移）；
3. **调用面零改动**：main.py 仍以同名直接使用，调用点未改；
4. **迁移目标是纯逻辑**：不含网络/子进程/文件读写的 I/O 依赖。
"""
import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

GOLDEN = ROOT / "tests" / "golden" / "json_extract_baseline.json"
MAIN = ROOT / "scripts" / "main.py"
TARGET = ROOT / "app" / "json_extract.py"
MIGRATED = ("extract_json_array", "extract_json_object")

ARRAY_CASES = {
    "full": '[{"a": 1}, {"b": 2}]',
    "fenced": '这是结果：\n```json\n[{"a":1},{"b":2}]\n```\n结束',
    "text_around": 'Here you go: [{"a": 1}, {"b": 2}] done',
    "truncated_after_obj": '[{"a": 1}, {"b": 2}, {"c": 3',
    "truncated_mid_key": '[{"a": 1}, {"b":',
    "nested": '[{"a": [1,2], "b": {"x": "y"}}]',
    "chinese": '[{"角色": "叶玄机", "台词": "起了？"}]',
    "no_bracket": '完全没有数组',
    "empty_array": '[]',
    "bare_array": '[1,2,3]',
    "fenced_no_lang": '```\n[{"k": "v"}]\n```',
}

OBJECT_CASES = {
    "full": '{"a": 1, "b": 2}',
    "fenced": '```json\n{"a": 1}\n```',
    "text_around": 'prefix {"a": 1} suffix',
    "chinese": '{"角色": "叶玄机"}',
    "invalid": 'no object here',
    "nested": '{"a": {"b": [1,2]}}',
    "empty_obj": '{}',
}


def _golden() -> dict:
    assert GOLDEN.exists(), "缺少迁移黄金快照（tests/golden/json_extract_baseline.json）"
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def test_outputs_match_golden_snapshot():
    """迁移后的模块输出必须与迁移前 main.py 的输出逐字一致（含异常消息）。"""
    from app import json_extract

    base = _golden()
    for name, cases, inputs in (
        ("extract_json_array", base["array"], ARRAY_CASES),
        ("extract_json_object", base["object"], OBJECT_CASES),
    ):
        fn = getattr(json_extract, name)
        for case, expected in cases.items():
            text = inputs[case]
            if "ok" in expected:
                got = fn(text)
                assert got == expected["ok"], f"{name} {case!r} 输出漂移: {got!r} != {expected['ok']!r}"
            else:
                try:
                    got = fn(text)
                except Exception as exc:  # noqa: BLE001 - 比对异常类型与消息原文
                    got_msg = type(exc).__name__ + ": " + str(exc)
                    assert got_msg == expected["error"], f"{name} {case!r} 异常消息漂移: {got_msg!r}"
                else:
                    raise AssertionError(f"{name} {case!r} 应抛异常却返回 {got!r}")


def test_symbols_no_longer_defined_in_main():
    """防伪迁移：main.py 顶层不能再定义这两个函数（只能导入）。"""
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    still = defined & set(MIGRATED)
    assert not still, f"main.py 仍定义已被迁出的函数: {sorted(still)}"


def test_main_imports_migrated_module():
    """main.py 必须从 app.json_extract 导入这两个函数。"""
    src = MAIN.read_text(encoding="utf-8")
    assert "from app.json_extract import" in src, "main.py 未接入 app.json_extract"
    for name in MIGRATED:
        assert name in src, f"main.py 缺少 {name} 的引用/别名"
        assert f"def {name}(" not in src, f"main.py 里仍有 {name} 的旧定义"


def test_call_sites_not_churned():
    """调用面零改动的证据：两个函数在 main.py 中仍被大量使用（迁移时实测 4 / 10 处）。"""
    src = MAIN.read_text(encoding="utf-8")
    assert src.count("extract_json_array(") >= 3, "extract_json_array 调用点数量异常"
    assert src.count("extract_json_object(") >= 5, "extract_json_object 调用点数量异常"


def test_migrated_module_is_pure_logic_no_io():
    """迁移目标是纯文本解析：源码里不应出现网络/子进程/文件写。"""
    assert TARGET.exists(), "缺少 app/json_extract.py"
    src = TARGET.read_text(encoding="utf-8")
    for bad in ("subprocess", "requests.", "urllib", "httpx", "open(", "socket"):
        assert bad not in src, f"迁移模块引入了 I/O 依赖: {bad}"
