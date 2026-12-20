"""只读本机 SDXL 定妆 LoRA 的张量头，不加载权重。"""
from safetensors import SafetensorError, safe_open
from local_llm import COMFY

LORAS = COMFY / "ComfyUI/models/loras"


def _sdxl(path):
    # 两种底模的 SDXL 交叉注意力输入都是 2048，输出为 640 或 1280。
    # 限定 ComfyUI 可识别的 U-Net 键，排除 LTX 音频层和未转换的 PEFT 权重。
    with safe_open(path, framework="np") as tensors:
        found = False
        for key in tensors.keys():
            if not key.startswith(("lora_unet_down_blocks_", "lora_unet_up_blocks_", "lora_unet_mid_block_",
                                   "lora_unet_input_blocks_", "lora_unet_output_blocks_", "lora_unet_middle_block_",
                                   "diffusion_model.input_blocks.", "diffusion_model.output_blocks.", "diffusion_model.middle_block.")):
                continue
            if not key.endswith((".lora_down.weight", ".lora_A.weight")):
                continue
            base, kind, _ = key.rsplit(".", 2)
            if not base.replace(".", "_").endswith(("_attn2_to_k", "_attn2_to_v")):
                continue
            pair = ".lora_up.weight" if kind == "lora_down" else ".lora_B.weight"
            down = tensors.get_slice(key).get_shape()
            up = tensors.get_slice(base + pair).get_shape()
            if len(down) != 2 or len(up) != 2 or down[1] != 2048 or up[0] not in (640,1280) or down[0] != up[1]:
                return False
            found = True
        return found


def available(style):
    if style not in ("真人", "动漫"):
        raise ValueError("未知定妆风格")
    root = LORAS.resolve()
    names = []
    for path in root.rglob("*.safetensors"):
        if style=="动漫" and path.name=="ye_xuanji_realvisxl_trial.safetensors":
            continue
        try:
            if path.resolve().is_relative_to(root) and path.is_file() and _sdxl(path):
                names.append(str(path.relative_to(root)))
        except (OSError, SafetensorError):
            continue
    return sorted(names)
