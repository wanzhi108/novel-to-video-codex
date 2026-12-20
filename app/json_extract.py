"""从 LLM 文本输出里宽松提取 JSON 的纯解析助手（自 scripts/main.py 迁出）。

迁移背景：架构收敛第二阶段第二批。scripts/main.py 长期独自膨胀、不 import
engines/app 层；extract_json_array / extract_json_object 是"纯文本解析、无 I/O"
的一组内聚函数，先收敛到单一来源。main.py 用同名 import，所有调用点零改动。
行为按迁移前从 main.py AST 捕获的黄金快照逐字对齐（tests/test_json_extract_migration.py）。
"""
from __future__ import annotations

import json
import re


def extract_json_array(text: str) -> list:
    """从文本中提取 JSON 数组，含截断抢救逻辑"""
    text = text.strip()
    # 1. 完整 JSON 直接解析
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    # 2. 从 markdown 代码块提取
    m = re.search(r'```(?:json)?\s*(\[.*?\])\s*```', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    # 3. 找到 [...] 范围提取
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start:end+1])
        except json.JSONDecodeError:
            pass

    # 4. 截断抢救：响应被 max_tokens 截断，JSON 数组不完整
    #    策略：找到最后一个完整的对象 }，闭合数组并解析
    bracket_start = text.find("[")
    if bracket_start == -1:
        raise ValueError(f"无法从文本中提取 JSON 数组，响应中未找到 '[': {text[:200]}")
    truncated = text[bracket_start:]
    # 从后往前找最后一个完整对象：定位 "}," 或 "}\n" 或倒数第二个 "}"
    # 尝试逐步截短，找可解析的最长前缀
    best_result = None
    # 找最后一个 }, 的位置开始尝试
    last_comma_close = truncated.rfind("},")
    if last_comma_close == -1:
        last_comma_close = truncated.rfind("}\n")
    if last_comma_close == -1:
        last_comma_close = truncated.rfind("} ]")
    if last_comma_close > 0:
        # 从该位置后一个 } 开始逐个尝试闭合
        test_end = last_comma_close + 1  # 指向 }
        while test_end > 0:
            candidate = truncated[:test_end] + "]"
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, list) and len(parsed) > 0:
                    best_result = parsed
                    break
            except json.JSONDecodeError:
                pass
            # 前移一个 }
            test_end = truncated.rfind("}", 0, test_end)
            if test_end == -1:
                break
            test_end += 1  # 指向 } 之后

    if best_result is not None:
        dropped = len(truncated) - len(truncated[:last_comma_close + 1])
        print(f"[WARN] JSON 被截断，抢救成功：{len(best_result)} 个对象，"
              f"丢弃 {dropped} 字符（含不完整对象）", flush=True)
        return best_result

    # 5. 最后尝试：找最后一个完整的 }，盲合数组
    last_brace = truncated.rfind("}")
    if last_brace > 0:
        try:
            candidate = truncated[:last_brace + 1] + "]"
            parsed = json.loads(candidate)
            if isinstance(parsed, list) and len(parsed) > 0:
                print(f"[WARN] JSON 截断，盲合抢救成功：{len(parsed)} 个对象", flush=True)
                return parsed
        except json.JSONDecodeError:
            pass

    raise ValueError(
        f"无法从文本中提取 JSON 数组（可能因 DeepSeek 输出被截断）。"
        f"请尝试缩短输入文本后重试。响应前200字符: {text[:200]}"
    )


def extract_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    m = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(text[start:end+1])
        except json.JSONDecodeError:
            pass
    raise ValueError(f"无法从文本中提取 JSON 对象: {text[:200]}")
