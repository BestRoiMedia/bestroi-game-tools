from pathlib import Path
import tempfile,unittest,xml.etree.ElementTree as E
import svg_import as S
class SVGImportTests(unittest.TestCase):
 def svg(self,body):return E.fromstring('<svg xmlns="http://www.w3.org/2000/svg" xmlns:i="http://ns.adobe.com/AdobeIllustrator/10.0/" viewBox="0 0 10 10">'+body+'</svg>')
 def test_private_original_cannot_override_visible_edit(self):
  r,d=S.normalize(self.svg('<switch><foreignObject><i:aipgfRef/></foreignObject><g><path id="corrected-hand" d="M1 2L3 4"/></g></switch><i:aipgf>OLD PRIVATE DRAWING</i:aipgf>'));self.assertEqual([e.get('id') for e in r.iter() if S.local(e)=='path'],['corrected-hand']);self.assertFalse(any(S.private(e) for e in r.iter()));self.assertTrue(d['visible_geometry_preserved'])
 def test_opacity_masks_styles_and_transforms_preserved(self):
  r=self.svg('<defs><style>.ink{fill:#123456}</style><mask id="mask"><rect fill="white" width="10" height="10"/></mask></defs><g mask="url(#mask)" transform="translate(2 3)"><path class="ink" d="M0 0L2 2"/></g>');out,d=S.normalize(r);self.assertEqual(S.visible_sha(r),S.visible_sha(out));self.assertEqual(d['removed'],{})
 def test_unknown_html_foreign_object_refuses(self):
  with self.assertRaisesRegex(ValueError,'foreignObject'):S.normalize(self.svg('<foreignObject><g/></foreignObject>'))
 def test_ambiguous_fallback_refuses(self):
  with self.assertRaisesRegex(ValueError,'Ambiguous'):S.normalize(self.svg('<switch><g/><g/></switch>'))
 def test_original_kept_and_output_hash_bound(self):
  with tempfile.TemporaryDirectory() as t:
   src=Path(t)/'source.svg';out=Path(t)/'native.svg';raw=E.tostring(self.svg('<path d="M1 2L3 4"/>'));src.write_bytes(raw);d=S.prepare(src,out);self.assertEqual(src.read_bytes(),raw);self.assertEqual(d['output_sha256'],S.hashlib.sha256(out.read_bytes()).hexdigest())
 def test_never_overwrites_original_or_existing_copy(self):
  with tempfile.TemporaryDirectory() as t:
   src=Path(t)/'source.svg';src.write_bytes(E.tostring(self.svg('<path/>')))
   with self.assertRaises(ValueError):S.prepare(src,src)
   out=Path(t)/'native.svg';S.prepare(src,out)
   with self.assertRaises(ValueError):S.prepare(src,out)
if __name__=='__main__':unittest.main(verbosity=2)
