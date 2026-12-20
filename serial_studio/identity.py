"""本地抽帧复核。人脸特征只在独立 CPU 进程的内存中使用。"""
import json
import secrets
import subprocess
import sys
from pathlib import Path

MODELS = Path("D:/ai-tools/SerialFace")
LIMIT = 0.363  # OpenCV Zoo SFace 示例的余弦阈值，未经本剧标定。


def verdict(style, scores):
    if not scores or None in scores:
        return "需人工复核"
    if style == "动漫":
        return "动漫需目检"
    return "疑似偏移" if min(scores) < LIMIT else "未见明显偏差"


def inspect_take(folder, reference, movie, style, offset, seconds):
    from local_llm import COMFY, environment
    sheet = folder / ("身份对照_" + secrets.token_hex(6) + ".jpg")
    if reference.suffix.lower() not in (".jpg", ".jpeg", ".webp", ".png") or movie.suffix.lower() != ".mp4":
        raise ValueError("请使用定妆图和 MP4 镜头")
    if not reference.is_file() or not movie.is_file():
        raise ValueError("定妆图或视频文件缺失")
    job = subprocess.run([COMFY/"python/python.exe", "-s", "-B", __file__, reference, movie,
                          style, str(offset), str(seconds), sheet], env=environment(),
                         capture_output=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    if job.returncode:
        raise RuntimeError(job.stderr.decode("utf8", "replace").strip().split("\n")[-1][:150])
    return json.loads(job.stdout)


def analyze(reference, movie, style, offset, seconds, sheet):
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(2)
    detector = cv.FaceDetectorYN.create(str(MODELS/"face_detection_yunet_2023mar.onnx"), "", (320,320), 0.85)
    encoder = cv.FaceRecognizerSF.create(str(MODELS/"face_recognition_sface_2021dec.onnx"), "")

    def face(image):
        h,w = image.shape[:2]
        if max(h,w) > 1024:
            k = 1024 / max(w,h)
            image = cv.resize(image, (round(w*k),round(h*k)))
        detector.setInputSize((image.shape[1],image.shape[0]))
        _, boxes = detector.detect(image)
        if boxes is None or len(boxes) != 1:
            return None
        return encoder.feature(encoder.alignCrop(image, boxes[0])).copy()

    def tile(image):
        h,w = image.shape[:2]
        k = min(192/w, 342/h)
        view = cv.resize(image,(max(1,round(w*k)),max(1,round(h*k))),interpolation=cv.INTER_AREA)
        canvas = np.full((342,192,3),24,np.uint8)
        y,x = (342-view.shape[0])//2,(192-view.shape[1])//2
        canvas[y:y+view.shape[0],x:x+view.shape[1]] = view
        return canvas

    ref = cv.imdecode(np.fromfile(reference,dtype=np.uint8),cv.IMREAD_COLOR)
    if ref is None:
        raise ValueError("无法读取定妆图")
    anchor = face(ref)
    tiles = [tile(ref)]
    scores = []
    start, length = round(offset*24), round(seconds*24)
    points = [start + round(i*(length-1)/4) for i in range(5)]
    video = cv.VideoCapture(movie, cv.CAP_FFMPEG)
    try:
        for index in range(points[-1]+1):
            if not video.grab():
                raise ValueError("取用区间超出片长或无法解码")
            if index not in points:
                continue
            ok, img = video.retrieve()
            if not ok:
                raise ValueError("无法读取镜头帧")
            tiles.append(tile(img))
            feat = face(img) if anchor is not None else None
            value = None if feat is None else encoder.match(anchor,feat,cv.FaceRecognizerSF_FR_COSINE)
            scores.append(round(value,4) if value is not None and np.isfinite(value) else None)
    finally:
        video.release()
    cv.imencode(".jpg",np.hstack(tiles),[cv.IMWRITE_JPEG_QUALITY,92])[1].tofile(sheet)
    result = verdict(style,scores) if anchor is not None else "母版未检出唯一人脸"
    return dict(verdict=result,scores=scores,frames=points,sheet=Path(sheet).name,
                threshold=LIMIT if style=="真人" else None)


if __name__ == "__main__":
    ref, clip, style, start, duration, output = sys.argv[1:]
    print(json.dumps(analyze(ref,clip,style,float(start),float(duration),output),allow_nan=False))
