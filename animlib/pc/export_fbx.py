"""Export every AnimSequence in this project to an animation-only FBX. Read-only for the
project's assets. Output: <OUT>/fbx/<path under /Game>.fbx and <OUT>/index/<tag>.jsonl."""
import unreal, json, os, time, traceback
OUT = os.environ.get('ANIMLIB_OUT', os.environ.get('PC_ANIM_LIB', '.'))
TAG = os.environ.get('ANIMLIB_TAG', 'vault')
L = unreal.AnimationLibrary

def main():
    os.makedirs(os.path.join(OUT, 'index'), exist_ok=True)
    index_path = os.path.join(OUT, 'index', TAG + '.jsonl'); current_path = os.path.join(OUT, 'index', TAG + '.current.txt')
    status_path = os.path.join(OUT, 'index', TAG + '.status.json')
    done = set()
    if os.path.exists(index_path):
        for line in open(index_path):
            try: done.add(json.loads(line)['asset'])
            except Exception: pass
    if os.path.exists(current_path):
        stuck = open(current_path).read().strip()
        if stuck and stuck not in done:
            open(index_path, 'a').write(json.dumps({'asset': stuck, 'status': 'hung'}) + '\n'); done.add(stuck)
        os.remove(current_path)
    reg = unreal.AssetRegistryHelpers.get_asset_registry(); reg.search_all_assets(True)
    flt = unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath('/Script/Engine', 'AnimSequence')], package_paths=['/Game'], recursive_paths=True)
    assets = sorted(str(a.package_name) for a in reg.get_assets(flt))
    status = {'tag': TAG, 'total': len(assets), 'done': 0, 'exported': 0, 'failed': 0, 'started': time.time()}
    index = open(index_path, 'a')
    options = unreal.FbxExportOption()
    for name, value in (('export_preview_mesh', False), ('ascii', False), ('level_of_detail', False), ('collision', False)):
        options.set_editor_property(name, value)
    for n, path in enumerate(assets):
        status['done'] = n + 1
        if path in done: continue
        rel = path[len('/Game/'):]
        destination = os.path.join(OUT, 'fbx', *rel.split('/')) + '.fbx'
        rec = {'asset': path, 'file': 'fbx/' + rel + '.fbx', 'pack': rel.split('/')[0], 'name': rel.split('/')[-1]}
        open(current_path, 'w').write(path)
        try:
            anim = unreal.load_asset(path)
            sk = anim.get_skeleton()
            rec.update(seconds=round(anim.get_play_length(), 4), frames=L.get_num_frames(anim), skeleton=sk.get_name() if sk else '',
                       additive='NONE' not in str(anim.get_editor_property('additive_anim_type')).upper(),
                       root_motion=bool(anim.get_editor_property('enable_root_motion')),
                       humanoid=bool(L.does_bone_name_exist(anim, 'pelvis') and L.does_bone_name_exist(anim, 'thigh_l') and L.does_bone_name_exist(anim, 'hand_l')))
            if os.path.exists(destination):
                rec['status'] = 'exported'
            else:
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                task = unreal.AssetExportTask()
                for name, value in (('object', anim), ('filename', destination), ('automated', True), ('prompt', False), ('replace_identical', True), ('options', options)):
                    task.set_editor_property(name, value)
                ok = unreal.Exporter.run_asset_export_task(task)
                rec['status'] = 'exported' if ok and os.path.exists(destination) else 'failed'
            if rec['status'] == 'exported': rec['bytes'] = os.path.getsize(destination); status['exported'] += 1
            else: status['failed'] += 1
        except Exception:
            rec['status'] = 'failed'; rec['error'] = traceback.format_exc()[-300:]; status['failed'] += 1
        index.write(json.dumps(rec) + '\n'); index.flush()
        if n % 25 == 0:
            status['elapsed'] = time.time() - status['started']; open(status_path, 'w').write(json.dumps(status))
        if n % 300 == 299: unreal.SystemLibrary.collect_garbage()
    if os.path.exists(current_path): os.remove(current_path)
    status['elapsed'] = time.time() - status['started']; status['finished'] = True
    open(status_path, 'w').write(json.dumps(status))
try:
    main()
except Exception:
    open(os.path.join(OUT, 'index', TAG + '.error.txt'), 'w').write(traceback.format_exc())
