import os
import json
import glob
import time
import shutil
import zipfile
import subprocess
from pathlib import Path

STAGE = os.environ.get("BENCH_STAGE", "quick")
REPO = "https://github.com/amareshhebbar/anacodic-agentic-cookbook.git"
BRANCH = "amaresh/hard-questions-round1"
ROUND1 = "bm25,bge_small,qwen3_06b"

WORK = Path("/kaggle/working")
ROOT = WORK / "anacodic-agentic-cookbook"
EXP = ROOT / "02-experiments" / "amaresh-embedder-benchmark-v2"
RES = EXP / "results" / "kaggle"
MODE = "quick" if STAGE == "quick" else "full"


def sh(cmd, check=True):
    print("$", cmd, flush=True)
    rc = subprocess.run(cmd, shell=True).returncode
    if check and rc:
        raise SystemExit(f"failed ({rc}): {cmd}")
    return rc


def load_secrets():
    try:
        from kaggle_secrets import UserSecretsClient
    except ImportError:
        return
    client = UserSecretsClient()
    for name in ("HF_TOKEN",):
        try:
            os.environ[name] = client.get_secret(name)
        except Exception:
            pass


def resume():
    for prev in sorted(glob.glob("/kaggle/input/*/anacodic-agentic-cookbook/02-experiments/amaresh-embedder-benchmark-v2")):
        prev = Path(prev)
        marker = prev / "results" / "kaggle" / ".mode"
        if not marker.exists() or marker.read_text().strip() != MODE:
            print("skip earlier output from another mode:", prev)
            continue
        for sub in ("results/kaggle", "cache", "hard"):
            src = prev / sub
            if src.exists():
                shutil.copytree(src, EXP / sub, dirs_exist_ok=True)
                print("resumed", sub, "from", src)


def run_nb(name):
    t0 = time.time()
    rc = sh(f"papermill {EXP / name} {EXP / name} --cwd {EXP} -k python3 --log-output --request-save-on-cell-execute", check=False)
    print(f"{name}: exit {rc}, {(time.time() - t0) / 60:.0f} min", flush=True)
    return rc


def pack():
    out = WORK / f"pr17_results_{MODE}.zip"
    skip = ("/runs/", "/work/", "/improve/")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("01-build-hard-questions.ipynb", "02-embedder-benchmark.ipynb"):
            z.write(EXP / name, name)
        for base in (RES, EXP / "hard"):
            for p in base.rglob("*"):
                rel = "/" + p.relative_to(EXP).as_posix()
                if p.is_file() and not any(s in rel for s in skip):
                    z.write(p, rel.lstrip("/"))
        for p in list((RES / "work").glob("*.csv")) + list((RES / "work").glob("errors.jsonl")):
            z.write(p, p.relative_to(EXP).as_posix())
    print("download this file from the Output tab:", out, f"{out.stat().st_size / 2**20:.1f} MB")


if ROOT.exists():
    sh(f"git -C {ROOT} pull --ff-only", check=False)
else:
    sh(f"git clone --depth 1 -b {BRANCH} {REPO} {ROOT}")
sh(f"git -C {ROOT} log --oneline -3")
sh("nvidia-smi --query-gpu=name,memory.total --format=csv")
load_secrets()
RES.mkdir(parents=True, exist_ok=True)
resume()
(RES / ".mode").write_text(MODE)
os.environ.update({"BENCH_PROFILE": "kaggle", "BENCH_MODE": MODE, "BENCH_EMBEDDERS": ROUND1,
                   "PROMOTE_HARD": "1", "OPEN_PR": "0", "PYTHONUNBUFFERED": "1",
                   "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"})
sh(f"pip install -q papermill -r {EXP}/requirements.txt")
sh("python -c \"import kaleido; kaleido.get_chrome_sync()\"", check=False)

if STAGE == "round1":
    rc1 = 0 if (EXP / "hard" / "hard_questions.jsonl").exists() and (RES / "hard_questions.jsonl").exists() else 1
    print("round1: reusing hard questions from the attached output" if rc1 == 0 else "round1: no hard questions found, attach last night's output first", flush=True)
else:
    rc1 = run_nb("01-build-hard-questions.ipynb")
def free_gpu():
    sh("pkill -9 -f '[o]llama'", check=False)
    for _ in range(30):
        out = subprocess.run("nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits", shell=True, capture_output=True, text=True).stdout
        used = [int(x) for x in out.split() if x.strip().isdigit()]
        print("gpu memory used (MiB):", used, flush=True)
        if used and min(used) < 1500:
            return True
        sh("pkill -9 -f '[o]llama'", check=False)
        time.sleep(5)
    return False


def pick_gpu():
    sh("nvidia-smi", check=False)
    out = subprocess.run("nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits", shell=True, capture_output=True, text=True).stdout
    rows = [[int(x) for x in line.split(",")] for line in out.strip().splitlines() if line.strip()]
    if not rows:
        return
    idx, used = min(rows, key=lambda r: r[1])
    os.environ["CUDA_VISIBLE_DEVICES"] = str(idx)
    print(f"notebook 02 uses GPU {idx} ({used} MiB in use)", flush=True)


if rc1 == 0 and not free_gpu():
    print("GPU still busy after stopping Ollama", flush=True)
if rc1 == 0:
    pick_gpu()
rc2 = run_nb("02-embedder-benchmark.ipynb") if rc1 == 0 else -1
FAIL = RES / "failures.json"
if rc2 == 0 and FAIL.exists() and json.loads(FAIL.read_text() or "{}"):
    print("retrievers failed:", FAIL.read_text(), flush=True)
    rc2 = 3
pack()
for f in ("findings.txt", "hard_questions_meta.json"):
    p = RES / f
    if p.exists():
        print(f"\n===== {f}\n" + p.read_text()[:4000])
print(f"\nstage {STAGE}: notebook 01 exit {rc1}, notebook 02 exit {rc2}")
