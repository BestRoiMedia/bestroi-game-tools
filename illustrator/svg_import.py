"""Make a separate native-import SVG without stale Illustrator private PGF.

Illustrator can reopen embedded AI data instead of visible edited SVG paths.
Keep the original; strip only the private payload and its foreign-object branch.
All visible geometry, styles, masks and references remain hash-bound unchanged.
"""
from pathlib import Path
import argparse,copy,hashlib,json
import xml.etree.ElementTree as ET
SVG='http://www.w3.org/2000/svg'
ET.register_namespace('',SVG)
ET.register_namespace('xlink','http://www.w3.org/1999/xlink')
PRIVATE={'aipgf','aipgfref','pgf','pgfref'}
def local(e):return e.tag.rsplit('}',1)[-1]
def private(e):return local(e).lower() in PRIVATE
def canonical(e):
    if private(e) or local(e)=='metadata':return None
    if local(e)=='foreignObject':
        if not any(private(v) for v in e.iter()):raise ValueError('Unsupported non-PGF foreignObject; cannot guarantee visible artwork')
        return None
    name='g' if local(e)=='switch' else local(e)
    children=[v for child in e if (v:=canonical(child)) is not None]
    if local(e)=='switch' and len(children)!=1:raise ValueError('Ambiguous visible switch branches')
    return [name,sorted(e.attrib.items()),(e.text or '').strip() if name=='style' else '',children]
def visible_sha(root):return hashlib.sha256(json.dumps(canonical(root),sort_keys=True).encode()).hexdigest()
def normalize(root):
    before=visible_sha(root);out=copy.deepcopy(root);removed={};converted=0
    def walk(parent):
        nonlocal converted
        for child in list(parent):
            if private(child) or local(child)=='foreignObject':
                if local(child)=='foreignObject' and not any(private(v) for v in child.iter()):raise ValueError('Unsupported non-PGF foreignObject')
                removed[local(child)]=removed.get(local(child),0)+1;parent.remove(child);continue
            if local(child)=='switch':child.tag='{'+SVG+'}g';converted+=1
            walk(child)
    walk(out)
    if visible_sha(out)!=before:raise ValueError('Visible SVG structure changed during normalization')
    return out,dict(visible_sha256=before,visible_geometry_preserved=True,removed=removed,converted_switches=converted)
def prepare(source,dest):
    source=Path(source).resolve();dest=Path(dest).resolve()
    if source==dest:raise ValueError('Native import must use a separate file; original stays immutable')
    if dest.exists():raise ValueError('Refusing to overwrite an existing import copy')
    original=source.read_bytes();root,receipt=normalize(ET.fromstring(original));dest.parent.mkdir(parents=True,exist_ok=True);ET.ElementTree(root).write(dest,encoding='utf-8',xml_declaration=True)
    if source.read_bytes()!=original:raise ValueError('Original source changed during normalization')
    receipt.update(tool='illustrator-svg-import/1',source=str(source),source_sha256=hashlib.sha256(original).hexdigest(),output=str(dest),output_sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
    return receipt
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('--out',required=True);p.add_argument('--receipt',required=True);a=p.parse_args();result=prepare(a.source,a.out);Path(a.receipt).write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
