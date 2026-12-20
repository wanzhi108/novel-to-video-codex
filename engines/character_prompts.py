"""角色视觉锚点的提示词构建（自 scripts/main.py 迁出）。

迁移背景：架构收敛第二阶段第四批。包含 7 个纯函数：
- character_clothing_desc / build_global_character_desc / build_canonical_character_map
- format_canonical_characters / build_scene_character_desc
- extract_char_english_from_scene_chars / translate_to_english_keywords（本地词典翻译，不调 API）

main.py 用旧名别名导入，调用点零改动；行为按迁移前 AST 捕获的黄金快照逐字对齐
（tests/test_character_prompts_migration.py）。
"""
from __future__ import annotations


def character_clothing_desc(job: JobState, scene: Scene) -> str:
    """
    v12.0: 获取本场景出场角色的着装描述，注入到 image_prompt 中确保衣物一致性

    返回: 英文着装描述字符串，如 "wearing red dress, black coat"
    """
    if not job.characters or not scene.characters:
        return ""

    scene_char_names = [n.strip() for n in scene.characters.split(",") if n.strip()]
    if not scene_char_names:
        return ""

    clothing_parts = []

    # 优先从 character_analysis 获取（15维详细信息）
    if job.character_analysis and isinstance(job.character_analysis.get('characters'), list):
        for c in job.character_analysis['characters']:
            if c.get('name', '') in scene_char_names:
                typical_clothing = c.get('typical_clothing', '')
                if typical_clothing and typical_clothing != '未提及':
                    clothing_parts.append(f"wearing {typical_clothing}")

    # 补充从 characters 获取
    if not clothing_parts:
        for char in job.characters:
            if char.name in scene_char_names and char.clothing:
                clothing_parts.append(f"wearing {char.clothing}")

    return ", ".join(clothing_parts)
    """
    构建全局角色外貌固定描述表，用于确保跨所有场景角色外貌一致。
    v6.2: 优先使用 character_analysis（15维详细信息），其次使用 characters（v6.0），最后从分镜汇总
    """
    lines = []
    
    # 优先：使用 v6.2 character_analysis（15维详细信息）
    if job.character_analysis and isinstance(job.character_analysis.get('characters'), list):
        for c in job.character_analysis['characters']:
            name = c.get('name', '未知角色')
            # 拼接外貌描述（15维中选择最重要的用于 AI 绘画）
            parts = []
            if c.get('physical_description'):
                parts.append(c['physical_description'])
            if c.get('face_detail'):
                parts.append(c['face_detail'])
            if c.get('hair_style'):
                parts.append(c['hair_style'])
            if c.get('eye_detail'):
                parts.append(c['eye_detail'])
            if c.get('skin_tone'):
                parts.append(c['skin_tone'])
            if c.get('typical_clothing'):
                parts.append(f"wearing {c['typical_clothing']}")
            if c.get('special_marks'):
                parts.append(c['special_marks'])
            desc = ', '.join([p for p in parts if p and p != '未提及'])
            if desc:
                lines.append(desc)
        if lines:
            return ', '.join(lines)
    
    # 其次：使用 v6.0 characters
    if job.characters:
        for c in job.characters:
            kling_prompt = getattr(c, 'kling_prompt', '')
            appearance = getattr(c, 'appearance', '')
            clothing = getattr(c, 'clothing', '')
            body_type = getattr(c, 'body_type', '')
            
            if kling_prompt:
                desc = kling_prompt.strip()
            else:
                parts = []
                if appearance:
                    parts.append(appearance)
                if body_type:
                    parts.append(body_type)
                if clothing:
                    parts.append(f"wearing {clothing}")
                desc = ', '.join(parts)
            if desc:
                lines.append(desc)
        if lines:
            return ', '.join(lines)
    
    # 备选：从分镜的 characters 字段汇总（去重）
    char_mentions: dict = {}
    for scene in job.scenes:
        if scene.characters and scene.characters.strip() not in ("无", ""):
            for segment in scene.characters.split(";"):
                segment = segment.strip()
                if "：" in segment or ":" in segment:
                    sep = "：" if "：" in segment else ":"
                    name = segment.split(sep)[0].strip()
                    if name not in char_mentions:
                        char_mentions[name] = segment
    
    if char_matches := extract_char_english_from_scene_chars(char_mentions.values()):
        return ', '.join(char_matches)

    return ""

def build_global_character_desc(job) -> str:
    """聚合所有角色的外貌描述，作为提示词生成时的全局上下文锚点。

    数据来源优先级：
      1. job.character_analysis（15 维详细角色分析）
      2. job.characters（v6.0 角色对象）
    若两者皆无，返回空字符串。
    """
    lines = []

    # 优先：character_analysis（15 维详细信息）
    if getattr(job, "character_analysis", None) and isinstance(job.character_analysis.get("characters"), list):
        for c in job.character_analysis["characters"]:
            name = c.get("name", "未知角色")
            parts = []
            for key in ("physical_description", "face_detail", "hair_style", "eye_detail", "typical_clothing", "special_marks"):
                val = c.get(key)
                if val and val != "未提及":
                    parts.append(val if key != "typical_clothing" else f"wearing {val}")
            desc = ", ".join(parts)
            if desc:
                lines.append(f"{name}: {desc}")

    # 其次：v6.0 characters 对象
    if not lines and getattr(job, "characters", None):
        for c in job.characters:
            name = getattr(c, "name", "")
            kling_prompt = getattr(c, "kling_prompt", "")
            appearance = getattr(c, "appearance", "")
            clothing = getattr(c, "clothing", "")
            body_type = getattr(c, "body_type", "")
            if kling_prompt:
                lines.append(f"{name}: {kling_prompt.strip()}")
            else:
                parts = []
                for val in (appearance, body_type):
                    if val and val != "未提及":
                        parts.append(val)
                if clothing and clothing != "未提及":
                    parts.append(f"wearing {clothing}")
                desc = ", ".join(parts)
                if desc:
                    lines.append(f"{name}: {desc}")

    return "\n".join(lines)

def build_canonical_character_map(job) -> dict:
    """生成角色名 -> 稳定视觉卡（权威卡），提示词生成时逐字复用。

    优先使用 character_analysis 中的 kling_prompt（英文、可直接进生成器），
    其次回退到结构化外貌字段；没有预分析时使用 v6.0 角色对象。
    """
    canon: dict[str, str] = {}

    if getattr(job, "character_analysis", None) and isinstance(job.character_analysis.get("characters"), list):
        for c in job.character_analysis["characters"]:
            name = (c.get("name") or "").strip()
            if not name:
                continue
            kling = (c.get("kling_prompt") or "").strip()
            if kling:
                canon[name] = f"{name}: {kling}"
                continue

            parts = []
            for key, label in (
                ("gender", "gender"),
                ("age_appearance", "age"),
                ("physical_description", ""),
                ("face_detail", ""),
                ("hair_style", ""),
                ("eye_detail", ""),
                ("typical_clothing", "wearing"),
                ("special_marks", ""),
                ("typical_expression", "expression"),
            ):
                val = (c.get(key) or "").strip()
                if not val or val == "未提及":
                    continue
                if label == "wearing":
                    parts.append(f"wearing {val}")
                elif label:
                    parts.append(f"{label}: {val}")
                else:
                    parts.append(val)
            if parts:
                canon[name] = f"{name}: {', '.join(parts)}"

    if not canon and getattr(job, "characters", None):
        for c in job.characters:
            name = (getattr(c, "name", "") or "").strip()
            if not name:
                continue
            kling = (getattr(c, "kling_prompt", "") or "").strip()
            if kling:
                canon[name] = f"{name}: {kling}"
                continue

            parts = []
            for val in (getattr(c, "appearance", ""), getattr(c, "body_type", "")):
                if val and val != "未提及":
                    parts.append(str(val).strip())
            clothing = (getattr(c, "clothing", "") or "").strip()
            if clothing and clothing != "未提及":
                parts.append(f"wearing {clothing}")
            if parts:
                canon[name] = f"{name}: {', '.join(parts)}"

    return canon

def format_canonical_characters(canon: dict, scene=None) -> str:
    """把权威卡渲染成 prompt 中的高优先级上下文；scene 非空时只保留本镜出场角色。"""
    if not canon:
        return "（无角色权威视觉卡）"

    if scene is not None:
        scene_blob = " ".join([
            getattr(scene, "characters", "") or "",
            getattr(scene, "description", "") or "",
            getattr(scene, "subtitle_text", "") or "",
        ])
        if scene_blob.strip():
            canon = {name: card for name, card in canon.items() if name and name in scene_blob}
        else:
            canon = {}
    if not canon:
        return "（本镜未匹配角色权威视觉卡）"
    return (
        "角色权威视觉卡（跨镜必须逐字复用，优先级最高，"
        "可覆盖上一镜连续性提示）：\n" + "\n".join(canon.values())
    )

def build_scene_character_desc(job, scene) -> str:
    """v9.9: 只构建当前场景出场角色的外貌描述，防止跨场景角色污染。

    从 scene.characters 字段解析出场角色名，然后从 job.characters /
    character_analysis 中提取对应角色的外貌，忽略未出场角色。
    """
    # 解析当前场景出场的角色名
    appearing_names = set()
    if scene.characters and scene.characters.strip() not in ("无", ""):
        for segment in scene.characters.split(";"):
            segment = segment.strip()
            if "：" in segment or ":" in segment:
                sep = "：" if "：" in segment else ":"
                name = segment.split(sep)[0].strip()
                if name:
                    appearing_names.add(name)
            elif segment:
                appearing_names.add(segment)

    if not appearing_names:
        # 无明确出场角色，返回全局描述作为兜底
        return build_global_character_desc(job)

    lines = []

    # 优先：character_analysis（15维详细信息）
    if job.character_analysis and isinstance(job.character_analysis.get('characters'), list):
        for c in job.character_analysis['characters']:
            name = c.get('name', '未知角色')
            if name not in appearing_names:
                continue
            parts = []
            if c.get('physical_description') and c['physical_description'] != '未提及':
                parts.append(c['physical_description'])
            if c.get('face_detail') and c['face_detail'] != '未提及':
                parts.append(c['face_detail'])
            if c.get('hair_style') and c['hair_style'] != '未提及':
                parts.append(c['hair_style'])
            if c.get('eye_detail') and c['eye_detail'] != '未提及':
                parts.append(c['eye_detail'])
            if c.get('typical_clothing') and c['typical_clothing'] != '未提及':
                parts.append(f"wearing {c['typical_clothing']}")
            if c.get('special_marks') and c['special_marks'] != '未提及':
                parts.append(c['special_marks'])
            desc = ', '.join(parts)
            if desc:
                lines.append(f"{name}: {desc}")

    # 其次：v6.0 characters
    if not lines and job.characters:
        for c in job.characters:
            name = getattr(c, 'name', '')
            if name not in appearing_names:
                continue
            kling_prompt = getattr(c, 'kling_prompt', '')
            appearance = getattr(c, 'appearance', '')
            clothing = getattr(c, 'clothing', '')
            body_type = getattr(c, 'body_type', '')
            if kling_prompt:
                lines.append(f"{name}: {kling_prompt.strip()}")
            else:
                parts = []
                for val in [appearance, body_type]:
                    if val and val != '未提及':
                        parts.append(val)
                if clothing and clothing != '未提及':
                    parts.append(f"wearing {clothing}")
                desc = ', '.join(parts)
                if desc:
                    lines.append(f"{name}: {desc}")

    if lines:
        return '\n'.join(lines)

    # 兜底：从分镜 characters 字段提取
    if scene.characters:
        return scene.characters

    return build_global_character_desc(job)

def extract_char_english_from_scene_chars(raw_char_list) -> list[str]:
    """从分镜 characters 字段的原始文本中提取英文外貌关键词。"""
    results = []
    for raw in raw_char_list:
        # 提取 [] 内的外貌特征片段
        import re as _re
        brackets = _re.findall(r'\[([^\]]+)\]', raw)
        if brackets:
            en_parts = []
            for b in brackets:
                translated = translate_to_english_keywords(b)
                if translated:
                    en_parts.append(translated)
            if en_parts:
                results.append(", ".join(en_parts))
    return results

def translate_to_english_keywords(chinese_text: str) -> str:
    """
    将中文描述快速转为英文关键词。
    使用简单字典匹配 +启发式规则，不依赖外部API。
    返回空字符串表示无法翻译。
    """
    import re as _re

    # 常见视觉关键词映射（v5.5 扩充至120+词条，覆盖传统中国/恐怖/现代等多种题材）
    # v6.3 扩充：从 200+ 词条扩展到 400+ 词条
    # 新增：红果漫剧高频术语
    visual_dict = {
        # ═══ 角色外貌（精细分类）═══
        "双瞳": "dual-colored heterochromia eyes, left and right eye different colors",
        "凤眼": "phoenix eyes, upturned almond eyes, elegant eye shape",
        "桃花眼": "peach blossom eyes, alluring bedroom eyes, seductive gaze",
        "丹凤眼": "slanted phoenix eyes, sharp narrow eyes",
        "杏眼": "almond shaped eyes, large round doe eyes",
        "虎牙": "sharp canine tooth, cute fang peeking from lips",
        "梨涡": "dimples when smiling, cheek dimples",
        "酒窝": "deep dimples, charming smile creases",
        "薄唇": "thin lips, narrow mouth line",
        "朱唇": "vermillion red lips, painted crimson lips",
        "剑眉": "sword-like sharp eyebrows, angular brows",
        "柳眉": "willow leaf shaped eyebrows, gentle curved brows",
        "鹅蛋脸": "oval face shape, perfect egg-shaped face",
        "瓜子脸": "heart shaped face, delicate v-line jaw",
        "国字脸": "square jaw face, strong angular face",
        "苍白": "deathly pale complexion, ashen pallor",
        "红润": "rosy healthy complexion, flushed cheeks",
        "青筋": "veins bulging, visible blue veins on temple or hands",
        "汗珠": "beads of sweat, sweat dripping down face",
        "泪痕": "tear streaks on cheeks, dried tear tracks",
        "泪光": "glistening tears in eyes, eyes shimmering with tears",
        "红眼": "reddened eyes, bloodshot eyes from crying or rage",
        "红眶": "red rimmed eyes, puffy eyelids",
        "黑眼圈": "dark circles under eyes, exhausted hollow eyes",
        "白头发": "silver white hair, aged white hair",
        "花白头发": "salt and pepper gray hair, graying streaks",
        "寸头": "buzz cut short hair, military crop haircut",
        "丸子头": "top knot bun hairstyle, high bun updo",
        "麻花辫": "braided hair, twin braids, woven plait",
        "披肩发": "shoulder length loose hair, cascading over shoulders",
        "刘海": "bangs covering forehead, fringe hairstyle",
        "散发": "disheveled loose flowing hair, wild unbound hair",
        "散发披肩": "long flowing unbound hair cascading over shoulders",
        "束发": "hair tied up, hair bound in high ponytail or bun",
        "玉冠": "jade hair crown, ornate jade headpiece",
        "发簪": "decorative hairpin, ornate hair stick",
        "金钗": "golden hairpin accessory, gold ornamental hair clasp",
        "丝带": "silk ribbon in hair, flowing ribbon hair tie",
        "斗笠": "conical bamboo hat, traditional wide brim hat",
        "面纱": "translucent face veil, mysterious face covering",
        "面具": "ornate mask covering face, mysterious half mask",
        "青铜面具": "ancient bronze mask, eerie metallic face covering",
        # 角色特征
        "清秀": "delicate refined features, elegant gentle appearance",
        "俊美": "strikingly handsome, dashing beautiful features",
        "冷峻": "cold stern appearance, severe icy demeanor",
        "沧桑": "weathered aged appearance, world-worn face",
        "儒雅": "scholarly refined elegant appearance, cultured gentleman",
        "枭雄": "ruthless warlord presence, ambitious overlord aura",
        "书生气": "bookish scholarly demeanor, intellectual appearance",
        "江湖气": "wandering martial artist aura, street-smart warrior vibe",
        # 服装细节
        "劲装": "form-fitting martial arts combat uniform",
        "战甲": "ornate battle armor, engraved metal armor plates",
        "甲胄": "full body armor, heavy plate mail armor",
        "护腕": "leather bracers wrist guards, armored vambraces",
        "披风": "flowing cape billowing, dramatic sweeping cloak",
        "斗篷": "hooded cloak, dark enveloping cloak",
        "大氅": "grand ceremonial overcoat, majestic outer robe",
        "铠袖": "armored sleeves, metal plated arm guards",
        "腰封": "ornate waist sash, embroidered waist cincher",
        "束腰": "waist cinched tight, corseted narrow waist",
        "玉佩": "jade pendant hanging from waist, ornate jade accessory",
        "令牌": "command token at waist, authority badge",
        "香囊": "fragrant sachet pouch, delicate embroidered perfume bag",
        "折扇": "folding fan in hand, elegant paper fan prop",
        "长剑": "long sword, straight double-edged blade",
        "短刀": "short blade dagger, concealed knife",
        "软剑": "flexible whip sword, chain sword, urumi blade",
        "唐刀": "tang dynasty straight sword, single edged curved tang blade",
        "枪": "spear with red tassel, long pole weapon",
        # 现代装
        "西装": "tailored business suit, sharp formal suit",
        "高定西装": "bespoke haute couture suit, luxury tailored suit",
        "衬衫": "crisp white dress shirt, button down shirt",
        "休闲装": "casual streetwear outfit, relaxed modern clothing",
        "运动服": "athletic sportswear, sleek workout outfit",
        "校服": "school uniform, neat student attire",
        "工装": "utility workwear jumpsuit, practical worker uniform",
        "礼服": "evening formal gown, elegant cocktail dress",
        "婚纱": "wedding dress, flowing white bridal gown",
        "旗袍": "traditional chinese qipao dress, figure-hugging cheongsam",
        "汉服": "traditional hanfu clothing, flowing historical chinese robes",
        "JK制服": "japanese schoolgirl sailor uniform, pleated skirt outfit",
        # 环境场景（扩充）
        "宫殿": "grand palace interior, imperial hall, magnificent court",
        "大殿": "great hall, vast imperial throne room, soaring ceiling",
        "地牢": "dark dungeon cell, underground prison chamber",
        "密室": "hidden secret chamber, concealed underground room",
        "书房": "traditional study room, scholar's private library",
        "练功房": "training hall, martial arts practice chamber",
        "悬崖": "precipice edge, sheer cliff drop, vertigo-inducing height",
        "瀑布": "thundering waterfall cascade, misty water curtain",
        "竹林": "dense bamboo forest grove, emerald bamboo thicket",
        "雪地": "vast snow-covered field, pristine white snowscape",
        "沙漠": "endless desert dunes, scorching barren wasteland",
        "战场": "war-torn battlefield, chaos and destruction",
        "废墟": "collapsed ruins rubble, shattered destroyed remains",
        "码头": "wooden dock pier, harbor waterfront",
        "船舱": "wooden ship cabin interior, cramped boat quarters",
        "花海": "endless sea of blooming flowers, vibrant flower field",
        "枫林": "crimson maple forest, autumn red leaves canopy",
        "客栈": "traditional inn interior, rustic tavern lodging",
        "茶楼": "tea house pavilion, elegant multi-story tea establishment",
        "酒楼": "bustling restaurant tavern, lively dining hall",
        "当铺": "old pawn shop, dim cluttered antique broker storefront",
        "绣楼": "young lady's boudoir pavilion, upstairs embroidery chamber",
        "闺房": "maiden's private boudoir chamber, delicate feminine room",
        # 现代场景
        "咖啡厅": "cozy cafe interior, warm coffee shop atmosphere",
        "办公室": "modern corporate office, sleek glass walled workspace",
        "会议室": "boardroom, long conference table, glass walled",
        "医院": "sterile hospital room, white medical environment",
        "教室": "bright classroom interior, rows of wooden desks",
        "书店": "cozy bookstore interior, towering bookshelves",
        "天台": "rooftop terrace, open-air rooftop with city view",
        "地下车库": "underground parking garage, dim concrete parking lot",
        "电梯间": "cramped elevator interior, mirrored elevator walls",
        # 天气/光线（精细分类）
        "暴雨": "torrential downpour, sheets of driving rain",
        "细雨": "light drizzling rain, gentle misty rain",
        "狂风": "howling gale force wind, violently whipping wind",
        "微风": "gentle breeze, soft rustling wind",
        "闪电": "lightning bolt streaking across sky, electric flash",
        "雷鸣": "thunder rumbling, storm crackling electricity",
        "彩虹": "vibrant rainbow arc across sky, prismatic light",
        "朝阳": "golden morning sunrise, dawn first light",
        "夕阳": "crimson sunset glow, warm golden hour sunset",
        "星空": "starry night sky, vast milky way galaxy",
        "极光": "aurora borealis dancing in sky, ethereal green lights",
        "血月": "blood red moon, ominous crimson lunar eclipse",
        "逆光": "dramatic backlight, subject silhouetted against bright background",
        "侧光": "side lighting, strong directional light creating depth",
        "底光": "underlighting, eerie light from below casting upward shadows",
        "顶光": "overhead lighting, harsh light from above",
        "柔光": "soft diffused gentle light, dreamy ethereal glow",
        "硬光": "harsh crisp directional light, sharp defined shadows",
        # 情绪/表情（精细分类）
        "冷笑": "cold sneer, contemptuous smirk, mocking smile",
        "苦笑": "bitter wry smile, resigned helpless smile",
        "邪笑": "sinister wicked grin, evil twisted smile",
        "狞笑": "savage cruel grin, menacing predatory smile",
        "傻笑": "goofy foolish grin, dazed silly smile",
        "泪中带笑": "smiling through tears, bittersweet tearful smile",
        "双目通红": "bloodshot crimson eyes, eyes burning red with emotion",
        "瞳孔收缩": "pupils constricting sharply, eyes narrowing to slits",
        "瞳孔放大": "pupils dilating wide, eyes widening in shock",
        "眼神一暗": "eyes darkening, gaze turning cold and dangerous",
        "眼神一亮": "eyes lighting up, sudden sparkle of hope in eyes",
        "目光如刀": "gaze sharp as blade, piercing cutting stare",
        "目光如炬": "eyes burning with intensity, fierce blazing gaze",
        "倒吸一口凉气": "gasping sharply, sharp intake of breath, stunned",
        "屏住呼吸": "holding breath, breath caught in throat",
        "咬牙切齿": "gritting teeth, jaw clenched tight with fury",
        "浑身发抖": "entire body trembling, shaking uncontrollably",
        "腿软": "legs giving way, knees buckling weak",
        "踉跄": "staggering unsteady, stumbling almost falling",
        "瘫坐": "collapsing to seated position, slumping down helpless",
        "崩溃": "breaking down completely, emotional collapse despair",
        "绝望": "utter despair, hopeless crushed expression",
        "倔强": "stubborn defiant expression, refusing to yield",
        "隐忍": "suppressed restrained emotion, biting back tears",
        "动容": "visibly moved touched, emotional expression softening",
        # 动作（精细分类）
        "拔剑": "drawing sword from sheath, blade sliding out",
        "收剑": "sheathing sword, blade sliding back into scabbard",
        "出鞘": "unsheathing weapon, blade gleaming as drawn",
        "横剑": "holding sword horizontally across body, defensive stance",
        "指剑": "pointing sword tip forward, blade aimed threateningly",
        "劈砍": "slashing downward with force, powerful sweeping cut",
        "格挡": "parrying blocking attack, blade clashing defense",
        "后跃": "leaping backward, evading with agile backflip",
        "俯冲": "diving downward, plunging descending rapidly",
        "虚影": "afterimage blur, phantom afterimage from speed",
        "残影": "residual blur trail, motion ghost afterimage",
        "瞬移": "instant teleportation, blinking from one spot to another",
        "飞身": "leaping flying through air, airborne soaring",
        "飘落": "drifting floating gently down, descending gracefully",
        "坠落": "plummeting falling, tumbling downward rapidly",
        "踉跄后退": "staggering backward reeling, stumbling retreat",
        "猛地站起": "suddenly standing up, springing to feet",
        "猛然回头": "whipping head around sharply, snapping to look back",
        "缓缓转头": "slowly turning head, deliberate measured movement",
        "扯住衣角": "clutching grabbing corner of clothing, tugging hem",
        "手指微颤": "fingers trembling slightly, subtle finger quiver",
        "双腿一软": "legs buckling collapsing, knees giving way",
        # 氛围/特效
        "杀意": "killing intent aura, murderous bloodlust presence",
        "杀气": "deadly murderous aura, oppressive killing pressure",
        "威压": "overwhelming oppressive presence, crushing authoritative aura",
        "灵气": "spiritual energy aura, ethereal mystical glow",
        "黑气": "dark malevolent energy, ominous black miasma",
        "金光": "radiant golden divine light, holy golden radiance",
        "白光": "pure white blinding light, divine white radiance",
        "血雾": "crimson blood mist spray, atomized blood particles",
        "火花": "sparks flying, embers scattering, fiery sparks",
        "冰晶": "crystalline ice shards, frozen crystal fragments",
        "花瓣飞舞": "flower petals dancing swirling in air, petal storm",
        "落叶纷飞": "autumn leaves swirling falling, rustling leaf cascade",
        # 构图术语
        "三分法": "rule of thirds composition, balanced thirds framing",
        "黄金分割": "golden ratio composition, phi grid framing",
        "对称构图": "symmetrical composition, mirror balanced framing",
        "对角线": "diagonal composition, dynamic angled framing",
        "画框构图": "frame within a frame composition, framing foreground object",
        "留白": "negative space composition, intentional empty space",
        "引导线": "leading lines converging, directional lines guiding eye",
        # 人物相关
        "年轻女子": "young adult woman", "中年男子": "middle-aged man",
        "少女": "teenage girl", "女子": "young woman", "女人": "woman",
        "男人": "man", "少年": "boy", "老妇人": "elderly woman",
        "老人": "elderly person", "孩子": "child", "女孩": "girl", "男孩": "boy",
        "长发": "long flowing hair", "短发": "short hair", "黑发": "black hair",
        "白发": "white silver hair", "马尾": "ponytail hairstyle", "束发": "hair tied back",
        "白衣": "wearing white clothing", "灰衣": "wearing grey outfit",
        "红衣": "wearing red garment", "黑衣": "wearing black attire",
        "古装": "traditional Chinese costume", "汉服": "traditional hanfu robe",
        "长袍": "wearing long flowing robe", "现代装": "modern casual clothing",
        "围裙": "wearing apron, work apron", "短褐": "wearing short coarse hemp garment",
        "深蓝色": "deep blue colored", "灰蓝色": "grey blue colored",
        # 传统中国恐怖题材
        "纸扎铺": "traditional joss paper shop, funeral paper crafts store",
        "纸人": "paper effigy, joss paper human figure",
        "竹篾": "bamboo strips, bamboo splints framework",
        "浆糊": "flour paste, starch glue on surface",
        "香炉": "incense burner, smoking incense sticks",
        "供桌": "altar table, offering table",
        "油灯": "oil lamp, flickering flame, warm glow",
        "香": "incense sticks burning, wisps of smoke",
        "铜铃": "bronze bell, metal bell", "灯笼": "paper lantern, red lantern",
        "纸马": "paper horse effigy", "旗幡": "banner flags, fluttering cloth",
        "门板": "wooden door panels, shop front shutters",
        "石板路": "cobblestone road, stone paved path",
        "屋檐": "traditional Chinese roof eaves, curved eaves",
        "傩戏": "Chinese Nuo ritual drama, exorcism performance",
        "傩戏台": "Nuo drama stage, traditional ritual platform",
        "毛笔": "ink brush, calligraphy brush", "朱砂": "red cinnabar ink, vermilion pigment",
        "暗红色": "dark crimson red, blood red",
        "青瓷": "celadon ceramic, pale green porcelain",
        "裁纸刀": "paper cutting knife, utility blade",
        "工坊": "workshop interior, artisan workshop",
        "后院": "back courtyard, rear yard",
        "雾": "mist fog haze", "雾气": "drifting mist fog",
        "山雾": "mountain mist, valley fog",
        "纸灰": "paper ash dust, burnt paper residue",
        "幽绿色": "eerie ghostly green glow",
        # 场景相关
        "海边": "by the sea, ocean shore", "山间": "in mountains, mountain path",
        "房间": "interior room", "酒店房间": "hotel room interior",
        "酒店大堂": "luxury hotel lobby", "街道": "street, road",
        "庭院": "courtyard", "电梯": "elevator interior",
        "雨中": "in the rain, raining", "夜晚": "at night, night time",
        "黄昏": "at dusk, sunset glow, golden hour", "清晨": "early morning, dawn",
        "雾中": "shrouded in mist, foggy environment",
        "店铺": "shop interior, store", "床边": "beside bed, bedroom",
        "门口": "at doorway, door frame", "舞台": "on stage, theater stage",
        "窗前": "by the window", "走廊": "corridor hallway",
        "破庙": "abandoned temple ruins", "镇子": "small town, rural village",
        "古镇": "ancient town, historic village",
        "沅江": "river scenery, riverside, water reflection",
        "木架": "wooden rack shelf, timber frame",
        "柜台": "shop counter, wooden counter desk",
        # 动作/状态
        "站着": "standing upright", "坐着": "sitting down",
        "躺着": "lying down resting", "跪着": "kneeling on ground",
        "转身": "turning around, body rotating", "跑": "running fast",
        "走": "walking slowly", "冲": "dashing rushing sprinting",
        "推开": "pushing open, door swinging open",
        "接过": "taking receiving in hand", "递来": "handing over extending",
        "发抖": "trembling shaking shivering", "回头": "looking back over shoulder",
        "低头": "head bowed down, looking down", "抬头": "looking up, face tilted up",
        "哭泣": "crying, tears streaming down face",
        "微笑": "gentle smile, slight smile", "发颤": "trembling slightly, quivering",
        "皱眉": "furrowed brows, frowning",
        "侧耳听": "listening carefully, head tilted, attentive",
        "探出": "peeking out, leaning out from",
        "蜷缩": "huddled curled up, crouching",
        "惊讶": "surprised expression, wide eyes, mouth open",
        "愤怒": "angry expression, furrowed brows, clenched fists",
        "害怕": "fearful expression, trembling, eyes wide with terror",
        "警觉": "alert watchful expression, tense posture",
        "茫然": "blank vacant expression, lost gaze",
        "手持": "holding in hand, gripping", "看着": "gazing at, looking at, staring",
        "穿上": "putting on wearing clothing", "脱下": "taking off removing",
        "点": "dabbing dotting touching with brush tip",
        "画": "drawing painting brush stroke",
        "捻": "rubbing between fingers, feeling texture",
        # 物品
        "竹条": "bamboo strip, thin bamboo slat",
        "手机": "mobile phone smartphone",
        "房卡": "hotel key card", "外套": "coat jacket",
        "桌子": "wooden table", "椅子": "wooden chair", "床": "wooden bed",
        "门": "wooden door", "窗户": "latticed window", "墙": "stone wall, aged wall",
        "水珠": "water droplets", "旋转门": "revolving glass door",
        "座钟": "antique pendulum clock, grandfather clock",
        "火盆": "brazier fire pit, burning embers",
        "被褥": "bedding futon, folded blankets",
        "血": "blood, bloodstain, crimson liquid",
        "碎布": "torn fabric scraps, shredded cloth",
        # 光线/氛围（扩充分类）
        "月光": "moonlight illuminating, silver moon glow",
        "阳光": "sunlight streaming, golden sun rays",
        "阴影": "deep shadows, dark shadow areas",
        "昏暗": "dimly lit, dark gloomy",
        "明亮": "brightly lit, well illuminated",
        "水汽": "misty moisture haze, humid air",
        "暖气": "warm indoor heating glow",
        "浓雾": "thick dense fog, low visibility",
        "风雨": "wind and rain storm, stormy weather",
        "青烟": "wispy blue smoke, curling smoke tendrils",
        "剪影": "silhouette, backlit figure outline",
        "余韵": "lingering after-effect, fading trace",
        "暗淡": "dim fading light, subdued illumination",
        "灰白": "grey white, pale ashen",
        "暗黄": "dark yellow ochre, muted gold",
        "灰蓝": "grey blue, slate blue tones",
        "暖黄": "warm yellow amber, golden warmth",
        "冷暗": "cold dark, cool shadow tones",
        "昏暗光": "dim light, low key lighting",
        "饱和": "saturated vivid colors",
        "低饱和": "desaturated muted tones, low saturation",
        "高对比": "high contrast, stark light and shadow",
        # 构图/镜头
        "前景": "foreground element, in foreground",
        "中景": "midground, middle distance",
        "背景": "background, distant backdrop",
        "远景": "wide establishing shot, panoramic view",
        "特写": "extreme close-up detail shot",
        "俯拍": "birds eye view, looking down from above",
        "仰拍": "low angle shot, looking up",
        "主光源": "key light source, main illumination",
        "色温": "color temperature lighting",
        "窗棂": "window lattice, mullioned window frame",
        "水平线": "horizon line, horizontal composition",
        "纵深感": "depth of field, layered depth",
    }

    result = chinese_text
    # 逐个替换已知关键词
    for cn, en in sorted(visual_dict.items(), key=lambda x: -len(x[0])):  # 先替换长的
        result = result.replace(cn, en)

    # 清理：移除剩余的中文字符（只保留英文+标点+数字）
    cleaned = _re.sub(r'[^\x00-\x7F\s,.:;\'"-]', '', result)
    cleaned = _re.sub(r'\s+', ' ', cleaned).strip()

    # 如果清理后内容太少，返回空字符串（避免无意义片段）
    # v9.10: 返回空时附加兜底标记，调用方检测后使用通用描述
    if len(cleaned) < 10:
        return ""
    return cleaned
