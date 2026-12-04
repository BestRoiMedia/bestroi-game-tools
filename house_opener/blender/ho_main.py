"""Blender entry point: blender -b --factory-startup -P ho_main.py -- JOB.json
JOB = {"cmd": "analyze|open|gameready|check|eyes|selftest_build", "result": "/path/result.json", ...}
Writes the result JSON (or {"error": ..., "traceback": ...}) to job["result"]."""
import sys, os, json, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main():
    job = json.load(open(sys.argv[sys.argv.index('--') + 1]))
    res_path = job['result']
    try:
        cmd = job['cmd']
        if cmd == 'analyze':
            import ho_analyze as M
        elif cmd == 'open':
            import ho_open as M
        elif cmd == 'gameready':
            import ho_gameready as M
        elif cmd == 'check':
            import ho_check as M
        elif cmd == 'eyes':
            import ho_eyes as M
        elif cmd == 'stage':
            import ho_stage as M
        elif cmd == 'selftest_build':
            import ho_selftest as M
        else:
            raise ValueError('unknown cmd ' + cmd)
        res = M.run(job)
    except Exception as e:
        res = {'error': '%s: %s' % (type(e).__name__, e), 'traceback': traceback.format_exc()}
    import ho_util as U
    U.save_json(res_path, res)


main()
