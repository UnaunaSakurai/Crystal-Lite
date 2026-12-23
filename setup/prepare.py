"""Configure Crystal Lite's optional MACE worker, without installing into user Python."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen

MODEL = "2023-12-03-mace-128-L1_epoch-199.model"
SOURCE = "https://github.com/ACEsuit/mace-mp/releases/download/mace_mp_0/" + MODEL
SHA256 = "01bfe22100139f424713cf921144e5509cbe353d67aa9fa1be9c6e1e0ed35845"
FLAGS = ("-I", "-B", "-u", "-X", "utf8")
VENV_UNAVAILABLE = 12


def find_worker(root):
    for parent in (root / "bin", root):
        worker = parent / "worker"
        if all((worker / name).is_file() for name in
               ("mace_worker.py", "requirements.txt", "windows-cpu.txt")):
            return worker
    raise RuntimeError("Place Setup-CrystalLite.cmd and setup beside bin or inside bin.")


def probe(exe, worker):
    # The same isolated process and JSON protocol as Job::start. A failed frame
    # is an error even when the worker exits with status zero.
    with tempfile.TemporaryDirectory(prefix="crystal-probe-") as tmp:
        request = dict(protocol_version=1, job_id="setup", kind="probe", device="cpu",
                       settings=dict(model="MACE-MP-0a medium", precision="float32"),
                       output=str(Path(tmp).resolve()), structure_json="{}",
                       input_hash=hashlib.sha256(b"{}").hexdigest())
        result = subprocess.run([exe, *FLAGS, worker / "mace_worker.py"], cwd=tmp,
                                input=(json.dumps(request) + "\n").encode(),
                                capture_output=True, timeout=600)
        frames = [json.loads(line) for line in result.stdout.splitlines()]
        if result.returncode or not frames:
            raise RuntimeError(result.stderr.decode("utf-8", "replace")[-1500:]
                               or f"worker exit {result.returncode}")
        if (frames[-1].get("state") != "completed" or
                not any(f.get("device") == "cpu" and "si2_eV" in f.get("sample", {})
                        for f in frames)):
            raise RuntimeError(frames[-1].get("message", "Missing Si2 result"))
        return next(f["sample"]["si2_eV"] for f in frames if "sample" in f)


def valid_model(file):
    try:
        with file.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == SHA256
    except OSError:
        return False


def obtain_model(root, sources):
    destination = root / "weights" / MODEL
    destination.parent.mkdir()
    for source in sources:
        if valid_model(source):
            print("Using verified model:", source)
            shutil.copyfile(source, destination)
            break
    else:
        print("Downloading MACE-MP-0a medium from", SOURCE)
        with urlopen(SOURCE, timeout=120) as response, destination.open("xb") as out:
            shutil.copyfileobj(response, out)
    if not valid_model(destination):
        raise RuntimeError("MACE model SHA-256 mismatch")


def stage_windows_runtime(root, app_bin):
    # torch adds sys.exec_prefix/Library/bin to its DLL search directories.
    # Reuse only the MSVC redistributables staged by CPack, never unrelated Qt,
    # HDF5 or system DLLs. This destination is always a freshly created venv.
    target = root / "Library" / "bin"
    for dll in ("msvcp140", "msvcp140_1", "msvcp140_2", "msvcp140_atomic_wait",
                "msvcp140_codecvt_ids", "vcruntime140", "vcruntime140_1", "concrt140"):
        source = app_bin / (dll + ".dll")
        if source.is_file():
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target / source.name)


def install_packages(python, worker):
    platform = "windows" if os.name == "nt" else "linux"
    manifest = worker / (platform + "-cpu.txt")
    torch, = (line for line in manifest.read_text().splitlines() if line.startswith("torch=="))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    pip = [python, *FLAGS, "-m", "pip", "--isolated", "install",
           "--disable-pip-version-check", "--timeout", "120"]
    # Fetch only torch from the CPU repository. Resolve all dependencies on PyPI.
    subprocess.run([*pip, "--no-deps", "--only-binary=:all:", "--index-url",
                    "https://download.pytorch.org/whl/cpu", torch], env=env, check=True)
    subprocess.run([*pip, "--index-url", "https://pypi.org/simple", "-r", manifest],
                   env=env, check=True)
    subprocess.run([python, *FLAGS, "-m", "pip", "--isolated", "check"], env=env, check=True)


def register(python):
    import winreg
    key = r"Software\CrystalLite\CrystalLite\mace"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as settings:
        winreg.SetValueEx(settings, "python", 0, winreg.REG_SZ, str(python))


def model_path(exe):
    prefix = exe.parent
    if prefix.name.lower() in ("scripts", "bin"):
        prefix = prefix.parent
    return prefix / "weights" / MODEL


def configure(worker, home, candidates, save):
    sources = []
    for exe in dict.fromkeys(candidates):
        model = model_path(exe)
        if not model.is_file():
            continue
        sources.append(model)
        if not exe.is_file():
            continue
        print("Testing existing environment:", exe)
        try:
            energy = probe(exe, worker)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
            print("Cannot reuse:", error)
            continue
        print("Si2 (eV):", energy)
        save(exe)
        print("Reused:", exe)
        return 0

    home.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="env-", dir=home))
    python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    committed = False
    try:
        print("Creating private CPU environment:", root)
        try:
            subprocess.run([sys.executable, *FLAGS, "-m", "venv", root], check=True)
        except subprocess.CalledProcessError:
            return VENV_UNAVAILABLE
        if os.name == "nt":
            stage_windows_runtime(root, worker.parent)
        obtain_model(root, sources)
        install_packages(python, worker)
        print("Testing installed worker ...")
        print("Si2 (eV):", probe(python, worker))
        save(python)
        committed = True
        print("Configured:", python)
        return 0
    finally:
        if not committed:
            shutil.rmtree(root, ignore_errors=True)


def main():
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise RuntimeError("Start Setup-CrystalLite.cmd on Windows x64.")
    worker = find_worker(Path(__file__).resolve().parents[1])
    home = Path(os.environ["LOCALAPPDATA"]) / "CrystalLite" / "MACE"
    candidates = [Path(path) for path in sys.argv[1:] if Path(path).is_absolute()]
    return configure(worker, home, candidates, register)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print("Setup failed:", exc, file=sys.stderr)
        sys.exit(1)
