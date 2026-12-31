"""Differential test and weighted guard census. No edits to engine sources."""
import argparse
import re
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ENGINE = ROOT / 'pkg/engine/js'
BENCH = ROOT / 'bench/js'


def build(binary):
    # Same scope as bench/js/count.py, but never modify a tracked source.
    body = (ENGINE / 'interpreter.blood').read_text()
    body = body[body.index('priv fn unwind_frames'):body.index('\n}', body.index('priv fn dispatch('))+2]
    body = body.replace('unwind_frames(mut rt:', 'opt_count_frames(mut t: OptTrace, mut rt:')
    body = body.replace('dispatch(mut rt:', 'opt_count_body(mut t: OptTrace, mut rt:')
    body = body.replace('try dispatch(mut rt,', 'try opt_count_body(mut t, mut rt,')
    assert body.count('let ins = rt.code[pc]') == 1
    body = body.replace('let ins = rt.code[pc]', """if !t.sample { opt_probe(mut t,rt,frame,pc) }
        else if t.starts < 16 && frame.func == t.plan.func && pc == t.plan.blocks[0].pc {
            rt.frames[fi].pc = pc
            let r = opt_run(mut rt,t.plan,mut t.osr_feedback,true)?
            t.starts += 1
            t.checked += r.checks
            fi = rt.frames.len()-1
            frame = rt.frames[fi]
            base = frame.base
            pc = frame.pc
        }
        let ins = rt.code[pc]""")
    census = ENGINE / 'opt_trace_gen.blood'
    project = ROOT / 'pkg/opt_test_gen'
    driver = project / 'main.blood'
    if census.exists() or project.exists():
        raise FileExistsError('remove stale opt_*_gen.blood files before building')
    project.mkdir()
    manifest = project / 'package.blood'
    try:
        manifest.write_text('Package { name: "optbench", entry: "optbench.main", caps: [.Fs, .Stdio, .Env], deps: [Dep { name: "engine" }] }\n')
        census.write_text((HERE / 'census.blood.in').read_text() + '\n' + body + '\n')
        driver.write_text((HERE / 'driver.blood.in').read_text())
        subprocess.run(['blood','build','optbench.main','-o',binary], cwd=ROOT, check=True)
    finally:
        census.unlink(missing_ok=True)
        driver.unlink(missing_ok=True)
        manifest.unlink(missing_ok=True)
        project.rmdir()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--binary',type=Path,default=ROOT / 'out/opt-test')
    parser.add_argument('--no-build', action='store_true')
    args = parser.parse_args()
    args.binary.parent.mkdir(parents=True,exist_ok=True)
    if not args.no_build:
        build(args.binary)
    source = (BENCH / 'tiergap/kernels.js').read_text()
    failures = []
    print('kernel result turns baseline before after slow OSR/checks 3x(checks/generic/inlined/resume)')
    with tempfile.TemporaryDirectory() as tmp:
        for name in re.findall(r'^F\.(\w+) = ',source,re.M):
            if name.startswith('react_'):
                continue
            prefix = ''
            if name in ('richards','deltablue'):
                prefix = 'function BenchmarkSuite(){} function Benchmark(){} function alert(msg){throw Error(msg)}\n'
                prefix += (BENCH / 'fixtures' / (name+'.js')).read_text() + '\n'
            path = Path(tmp) / (name+'.js')
            path.write_text(prefix + "(()=>{\n"+source+"\nreturn F."+name+"();})()")
            out = subprocess.run([args.binary,path],text=True,capture_output=True,timeout=150)
            if out.returncode or 'invalid-' in out.stdout:
                failures.append(name)
                print(name,'FAIL',out.returncode,out.stderr[:500],out.stdout,flush=True)
                continue
            result, turns, *values = out.stdout.split()
            ratios = [f'{int(s)/int(turns):.2f}' if int(turns) else '-' for s in values[:4]]
            print(name,result,turns,*ratios,*values[4:],flush=True)
    if failures:
        raise SystemExit('Failed: '+', '.join(failures))


if __name__ == '__main__':
    main()
