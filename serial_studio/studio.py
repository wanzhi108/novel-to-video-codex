"""墨影流光 · 连载工作台，独立本地入口。"""
import base64
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, parse_qs

import local_llm as inference

HERE=Path(__file__).resolve().parent
ROOT=inference.DATA
sys.path.insert(0,str(HERE.parent))
from app import novelforge_handoff

HOST="127.0.0.1:7867"
STYLES=("真人","动漫")
LOCK=threading.Lock()
CANCEL=threading.Event()
JOB={"busy":False,"message":"就绪","error":False,"project":""}


def safe_file(folder,name):
    if not isinstance(name,str) or not name or any(c in name for c in (":","\\","\0")):
        raise ValueError("无效的相对路径")
    path=(folder/name).resolve()
    if not path.is_relative_to(folder.resolve()) or path==folder.resolve():
        raise ValueError("路径越界")
    return path


def project(pid):
    if not re.fullmatch(r"[a-f0-9]{12}|demo",pid):
        raise ValueError("无效项目")
    return safe_file(ROOT,pid)


def save(folder,data):
    tmp=folder/"project.tmp"
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    os.replace(tmp,folder/"project.json")


def load(folder):
    return json.loads((folder/"project.json").read_text(encoding="utf8"))


def read_source(name,text):
    if name.lower().endswith(".json"):
        data=novelforge_handoff.to_storyboard_input(novelforge_handoff.validate(json.loads(text)))
        return data["novel_text"],data["characters"],data["style_anchor"]
    if not text.strip():
        raise ValueError("请先输入剧情或导入书稿")
    return text,[],""


def create(title,name,text,count):
    source,cast,anchor=read_source(name,text.lstrip("\ufeff"))
    source=source.replace("\r\n","\n").replace("\r","\n")
    if not 1<=int(count)<=20:
        raise ValueError("每集章数需要在 1 到 20 之间")
    folder=project(secrets.token_hex(6))
    folder.mkdir(parents=True)
    (folder/"source.txt").write_text(source,encoding="utf8")
    data={"id":folder.name,"title":title.strip()[:90] or "新作","cast":cast,
          "anchor":anchor,"count":int(count),"episodes":[],"warnings":[],"refs":{}}
    save(folder,data)
    return folder


def check_continuity(data):
    seen={}
    issues=[]
    for ep in data["episodes"]:
        for s in ep["shots"]:
            prop=s.get("prop","").strip()
            if prop in ("","无","未交代","未知","N/A"):
                continue
            before=s.get("before","").strip()
            if prop in seen and before and before!=seen[prop][1]:
                prev,pos=seen[prop]
                issues.append(f"{prop} · {prev} 结束在「{pos}」，{s['id']} 开始在「{before}」，请核对交接。")
            if s.get("after","").strip():
                seen[prop]=(s["id"],s["after"].strip())
    return issues


def invalidate(s,styles=STYLES):
    for style in styles:
        old=s.get("takes",{}).pop(style,None)
        if old:
            s.setdefault("history",[]).append(dict(old,style=style,approved=False))


def update_shot(s,changes):
    diff={}
    for field in ("actor","speaker","action","prompt","dialogue","prop","before","after","seconds","notes"):
        if field not in changes:
            continue
        val=changes[field]
        if field=="seconds":
            val=float(val)
            if not 1<=val<=4.4:
                raise ValueError("取用时长须在 1 到 4.4 秒之间")
        elif not isinstance(val,str) or len(val)>3000 or (field=="action" and not val.strip()):
            raise ValueError("动作不能为空，单个字段最多 3000 字")
        if s.get(field,"")!=val:
            diff[field]=val
    if diff.keys() & {"dialogue","actor","speaker"}:
        s.pop("voice",None)
    if diff.keys() & {"actor","action","prompt"}:
        invalidate(s)
    elif diff.keys() - {"notes"}:
        for t in s.get("takes",{}).values():
            t["approved"]=False
            if "seconds" in diff:
                t.pop("inspection",None)
    s.update(diff)
    return bool(diff.keys()-{"notes"})


def bind(data,shot,style,ref,shared):
    actor=shot.get("actor","")
    if shared and actor and actor!="无":
        data.setdefault("refs",{}).setdefault(actor,{})[style]=ref
        shot.setdefault("refs",{}).pop(style,None)
        for ep in data["episodes"]:
            for other in ep["shots"]:
                if other.get("actor")!=actor:
                    continue
                other.get("takes",{}).get(style,{}).pop("inspection",None)
                if not other.get("refs",{}).get(style):
                    invalidate(other,[style])
                    ep.get("exports",{}).pop(style,None)
    else:
        shot.setdefault("refs",{})[style]=ref
        invalidate(shot,[style])


def reference(data,shot,style):
    return shot.get("refs",{}).get(style) or data.get("refs",{}).get(shot["actor"],{}).get(style)


def progress(msg):
    JOB["message"]=str(msg)
    if CANCEL.is_set():
        raise ValueError("已在任务边界停止，完成的片段已保留。")


def upload(folder,body,allowed):
    ext=Path(body["filename"]).suffix.lower()
    if ext not in allowed:
        raise ValueError("文件格式不受支持")
    raw=base64.b64decode(body["content"],validate=True)
    if not raw:
        raise ValueError("文件为空")
    path=folder/("asset_"+secrets.token_hex(8)+ext)
    path.write_bytes(raw)
    return path


def inspect_shot(folder,data,shot,style):
    from identity import inspect_take
    take=shot.get("takes",{}).get(style)
    if not take:
        raise ValueError("请先生成镜头")
    # 角色有固定母版时，避免用本镜自己的定妆图掩盖跨镜漂移。
    ref=data.get("refs",{}).get(shot["actor"],{}).get(style) or reference(data,shot,style)
    try:
        if not ref:
            raise ValueError("缺少角色母版或本镜参考")
        report=inspect_take(folder,safe_file(folder,ref),safe_file(folder,take["path"]),
                            style,take.get("offset",0),shot["seconds"])
    except Exception as err:
        report={"verdict":f"复核失败 · {err}"}
    take["inspection"]=dict(report,reference=ref)
    return report["verdict"]


def execute(folder,req):
    cmd=req["cmd"]
    style=req.get("style",STYLES[0])
    if style not in STYLES:
        raise ValueError("未知风格")
    data=load(folder)
    if cmd=="plan":
        from story import plan_story
        if data["episodes"]:
            raise ValueError("请新建项目再改编，避免覆盖现有分镜")
        progress("本地编剧正在分析原文，可在中断后继续")
        result=plan_story(folder,(folder/"source.txt").read_text(encoding="utf8"),data["count"],progress)
        data.update(result,model=inference.MODEL)
        save(folder,data)
        return f"已完成 {len(data['episodes'])} 集草稿，请核对台词、角色和道具。"

    ep=next((e for e in data["episodes"] if e["id"]==req.get("episode")),None)
    if ep is None: raise ValueError("请选集")
    shots=ep["shots"]
    shot=next((s for s in shots if s["id"]==req.get("shot")),None)
    if not shot: raise ValueError("请选镜头")
    if cmd=="edit":
        if update_shot(shot,req["fields"]):
            for later in data["episodes"][data["episodes"].index(ep)+1:]:
                later["review"]=True
        ep["memo"]=str(req.get("memo",""))[:3000]
    elif cmd=="checked":
        ep.pop("review",None)
    elif cmd in ("insert","remove"):
        if cmd=="insert":
            n=1+max(int(s["id"].split("-S")[-1]) for s in shots)
            shots.insert(shots.index(shot)+1,dict(id=f"{ep['id']}-S{n:03}",actor="",prompt="",action="补拍动作",dialogue="",seconds=3,prop="",before="",after=""))
        else:
            if len(shots)==1: raise ValueError("每集至少保留一镜")
            data.setdefault("removed",[]).append(shots.pop(shots.index(shot)))
        for later in data["episodes"][data["episodes"].index(ep)+1:]:
            later["review"]=True
    elif cmd=="cast":
        missing={}
        for s in shots:
            if not reference(data,s,style):
                key=s["actor"] if s["actor"] not in ("","无","空镜") else s["id"]
                missing.setdefault(key,s)
        if not missing:return "本集已全部绑定参考图。"
        for key,s in missing.items():
            progress(f"正在整理{style}参考描述 · {key}")
            descriptions=s.setdefault("portrait",{})
            if not descriptions.get(style):
                descriptions[style]=inference.cast_prompt(s["actor"],s["prompt"] or s["action"],data["cast"],data["anchor"])
                save(folder,data)
        for key,s in missing.items():
            progress(f"正在生成{style}参考图 · {key}")
            path=inference.paint(folder,style,s["portrait"][style],secrets.randbits(32))
            bind(data,s,style,path.name,key!=s["id"])
            save(folder,data)
        return f"已补充 {len(missing)} 张参考图，请逐镜检查构图。"
    elif cmd in ("paint","photo"):
        if cmd=="photo":
            path=upload(folder,req,{".png",".jpg",".jpeg",".webp"})
        else:
            progress("正在本机生成角色母版，首次启动 ComfyUI 需要一点时间")
            if not req["portrait"].strip():raise ValueError("请填写定妆描述")
            name=req.get("lora","")
            weight=req.get("strength",0.65)
            path=inference.paint(folder,style,req["portrait"],secrets.randbits(32),lora=name,strength=weight)
            shot.setdefault("portrait",{})[style]=req["portrait"]
            if name:
                data.setdefault("portrait_loras",{})[path.name]=dict(name=name,strength=weight)
        bind(data,shot,style,path.name,req.get("shared",True))
    elif cmd=="voice":
        speaker=shot.get("speaker") or shot["actor"]
        if not speaker or not req["transcript"].strip():
            raise ValueError("请填说话人和样音原话")
        ref=upload(folder,req,{".wav"})
        data.setdefault("voices",{})[speaker]={"file":ref.name,"text":req["transcript"]}
        for e in data["episodes"]:
            for s in e["shots"]:
                if (s.get("speaker") or s["actor"])==speaker and s.pop("voice",None):
                    e.pop("exports",None)
                    for t in s.get("takes",{}).values(): t["approved"]=False
    elif cmd in ("dub","duball"):
        from media import dub
        for s in shots if cmd=="duball" else [shot]:
            if not s["dialogue"] or (cmd=="duball" and s.get("voice")):continue
            speaker=s.get("speaker") or s["actor"]
            v=data.get("voices",{}).get(speaker)
            if not v:raise ValueError(f"{s['id']} 请先为 {speaker} 绑定授权音色")
            progress(f"{s['id']} · 本地配音中")
            inference.ensure(inference.TTS)
            wav=dub(folder,s,safe_file(folder,v["file"]),v["text"])
            s["voice"]=wav.relative_to(folder).as_posix()
            for t in s.get("takes",{}).values(): t["approved"]=False
            ep.pop("exports",None)
            save(folder,data)
    elif cmd in ("inspect","inspectall"):
        found=0
        for s in shots if cmd=="inspectall" else [shot]:
            if cmd=="inspectall" and not s.get("takes",{}).get(style):
                continue
            progress(f"{s['id']} · 正在对照角色母版")
            result=inspect_shot(folder,data,s,style)
            found+=1
            save(folder,data)
        if not found:
            raise ValueError("本集还没有生成镜头")
        return result if found==1 else f"已复核 {found} 个镜头，详情见各镜对照图。"
    elif cmd in ("render","batch","preflight","retake"):
        from render import render_shot
        inference.close()
        selected=[s for s in shots if not (s.get("takes",{}).get(style,{}).get("approved")
                  and safe_file(folder,s["takes"][style]["path"]).is_file())] if cmd=="batch" else [shot]
        if not selected: return "本集该风格已全部采用。"
        missing=[s["id"] for s in selected if not reference(data,s,style)]
        if missing:raise ValueError("需要先绑定参考图 · "+"、".join(missing[:12]))
        for idx,s in enumerate(selected,1):
            progress(f"{s['id']} · {style} · FastH3 {idx}/{len(selected)}")
            ref=safe_file(folder,reference(data,s,style))
            task=render_shot(folder,s,style,ref,dry_run=cmd=="preflight",retake=cmd=="retake")
            if cmd=="preflight": return "当前镜头通过 FastH3 参数预检，未渲染。"
            old=s.get("takes",{}).get(style,{})
            if old.get("path")!=task["path"]:
                invalidate(s,[style])
                s.setdefault("takes",{})[style]=dict(task,approved=False,offset=0)
                ep.get("exports",{}).pop(style,None)
                save(folder,data)
            take=s["takes"][style]
            if not take.get("inspection",{}).get("sheet"):
                progress(f"{s['id']} · 正在对照角色母版")
                inspect_shot(folder,data,s,style)
                save(folder,data)
        return "镜头任务完成，请查看对照图并播放确认。"
    elif cmd=="approve":
        t=shot["takes"][style]
        start=float(req.get("offset",0))
        if not 0<=start<=107/24-float(shot["seconds"]):
            raise ValueError("入点加取用时长不能超过 4.458 秒")
        if not safe_file(folder,t["path"]).is_file():raise ValueError("视频文件已丢失")
        if start!=t.get("offset",0): t.pop("inspection",None)
        t.update(offset=start,approved=bool(req["approved"]))
    elif cmd=="compose":
        from media import compose
        if ep.get("review"):raise ValueError("前集有改动，请复核本集后确认")
        progress("本地剪辑与字幕合成中")
        path=compose(folder,ep,style)
        ep.setdefault("exports",{})[style]=path.relative_to(folder).as_posix()
        save(folder,data)
        return "已导出 "+str(path)
    else:
        raise ValueError("未知操作")
    if cmd in ("approve","paint","photo"):
        ep.get("exports",{}).pop(style,None)
    elif cmd not in ("checked","voice"):
        ep.pop("exports",None)
    save(folder,data)
    return "已保存"



def run(folder,req):
    try:
        msg=execute(folder,req)
        JOB.update(message=msg,error=False)
    except Exception as err:
        with (ROOT/"studio.log").open("a",encoding="utf8") as out:
            traceback.print_exc(file=out)
        JOB.update(message=str(err) or type(err).__name__,error=True)
    finally:
        try:
            inference.close()
        finally:
            JOB["busy"]=False
            LOCK.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,obj,code=200):
        raw=json.dumps(obj,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(raw)

    def sendfile(self,path):
        size=path.stat().st_size
        start,end=0,size-1
        span=re.fullmatch(r"bytes=(\d+)-(\d*)",self.headers.get("Range",""))
        if span:
            start=int(span[1])
            end=min(int(span[2] or end),end)
            if start>end: return self.send_error(416)
        self.send_response(206 if span else 200)
        if span:self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
        self.send_header("Content-Type",mimetypes.guess_type(str(path))[0] or "application/octet-stream")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.send_header("Accept-Ranges","bytes")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(end-start+1))
        self.end_headers()
        with path.open("rb") as stream:
            stream.seek(start)
            while start<=end:
                block=stream.read(min(end-start+1,256*1024))
                if not block: break
                self.wfile.write(block)
                start+=len(block)

    def do_GET(self):
        if self.headers.get("Host")!=HOST: return self.send_error(403)
        u=urlsplit(self.path)
        try:
            if u.path=="/": return self.sendfile(HERE/"index.html")
            if u.path=="/job": return self.reply(JOB.copy())
            if u.path=="/loras":
                from lora import available
                return self.reply(available(parse_qs(u.query)["style"][0]))
            if u.path=="/list":
                projects=[]
                for file in sorted(ROOT.glob("*/project.json"),key=lambda p:p.stat().st_mtime,reverse=True):
                    data=load(file.parent)
                    projects.append({"id":file.parent.name,"title":data["title"]})
                return self.reply({"projects":projects,"model":inference.MODEL})
            if u.path.startswith("/file/"):
                _,_,pid,name=u.path.split("/",3)
                path=safe_file(project(pid),unquote(name))
                if path.suffix.lower() not in (".png",".jpg",".jpeg",".webp",".wav",".mp4",".txt",".json"):
                    return self.send_error(403)
                return self.sendfile(path)
            if u.path=="/project":
                folder=project(parse_qs(u.query)["id"][0])
                data=load(folder)
                data["issues"]=check_continuity(data)
                return self.reply(data)
            self.send_error(404)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            return
        except Exception as err:
            self.reply({"error":str(err)},400)

    def do_POST(self):
        if self.headers.get("Host")!=HOST or self.headers.get("Origin")!="http://"+HOST or self.path!="/command":
            return self.send_error(403)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=48*1024*1024: raise ValueError("请求文件过大或为空")
            req=json.loads(self.rfile.read(size))
            if req["cmd"]=="stop":
                CANCEL.set()
                return self.reply({"message":"将在本镜或本段结束后暂停"})
            if req["cmd"]=="open":
                folder=project(req["id"])
                if not (folder/"project.json").is_file(): raise ValueError("未找到项目")
                os.startfile(folder)
                return self.reply({"id":folder.name})
            if not LOCK.acquire(False): return self.reply({"error":"已有任务在执行，请稍后再试"},409)
            try:
                if req["cmd"]=="new":
                    folder=create(req["title"],req["filename"],req["text"],req["count"])
                    req["cmd"]="plan"
                else:
                    folder=project(req["id"])
                CANCEL.clear()
                JOB.update(busy=True,message="正在处理…",error=False,project=folder.name)
                threading.Thread(target=run,args=(folder,req),daemon=False).start()
            except Exception:
                JOB["busy"]=False
                LOCK.release()
                raise
            self.reply({"id":folder.name})
        except Exception as err:
            self.reply({"error":str(err)},400)


if __name__=="__main__":
    ROOT.mkdir(exist_ok=True,parents=True)
    with ThreadingHTTPServer(("127.0.0.1",7867),Handler) as server:
        print("墨影流光 · 连载工作台   http://"+HOST+"/",flush=True)
        if "--open" in sys.argv:webbrowser.open("http://"+HOST+"/")
        server.serve_forever()
