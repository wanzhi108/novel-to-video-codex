import unittest, tempfile, json, os
from pathlib import Path
from unittest.mock import patch
import local_llm as llm
from studio import check_continuity, update_shot, safe_file, read_source, invalidate, save, load, ROOT

class StudioTest(unittest.TestCase):
    def test_cast_reuse(self):
        import studio
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)
            shots=[dict(id=f'E001-S00{i}',actor=actor,action='推门',prompt='推门') for i,actor in enumerate(['叶','掌柜','叶'],1)]
            save(f,dict(refs={'掌柜':{'动漫':'old.png'}},cast=[],anchor='',episodes=[dict(id='E001',shots=shots)]))
            with patch('local_llm.cast_prompt',return_value='woman') as describe, patch('local_llm.paint',return_value=f/'cast.png') as paint:
                params=dict(cmd='cast',episode='E001',shot='E001-S001',style='动漫')
                studio.execute(f,params)
                studio.execute(f,params)
                self.assertEqual(describe.call_count,1)
                self.assertEqual(paint.call_count,1)
                self.assertEqual(load(f)['refs']['叶']['动漫'],'cast.png')
                self.assertEqual(load(f)['refs']['掌柜']['动漫'],'old.png')
    def test_newlines(self):
        with tempfile.TemporaryDirectory() as d, patch('studio.ROOT',Path(d)):
            import studio
            f=studio.create('标题','原文.txt','章节\r\n正文',2)
            self.assertEqual((f/'source.txt').read_text(encoding='utf8'),'章节\n正文')
    def test_speaker(self):
        s={'action':'抬眼','actor':'掌柜','voice':'x.wav','takes':{'动漫':{'approved':True}}}
        update_shot(s,{'speaker':'客人'})
        self.assertNotIn('voice',s)
        self.assertFalse(s['takes']['动漫']['approved'])
    def test_offline(self):
        env=llm.environment()
        self.assertEqual(env['OLLAMA_NO_CLOUD'],'1')
        self.assertEqual(env['HF_HUB_OFFLINE'],'1')
        self.assertIn('127.0.0.1',env['HTTPS_PROXY'])
        with self.assertRaises(ValueError):
            llm.request('https://example.com/')
    def test_jump(self):
        a=dict(id='E001-S001',prop='来牌',before='掌柜手中',after='柜右')
        b=dict(id='E002-S001',prop='来牌',before='湿袖',after='叶手中')
        data={'episodes':[{'shots':[a]},{'shots':[b]}]}
        self.assertIn('柜右',str(check_continuity(data)))
        b['before']='柜右'
        self.assertEqual(check_continuity(data),[])
    def test_edit(self):
        s={'action':'抬眼','dialogue':'嗯','voice':'v.wav','takes':{'动漫':{'approved':True,'path':'ok.mp4'}}}
        update_shot(s,{'action':'转身'})
        self.assertFalse(s.get('takes'))
        self.assertEqual(s['voice'],'v.wav')
        update_shot(s,{'dialogue':'好'})
        self.assertFalse(s.get('voice'))
        with self.assertRaises(ValueError): update_shot(s,{'seconds':float('nan')})
    def test_source(self):
        with self.assertRaises(ValueError): read_source('a.json','{}')
        data={'schema':'novelforge.handoff/1','chapters':[{'num':1}],'novel_text':'叶取铜牌','characters':[{'name':'叶'}]}
        self.assertEqual(read_source('a.json',json.dumps(data))[0],'叶取铜牌')
    def test_protect(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            with self.assertRaises(ValueError): safe_file(folder,'../a.txt')
            save(folder,{'title':'药铺'})
            self.assertEqual(load(folder)['title'],'药铺')
