"""离线抽帧和工作台状态。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import identity
import studio


class IdentityTest(unittest.TestCase):
    def test_review(self):
        self.assertEqual(identity.verdict("真人", [0.7]*5), "未见明显偏差")
        self.assertEqual(identity.verdict("真人", [0.8]*4 + [0.22]), "疑似偏移")
        self.assertEqual(identity.verdict("真人", [0.8]*4 + [None]), "需人工复核")
        self.assertEqual(identity.verdict("动漫", [0.99]*5), "动漫需目检")
        self.assertEqual(identity.verdict("真人", []), "需人工复核")

    def test_review_only_and_invalidate_trim(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        take = dict(path="shot.mp4", offset=0.25, approved=True)
        s = dict(id="E001-S001", actor="叶", seconds=2, takes={"真人": take}, refs={"真人":"local.png"})
        ep = dict(id="E001", shots=[s], exports={"真人":"deliver.mp4"})
        studio.save(folder, dict(episodes=[ep], refs={"叶":{"真人":"master.png"}}))
        req = dict(cmd="inspect", style="真人", episode="E001", shot=s["id"])
        with patch("identity.inspect_take",return_value={"verdict":"需人工复核"}) as check:
            studio.execute(folder, req)
            check.assert_called_once_with(folder,folder/"master.png",folder/"shot.mp4","真人",0.25,2)
        ep = studio.load(folder)["episodes"][0]
        self.assertEqual(ep["exports"]["真人"],"deliver.mp4")
        s = ep["shots"][0]
        take = s["takes"]["真人"]
        self.assertTrue(take["approved"])
        self.assertIn("inspection",take)
        studio.update_shot(s,{"seconds":2.5})
        self.assertNotIn("inspection",take)

    def test_browser_switch_closes_stream(self):
        handler=studio.Handler.__new__(studio.Handler)
        handler.path="/"
        handler.headers={"Host":studio.HOST}
        with patch.object(handler,"sendfile",side_effect=ConnectionAbortedError()), patch.object(handler,"reply") as reply:
            handler.do_GET()
            reply.assert_not_called()

    def test_batch_survives_missing_ref(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        shots=[dict(id=f"E001-S00{n}",actor=actor,seconds=2,takes={"真人":dict(path="x.mp4")})
               for n,actor in enumerate(["道具","叶"],1)]
        studio.save(folder,dict(episodes=[dict(id="E001",shots=shots)],refs={"叶":{"真人":"face.png"}}))
        with patch("identity.inspect_take",return_value={"verdict":"未见明显偏差"}):
            studio.execute(folder,dict(cmd="inspectall",style="真人",episode="E001",shot=shots[0]["id"]))
        a,b=studio.load(folder)["episodes"][0]["shots"]
        self.assertIn("缺少",a["takes"]["真人"]["inspection"]["verdict"])
        self.assertEqual(b["takes"]["真人"]["inspection"]["verdict"],"未见明显偏差")

    def test_missing_checker_does_not_lose_render(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        s = dict(id="E001-S001",actor="叶",seconds=2,refs={"动漫":"a.png"})
        studio.save(folder, dict(episodes=[dict(id="E001",shots=[s])]))
        with patch("render.render_shot",return_value=dict(path="v.mp4")), patch(
            "identity.inspect_take",side_effect=RuntimeError("缺模型")):
            studio.execute(folder,dict(cmd="render",style="动漫",episode="E001",shot=s["id"]))
        take=studio.load(folder)["episodes"][0]["shots"][0]["takes"]["动漫"]
        self.assertFalse(take["approved"])
        self.assertEqual(take["path"],"v.mp4")
        self.assertIn("缺模型",take["inspection"]["verdict"])
