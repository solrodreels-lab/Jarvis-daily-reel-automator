"""Bridge to the "extras" Python on the PC (torch, Chatterbox, faster-whisper, yt-dlp).

Those packages are big (torch + CUDA), so they live in their own venv, set up once by
tools/setup_extras.sh (default ~/jarvis-extras). The main pipeline stays light and calls
small helper scripts in tools/extras/ through it. If the extras venv is missing (GitHub's
runners, or before setup), every feature that needs it is skipped and the pipeline behaves
exactly as before.
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

PY = Path(os.path.expanduser(os.getenv("EXTRAS_PY", "~/jarvis-extras/bin/python")))
HERE = Path(__file__).resolve().parent / "tools" / "extras"
_have = {}


def available(module=None):
    """True if the extras venv exists (and can import `module`, checked once per run)."""
    if os.getenv("EXTRAS", "1") == "0" or not PY.exists():
        return False
    if not module:
        return True
    if module not in _have:
        r = subprocess.run([str(PY), "-c", f"import {module}"], capture_output=True, text=True)
        _have[module] = r.returncode == 0
        if not _have[module]:
            print(f"  [extras] {module} is not installed in {PY.parent.parent} (run tools/setup_extras.sh)")
    return _have[module]


def run(script, job, timeout=1800):
    """Run tools/extras/<script> with a JSON job; return its last stdout line parsed as JSON, or None."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False)
        path = f.name
    try:
        r = subprocess.run([str(PY), str(HERE / script), path], capture_output=True, text=True, timeout=timeout,
                           env=_env())
        if r.stderr.strip():
            print("  [extras] " + "\n  [extras] ".join(r.stderr.strip().splitlines()[-6:]))
        lines = [ln for ln in r.stdout.strip().splitlines() if ln.startswith("{")]
        return json.loads(lines[-1]) if lines else None
    except Exception as e:  # noqa: BLE001
        print(f"  [extras] {script} failed ({e})")
        return None
    finally:
        os.unlink(path)


def _env():
    """faster-whisper (CTranslate2) finds the CUDA libraries that came with torch's wheels only through LD_LIBRARY_PATH."""
    env = dict(os.environ)
    libs = sorted(str(p) for p in (PY.parent.parent / "lib").glob("python3*/site-packages/nvidia/*/lib"))
    if libs:
        env["LD_LIBRARY_PATH"] = ":".join(libs + [env.get("LD_LIBRARY_PATH", "")]).rstrip(":")
    return env


def bin_path(name):
    """A console tool installed in the extras venv (e.g. yt-dlp), or None."""
    p = PY.parent / name
    return p if p.exists() else None
