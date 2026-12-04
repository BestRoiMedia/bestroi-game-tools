import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import eleven_voice
class Safety(unittest.TestCase):
 def setup_plan(self,p):
  spec={'model_id':'eleven_multilingual_v2','output_format':'mp3_44100_128','max_attempts':1,'lines':[{'id':'line','text':'Hello','voice_id':'stock'}]};s=p/'plan.json';s.write_text(json.dumps(spec));return s
 def test_prior_attempt_never_dispatches(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);s=self.setup_plan(p);(p/'calls.jsonl').write_text(json.dumps({'id':'line','status':'error'})+'\n')
   with patch('eleven_voice.urllib.request.urlopen') as req, self.assertRaises(SystemExit):eleven_voice.generate(s,p/'absent')
   req.assert_not_called()
 def test_exhausted_budget_never_dispatches(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);s=self.setup_plan(p);(p/'calls.jsonl').write_text(json.dumps({'id':'different','status':'started'})+'\n')
   with patch('eleven_voice.urllib.request.urlopen') as req,self.assertRaises(SystemExit):eleven_voice.generate(s,p/'absent')
   req.assert_not_called()
 def test_partial_is_not_regenerated(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);s=self.setup_plan(p);(p/'originals').mkdir();(p/'originals/line.partial').write_bytes(b'partial')
   with patch('eleven_voice.urllib.request.urlopen') as req,self.assertRaises(SystemExit):eleven_voice.generate(s,p/'absent')
   req.assert_not_called()
 def test_versions_share_global_attempt_cap(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);v=p/'versions'/'anime_v2';v.mkdir(parents=True);plan=self.setup_plan(v)
   data=json.loads(plan.read_text());data['ledger_root']='../..';plan.write_text(json.dumps(data))
   (p/'calls.jsonl').write_text(json.dumps({'id':'old_take','status':'started'})+'\n')
   with patch('eleven_voice.urllib.request.urlopen') as req,self.assertRaises(SystemExit):eleven_voice.generate(plan,p/'absent')
   req.assert_not_called()
if __name__=='__main__':unittest.main()
