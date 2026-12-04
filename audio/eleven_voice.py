#!/usr/bin/env python3
"""Resumable ElevenLabs stock-voice line production; no automatic retries or secret logging."""
import argparse,fcntl,hashlib,json,subprocess,sys,urllib.request,urllib.error
from pathlib import Path
from eleven_music import load_key,stamp,append,write_json,qa_file
from eleven_sfx import validate_audio

def generate(plan_path,key_file,ids=None):
 plan=json.loads(plan_path.read_text());root=plan_path.parent
 ledger_root=(root/plan.get('ledger_root','.')).resolve()
 ledger_root.mkdir(parents=True,exist_ok=True)
 selected=set(ids or [])
 if selected-set(line['id'] for line in plan['lines']):raise SystemExit('Unknown voice line ID')
 with (ledger_root/'calls.lock').open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise SystemExit('Voice generation already running; no request sent')
  ledger=ledger_root/'calls.jsonl';records=[json.loads(x) for x in ledger.read_text().splitlines()] if ledger.exists() else []
  attempts=sum(r['status']=='started' for r in records)
  for line in plan['lines']:
   name=line['id']
   if selected and name not in selected:continue
   if not name.replace('_','').isalnum():raise SystemExit('Unsafe line ID')
   dest=root/'originals'/(name+'.mp3')
   if dest.exists():validate_audio(dest);print(name+': existing original, no request',flush=True);continue
   if any(r.get('id')==name for r in records) or dest.with_suffix('.partial').exists():raise SystemExit(name+': prior attempt requires reconciliation; no request sent')
   if attempts>=plan['max_attempts']:raise SystemExit('Voice attempt cap reached')
   key=load_key(key_file)
   payload={'text':line.get('spoken_text',line['text']),'model_id':plan['model_id'],'voice_settings':line.get('voice_settings',plan.get('voice_settings',{'stability':0.4,'similarity_boost':0.8,'style':0.55,'use_speaker_boost':True,'speed':0.97}))}
   record={'utc':stamp(),'id':name,'status':'started','voice_id':line['voice_id'],'request':payload,'attempt':attempts+1}
   append(ledger,record);records.append(record);attempts+=1
   req=urllib.request.Request('https://api.elevenlabs.io/v1/text-to-speech/'+line['voice_id']+'?output_format='+plan['output_format'],data=json.dumps(payload).encode(),headers={'xi-api-key':key,'Content-Type':'application/json','Accept':'audio/mpeg'},method='POST')
   try:
    with urllib.request.urlopen(req,timeout=180) as response:
     data=response.read();safe={k:response.headers.get(k) for k in ('request-id','character-cost','history-item-id')}
    dest.parent.mkdir(parents=True,exist_ok=True);part=dest.with_suffix('.partial');part.write_bytes(data);validate_audio(part);part.replace(dest)
    result={'utc':stamp(),'id':name,'status':'success','bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'response':safe}
    append(ledger,result);write_json(root/(name+'.provenance.json'),{'provider':'ElevenLabs','source':'premade licensed voice; no clone','generation':record,'result':result});print(name+': generated '+str(len(data))+' bytes',flush=True)
   except urllib.error.HTTPError as e:
    append(ledger,{'utc':stamp(),'id':name,'status':'http_error','http_status':e.code});raise SystemExit(name+': HTTP '+str(e.code)+'; stopped without retry')
   except Exception as e:
    append(ledger,{'utc':stamp(),'id':name,'status':'error','error_type':type(e).__name__,'billing':'unknown'});raise SystemExit(name+': generation failed; no retry, billing unknown')

def prepare(plan_path,runtime):
 plan=json.loads(plan_path.read_text());runtime.mkdir(parents=True,exist_ok=True);reports={}
 for line in plan['lines']:
  src=plan_path.parent/'originals'/(line['id']+'.mp3');out=runtime/(line.get('runtime_id',line['id'])+'.mp3');validate_audio(src)
  subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-i',str(src),'-af','loudnorm=I=-16:TP=-2:LRA=9,aresample=44100','-ac','1','-codec:a','libmp3lame','-b:a','128k','-map_metadata','-1',str(out)],check=True)
  report=qa_file(out)
  if report['clipping_samples'] or report['duration_s']<0.2:raise SystemExit('Runtime voice validation failed')
  reports[line['id']]={'source_sha256':hashlib.sha256(src.read_bytes()).hexdigest(),'runtime_sha256':hashlib.sha256(out.read_bytes()).hexdigest(),'qa':report}
 write_json(plan_path.parent/'qa.json',{'result':'TECHNICAL_PASS','count':len(reports),'subjective_listening':'PENDING','lines':reports});print('Prepared '+str(len(reports))+' voice lines; no clipping')

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['generate','prepare']);p.add_argument('plan',type=Path);p.add_argument('--key-file',type=Path);p.add_argument('--runtime',type=Path);p.add_argument('--ids',nargs='*');a=p.parse_args()
 if a.command=='generate':generate(a.plan,a.key_file,a.ids)
 else:prepare(a.plan,a.runtime)
