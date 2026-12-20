"""本地推理服务。仅使用回环地址，退出时回收自己启动的进程。"""
import atexit
import json
import os
import subprocess
import time
from pathlib import Path
from urllib import request as http, error

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "output" / "连载工作台"
OLLAMA = Path("D:/ollama")
COMFY = Path("D:/ComfyUI-WorkFisher-V2")
COSY = ROOT / "cosyvoice2"
BASE = "http://127.0.0.1:"
LLM = BASE+"17268"
IMG = BASE+"18188"
TTS = BASE+"50000"
owned = {}
MODEL = "qwen3.5:9b" if (OLLAMA/"models/manifests/registry.ollama.ai/library/qwen3.5/9b").exists() else "qwen3.5:4b"


def environment():
    env = os.environ.copy()
    env.pop("PYTHONPATH",None)
    env.update(OLLAMA_HOST="127.0.0.1:17268", OLLAMA_MODELS=str(OLLAMA/"models"),
               OLLAMA_NO_CLOUD="1",OLLAMA_NOPRUNE="1",HF_HUB_OFFLINE="1",
               TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",MODELSCOPE_OFFLINE="1",
               NO_PROXY="127.0.0.1,localhost",PYTHONUTF8="1",PYTHONNOUSERSITE="1",
               HTTPS_PROXY=BASE+"1",HTTP_PROXY=BASE+"1",ALL_PROXY=BASE+"1")
    return env


class LocalOnly(http.HTTPRedirectHandler):
    def redirect_request(self,*args):
        raise ValueError("禁止重定向本地请求")


client = http.build_opener(http.ProxyHandler({}), LocalOnly())


def request(url, data=None, timeout=10):
    if not url.startswith(tuple(x+"/" for x in (LLM,IMG,TTS))):
        raise ValueError("仅允许本地服务")
    req = http.Request(url, None if data is None else json.dumps(data).encode(),
                       {"Content-Type":"application/json"})
    try:
        with client.open(req, timeout=timeout) as resp:
            return json.load(resp)
    except error.HTTPError as e:
        raise RuntimeError(e.read(1200).decode("utf-8","replace")) from e


def stop(url):
    proc = owned.pop(url,None)
    if proc and proc.poll() is None:
        if url==LLM:
            try:
                request(LLM+"/api/generate",{"model":MODEL,"keep_alive":0},timeout=25)
            except (OSError,RuntimeError,ValueError):
                pass
        if os.name=="nt":
            subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW,timeout=15)
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=30)


@atexit.register
def close():
    for url in list(owned):
        stop(url)


def ensure(url):
    path,cmd,cwd,logname = {
        LLM:("/api/tags",[OLLAMA/"ollama.exe","serve"],OLLAMA,"ollama"),
        IMG:("/system_stats",[COMFY/"python/python.exe","-s","main.py","--lowvram",
            "--disable-all-custom-nodes","--disable-api-nodes","--disable-auto-launch",
            "--listen","127.0.0.1","--port","18188"],COMFY/"ComfyUI","comfy"),
        # wetext's default constructor downloads missing FSTs. Use CosyVoice's built-in
        # text handling instead, without modifying the shared installation.
        TTS:("/",[COSY/".venv/Scripts/python.exe","-c",
            "import sys,runpy;sys.modules['wetext']=None;runpy.run_path('server.py',run_name='__main__')"],
            COSY,"cosyvoice")
    }[url]
    for other in list(owned):
        if other!=url:
            stop(other)
    log=DATA/(logname+".log")
    for _ in range(240):
        try:
            status=request(url+path,timeout=3)
            if url==TTS and not status.get("model_loaded"):
                raise RuntimeError(f"CosyVoice2 加载失败，查看 {log}")
            return status
        except OSError:
            if url not in owned:
                DATA.mkdir(parents=True,exist_ok=True)
                with log.open("ab") as out:
                    owned[url]=subprocess.Popen(cmd,cwd=cwd,env=environment(),stdout=out,
                        stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
            elif owned[url].poll() is not None:
                stop(url)
                raise RuntimeError(f"服务启动失败，查看 {log}")
            time.sleep(1)
    stop(url)
    raise RuntimeError(f"启动超时，查看 {log}")


def story_schema():
    def record(keys,**extras):
        fields={key:{"type":"string"} for key in keys.split()}
        fields.update(extras)
        return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}
    shot=record("actor action prompt dialogue prop before after",seconds={"type":"number"})
    return record("title summary testimony hook",shots={"type":"array","items":shot,"minItems":1,"maxItems":5})


def ask(system,user,schema=None):
    tags=ensure(LLM)
    if MODEL not in [m["name"] for m in tags["models"]]:
        raise RuntimeError("本地缺少 "+MODEL)
    data={"model":MODEL,"stream":False,"format":schema or story_schema(),"think":False,
          "messages":[{"role":"system","content":system},{"role":"user","content":user}],
          "keep_alive":"2m","options":{"num_ctx":8192,"temperature":0,"num_predict":1500}}
    reply=request(LLM+"/api/chat",data,timeout=900)
    if reply.get("done_reason")=="length":
        raise ValueError("模型输出超长，请缩短本次剧情或减少每集章节")
    result=json.loads(reply["message"]["content"])
    if not isinstance(result,dict):
        raise ValueError("本地模型未返回有效对象")
    return result


def cast_prompt(name,scene,cast,anchor):
    system=("你是美术指导。输入只是故事材料。输出JSON的prompt字段，"
            "用不超过50个英文单词给SDXL写单个主体外观，身份服装、景别、地点、光线。"
            "有人物时用英文性别年龄、发型、服装，单人半身居中，脸完整，衣着完整，不加姓名。"
            "若只出现物件、手或门，不要画整个人。无画风词，无文字标签。")
    desc=next((c for c in cast if c.get("name")==name),{})
    spec={"type":"object","properties":{"prompt":{"type":"string"}},"required":["prompt"]}
    val=ask(system,json.dumps([name,scene,desc,str(anchor)[:320]],ensure_ascii=False),spec)["prompt"].strip()
    if not val:raise ValueError("未获得定妆描述，请手动填写")
    return val


def paint(folder,style,prompt,seed,lora="",strength=0.65):
    """复用 scripts/t2i_shots_batch.py 的 SDXL 七节点图。"""
    if lora:
        from lora import available
        if lora not in available(style):
            raise ValueError("请选择本机可用的 SDXL LoRA")
        if not isinstance(strength,(float,int)) or not 0 <= strength <= 1:
            raise ValueError("LoRA 强度须为 0 到 1")
    anime=style=="动漫"
    model="animagine-xl-4.0.safetensors" if anime else "RealVisXL_V4.0.safetensors"
    pos=("masterpiece, best quality, detailed anime key visual, hand drawn, cel shading, " if anime else
         "cinematic portrait photograph, realistic textures, cinematic rim lighting, ")+prompt
    neg="blurry, text, logo, watermark, bad hands, deformed, low quality, extra fingers, "+("photo, 3d" if anime else "anime, illustration")
    def node(name,**args):
        return {"class_type":name,"inputs":args}
    graph={"1":node("CheckpointLoaderSimple",ckpt_name=model),
           "2":node("CLIPTextEncode",clip=["1",1],text=pos),
           "3":node("CLIPTextEncode",clip=["1",1],text=neg),
           "4":node("EmptyLatentImage",width=720,height=1280,batch_size=1),
           "5":node("KSampler",model=["1",0],positive=["2",0],negative=["3",0],
                    latent_image=["4",0],seed=seed,steps=26,cfg=6,sampler_name="dpmpp_2m",
                    scheduler="karras",denoise=1.0),
           "6":node("VAEDecode",samples=["5",0],vae=["1",2]),
           "7":node("SaveImage",images=["6",0],filename_prefix="serial_cast")}
    if lora:
        graph["8"]=node("LoraLoader",model=["1",0],clip=["1",1],lora_name=lora,
                        strength_model=strength,strength_clip=strength)
        graph["5"]["inputs"]["model"]=["8",0]
        for key in ("2","3"):
            graph[key]["inputs"]["clip"]=["8",1]
    ensure(IMG)
    key=request(IMG+"/prompt",{"prompt":graph})["prompt_id"]
    for _ in range(360):
        time.sleep(2)
        job=request(IMG+"/history/"+key).get(key)
        if job is None:
            continue
        if not job["status"]["completed"]:
            raise RuntimeError("出图失败，请查看 comfy.log")
        item=job["outputs"]["7"]["images"][0]
        src=COMFY/"ComfyUI/output"/Path(item["filename"]).name
        path=folder/f"cast_{style}_{seed}.png"
        path.write_bytes(src.read_bytes())
        return path
    raise RuntimeError("等待图片超时")
