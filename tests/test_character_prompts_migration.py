"""架构收敛第二阶段 · 第四批迁移的回归测试。

迁移内容：`scripts/main.py` 的角色描述构建 7 函数
（`_get_character_clothing_desc` / `_build_global_character_desc` /
`_build_canonical_character_map` / `_format_canonical_characters` /
`_build_scene_character_desc` / `_extract_char_english_from_scene_chars` /
`_translate_to_english_keywords`）→ `engines/character_prompts.py`（公开名去掉前导下划线），
main.py 用旧名别名导入。

本测试固定四件事：
1. **行为等价**：与迁移前从 main.py AST 捕获的黄金快照（tests/golden/character_prompts_baseline.json）逐字一致；
2. **确实搬走**：main.py 顶层不再定义这 7 个函数；
3. **调用面零改动**：main.py 仍以旧名别名使用；
4. **迁移模块是纯逻辑**：不含网络/子进程/文件读写。
"""
import ast
import json
import pathlib
import sys
from types import SimpleNamespace as NS

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

GOLDEN = ROOT / "tests" / "golden" / "character_prompts_baseline.json"
MAIN = ROOT / "scripts" / "main.py"
TARGET = ROOT / "engines" / "character_prompts.py"

OLD_TO_NEW = {
    "_get_character_clothing_desc": "character_clothing_desc",
    "_build_global_character_desc": "build_global_character_desc",
    "_build_canonical_character_map": "build_canonical_character_map",
    "_format_canonical_characters": "format_canonical_characters",
    "_build_scene_character_desc": "build_scene_character_desc",
    "_extract_char_english_from_scene_chars": "extract_char_english_from_scene_chars",
    "_translate_to_english_keywords": "translate_to_english_keywords",
}

ANALYSIS = {"characters": [
    {"name": "叶玄机", "gender": "female", "age_appearance": "early 20s",
     "physical_description": "slim young woman", "face_detail": "oval face, soft jaw",
     "hair_style": "black hair pinned up", "eye_detail": "dark almond eyes",
     "skin_tone": "pale", "typical_clothing": "teal cross-collar robe",
     "special_marks": "copper crescent pendant", "typical_expression": "calm composed",
     "kling_prompt": ""},
    {"name": "掌柜", "gender": "male", "age_appearance": "50s",
     "physical_description": "bald middle-aged man", "face_detail": "round face",
     "hair_style": "bald", "eye_detail": "narrow eyes", "skin_tone": "weathered",
     "typical_clothing": "未提及", "special_marks": "未提及",
     "typical_expression": "wary", "kling_prompt": "a bald shopkeeper, dark green jacket, narrow eyes"},
    {"name": "", "physical_description": "no name should be skipped"},
]}

CHARS = [
    NS(name="叶玄机", clothing="teal robe", appearance="young woman", body_type="slim", kling_prompt=""),
    NS(name="掌柜", clothing="dark green jacket", appearance="bald man", body_type="stocky",
       kling_prompt="bald shopkeeper, dark green jacket"),
    NS(name="配角", clothing="", appearance="", body_type="", kling_prompt=""),
]


def job(characters=None, character_analysis=None, scenes=None):
    return NS(characters=characters, character_analysis=character_analysis, scenes=scenes or [])


def scene(characters="", description="", subtitle_text=""):
    return NS(characters=characters, description=description, subtitle_text=subtitle_text)


CANON = {"叶玄机": "叶玄机: female, dark almond eyes", "掌柜": "掌柜: bald shopkeeper, dark green jacket"}


def _golden() -> dict:
    assert GOLDEN.exists(), "缺少迁移黄金快照（tests/golden/character_prompts_baseline.json）"
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _cases(mod):
    """按黄金快照的 section 名构造同样的输入（与 capture 脚本一一对应）。"""
    return {
        "get_character_clothing_desc": {
            "empty_job": lambda: mod.character_clothing_desc(job([], None), scene("叶玄机")),
            "empty_scene": lambda: mod.character_clothing_desc(job(CHARS, None), scene()),
            "analysis_clothing": lambda: mod.character_clothing_desc(job(CHARS, ANALYSIS), scene("叶玄机,掌柜")),
            "fallback_clothing": lambda: mod.character_clothing_desc(job(CHARS, None), scene("叶玄机,掌柜")),
            "strip_names": lambda: mod.character_clothing_desc(job(CHARS, None), scene(" 叶玄机 , 掌柜 ")),
            "scene_chars_fallback": lambda: mod.character_clothing_desc(
                job([NS(name="X", clothing="", appearance="", body_type="", kling_prompt="")], None,
                    [scene("叶玄机：[杏眼]")]), scene("叶玄机")),
        },
        "build_global_character_desc": {
            "analysis": lambda: mod.build_global_character_desc(job(CHARS, ANALYSIS)),
            "characters_only": lambda: mod.build_global_character_desc(job(CHARS, None)),
            "empty": lambda: mod.build_global_character_desc(job([], None)),
        },
        "build_canonical_character_map": {
            "analysis": lambda: mod.build_canonical_character_map(job(CHARS, ANALYSIS)),
            "characters": lambda: mod.build_canonical_character_map(job(CHARS, None)),
            "empty": lambda: mod.build_canonical_character_map(job([], None)),
        },
        "format_canonical_characters": {
            "empty": lambda: mod.format_canonical_characters({}, None),
            "no_scene": lambda: mod.format_canonical_characters(dict(CANON), None),
            "scene_match": lambda: mod.format_canonical_characters(
                dict(CANON), scene("叶玄机：站在柜台后", "她低声说话", "起了？")),
            "scene_no_match": lambda: mod.format_canonical_characters(dict(CANON), scene("路人甲")),
            "scene_blank_blob": lambda: mod.format_canonical_characters(dict(CANON), scene()),
        },
        "build_scene_character_desc": {
            "analysis_match": lambda: mod.build_scene_character_desc(
                job(CHARS, ANALYSIS), scene("叶玄机：站在柜台后")),
            "colon_names": lambda: mod.build_scene_character_desc(
                job(CHARS, ANALYSIS), scene("叶玄机：站在柜台后;掌柜:擦柜台")),
            "characters_match": lambda: mod.build_scene_character_desc(job(CHARS, None), scene("叶玄机;掌柜")),
            "comma_no_match": lambda: mod.build_scene_character_desc(job(CHARS, None), scene("叶玄机,掌柜")),
            "fallback_scene_text": lambda: mod.build_scene_character_desc(job([], None), scene("随便写")),
            "fallback_global": lambda: mod.build_scene_character_desc(job(CHARS, ANALYSIS), scene("")),
        },
        "extract_char_english_from_scene_chars": {
            "single": lambda: mod.extract_char_english_from_scene_chars(["叶玄机[杏眼]"]),
            "two_brackets": lambda: mod.extract_char_english_from_scene_chars(["叶玄机[杏眼][旗袍]"]),
            "no_bracket": lambda: mod.extract_char_english_from_scene_chars(["没有方括号的角色"]),
            "unknown_word": lambda: mod.extract_char_english_from_scene_chars(["[未知词]"]),
            "two_items": lambda: mod.extract_char_english_from_scene_chars(["A[杏眼]", "B[旗袍]"]),
            "empty": lambda: mod.extract_char_english_from_scene_chars([]),
        },
        "translate_to_english_keywords": {
            "single": lambda: mod.translate_to_english_keywords("杏眼"),
            "sentence": lambda: mod.translate_to_english_keywords("她有一双杏眼，穿着旗袍站在门口"),
            "short": lambda: mod.translate_to_english_keywords("好"),
            "empty": lambda: mod.translate_to_english_keywords(""),
            "unknown_cn": lambda: mod.translate_to_english_keywords("完全未知的内容"),
            "mixed": lambda: mod.translate_to_english_keywords("dual-colored eyes 杏眼 test"),
        },
    }


def test_outputs_match_golden_snapshot():
    """迁移后 engines.character_prompts 的公开函数输出必须与迁移前 main.py 逐字一致。"""
    from engines import character_prompts as mod

    base = _golden()
    cases = _cases(mod)
    for section, golden_cases in base.items():
        assert section in cases, f"测试缺少 section: {section}"
        for label, expected in golden_cases.items():
            assert label in cases[section], f"{section} 缺少用例 {label!r}"
            got = cases[section][label]()
            assert got == expected, f"{section}.{label} 输出漂移:\n{got!r}\n!=\n{expected!r}"


def test_symbols_no_longer_defined_in_main():
    """防伪迁移：main.py 顶层不能再定义这 7 个函数。"""
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    defined = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    still = defined & set(OLD_TO_NEW)
    assert not still, f"main.py 仍定义已被迁出的函数: {sorted(still)}"


def test_main_imports_aliases_from_engines_character_prompts():
    """main.py 必须以旧名别名从 engines.character_prompts 导入。"""
    src = MAIN.read_text(encoding="utf-8")
    assert "from engines.character_prompts import" in src, "main.py 未接入 engines.character_prompts"
    for old, new in OLD_TO_NEW.items():
        assert f"{new} as {old}" in src, f"缺少别名导入 {new} as {old}"
        assert f"def {old}(" not in src, f"main.py 里仍有 {old} 的旧定义"


def test_call_sites_not_churned():
    """调用面零改动的证据：旧名在 main.py 中仍被使用。

    `_extract_char_english_from_scene_chars` 的唯一调用者在同批迁走（现为模块内部调用），
    因此 main.py 里已无它的直接调用点——它仍保留别名导入（见上一个测试）。
    """
    src = MAIN.read_text(encoding="utf-8")
    for old in OLD_TO_NEW:
        if old == "_extract_char_english_from_scene_chars":
            continue
        assert src.count(old + "(") >= 1, f"{old} 调用点丢失"


def test_migrated_module_stays_pure_no_io():
    """engines/character_prompts.py 是纯逻辑：不应出现网络/子进程/文件读写。"""
    assert TARGET.exists(), "缺少 engines/character_prompts.py"
    src = TARGET.read_text(encoding="utf-8")
    for bad in ("subprocess", "requests.", "urllib", "httpx", "open(", "socket"):
        assert bad not in src, f"迁移模块引入了 I/O 依赖: {bad}"
