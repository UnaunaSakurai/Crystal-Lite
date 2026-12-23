"""One isolated, offline MACE trial. stdout is reserved for protocol frames."""
import gc
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(sys.prefix)
sys.path.insert(0, str(ROOT / "mace-libs"))
NAME = "2023-12-03-mace-128-L1_epoch-199.model"
SOURCE = "https://github.com/ACEsuit/mace-mp/releases/download/mace_mp_0/" + NAME
SHA = "01bfe22100139f424713cf921144e5509cbe353d67aa9fa1be9c6e1e0ed35845"
ELEMENTS = list(range(1, 84)) + list(range(89, 95))
MODEL = "MACE-MP-0a medium"


def verify(path):
    if not path.is_file():
        raise ValueError(f"{SOURCE} を取得し {path} に保存してください。")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
            raise ValueError(f"重みの SHA-256 不一致。{path} を {SOURCE} から再取得してください。")
    if sys.version_info[:2] != (3, 12):
        raise ValueError("Python 3.12 が必要です")
    pins = Path(__file__).with_name("requirements.txt").read_text().splitlines()
    versions = {}
    for line in pins:
        package, expected = line.split("==")
        actual = version(package)
        if (actual.split("+")[0] if package == "torch" else actual) != expected:
            raise ValueError(f"{package} {actual} → {expected} が必要です")
        versions[package] = actual
    return dict(model=MODEL, source=SOURCE, sha256=SHA, precision="float32",
                python=sys.version.split()[0], versions=versions, elements=ELEMENTS)


def evaluate(atoms, calc):
    import numpy as np
    atoms.calc = calc
    energy = float(atoms.get_potential_energy())
    forces = atoms.get_forces()
    if not math.isfinite(energy) or forces.shape != (len(atoms), 3) or not np.isfinite(forces).all():
        raise ValueError("エネルギーまたは力が不正です")
    return energy, forces


def trial(device, path):
    import torch
    from ase import Atoms
    from mace.calculators import MACECalculator
    calc = MACECalculator(model_paths=str(path), device=device, default_dtype="float32")
    model = calc.models[0]
    if model.atomic_numbers.tolist() != ELEMENTS or any(
            p.device != torch.device(device) or p.dtype != torch.float32 for p in model.parameters()):
        raise ValueError("モデルの元素・精度・実行先が不一致")
    atoms = Atoms("Si2", positions=[[0]*3, [1.4]*3], cell=[5.43]*3, pbc=True)
    e, f = evaluate(atoms, calc)
    return calc, dict(si2_eV=e, si2_forces=f.tolist())


def devices(torch, notes):
    gpus = {}
    try:
        for i in range(torch.cuda.device_count()):
            try:
                gpus[f"cuda:{i}"] = torch.cuda.mem_get_info(i)[0]
            except Exception as exc:
                notes.append(f"cuda:{i} 空き容量取得失敗 {exc}")
    except Exception as exc:
        notes.append(str(exc))
    return gpus


def choose(requested, gpus, load, check, notes):
    order = sorted(gpus, key=gpus.get, reverse=True) + ["cpu"]
    if requested != "auto":
        if requested not in order:
            raise ValueError("指定 GPU を利用できません")
        order = [requested]
        notes.append("手動指定")
    else:
        notes.append("GPU 空き容量順 (bytes) " + str(gpus) if gpus else "利用可能な GPU なし")
    for device in order:
        check()
        try:
            calc, sample = load(device)
        except Exception as exc:
            notes.append(f"{device} 診断失敗 {str(exc)[:300]}")
            if device == order[-1]:
                raise
        else:
            notes.append(f"{device} 読込・有限値確認成功")
            return device, calc, sample
        gc.collect()


def check():
    if Path("stop").exists():
        raise InterruptedError("停止しました")


def run(req, send):
    path = ROOT / "weights" / NAME
    send("preparing", 2, "モデルと依存版を照合中")
    if (req["protocol_version"] != 1 or req["kind"] not in ("probe", "single", "relax", "md")
            or Path(req["output"]).resolve() != Path.cwd()
            or req["settings"].get("model") != MODEL or req["settings"].get("precision") != "float32"
            or hashlib.sha256(req["structure_json"].encode()).hexdigest() != req["input_hash"]):
        raise ValueError("要求または入力ハッシュ不一致")
    check()
    info = verify(path)
    import torch
    import h5py
    from ase import Atoms
    import numpy as np
    relaxing = req["kind"] == "relax"
    if req["kind"] != "probe":
        data = json.loads(req["structure_json"])
        ids = data["ids"]
        atoms = Atoms(numbers=data["z"], scaled_positions=data["frac"], masses=data["mass"],
                      cell=data["cell"], pbc=True)
        atoms.translate(data["origin"])
        if (not 0 < len(atoms) <= 100000 or len(atoms) != len(ids) or len(set(ids)) != len(ids)
                or not set(atoms.numbers) <= set(ELEMENTS) or not np.linalg.det(atoms.cell) > 0
                or not np.isfinite(atoms.positions).all() or not np.isfinite(atoms.get_masses()).all()
                or min(atoms.get_masses()) <= 0):
            raise ValueError("原子・格子データ異常")
        extra = 0
        if req["kind"] == "md":
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import dynamics
            extra = dynamics.validate(req["settings"], len(ids))
        if relaxing:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import fire_relax
            fire_relax.validate(req["settings"], ids)
            extra = req["settings"]["steps"] * 256
        if shutil.disk_usage(".").free < 64*1024**2 + len(ids)*256 + extra:
            raise ValueError("一時ディスク容量不足")
    notes = []
    gpus = devices(torch, notes)
    send("preparing", 20, "デバイス試験中", gpus=gpus, environment=info)
    try:
        device, calc, sample = choose(req["device"], gpus, lambda d: trial(d, path), check, notes)
    except Exception as exc:
        if isinstance(exc, InterruptedError):
            raise
        raise RuntimeError(" / ".join(notes) + " " + str(exc)) from exc
    check()
    send("running", 55, " / ".join(notes), device=device, sample=sample)
    if req["kind"] == "md":
        dynamics.simulate(req, data, info, device, atoms, calc, send, check)
        return
    state, reason = "completed", "完了"
    if req["kind"] != "probe":
        # Beyond this boundary no fallback is allowed.
        fields = {}
        if relaxing:
            energy, forces, peak, frac, rows = fire_relax.optimize(
                atoms, calc, data, req["settings"], send, check)
            if peak <= req["settings"]["threshold"]:
                reason = "収束（最大力がしきい値以下）"
            else:
                state, reason = "unconverged", "未収束（ステップ上限到達）"
            # Bounded binary handoff for GUI validation without a Python runtime on reopen.
            raw = np.column_stack((frac, forces)).astype("<f8").tobytes()
            Path("final.bin").write_bytes(raw)
            fields["geometry_sha"] = hashlib.sha256(raw).hexdigest()
        else:
            energy, forces = evaluate(atoms, calc)
            peak = float(np.linalg.norm(forces.astype(float), axis=1).max())
        with h5py.File("result.tmp", "w") as f:
            f.attrs.update(job_id=req["job_id"], input_hash=req["input_hash"],
                           revision_id=req["revision_id"], energy_eV=energy, device=device)
            if relaxing:
                f["cell_A"] = atoms.cell.array
                f["origin_A"] = data["origin"]
                f["fractional"] = frac
                f["atomic_numbers"] = data["z"]
                f["step_energy_eV_fmax_eV_A_seconds"] = rows
                f.attrs.update(settings=json.dumps(req["settings"]), state=state, reason=reason)
            f["atom_id"] = ids
            f["forces_eV_per_A"] = forces.astype(float)
        os.replace("result.tmp", "result.h5")
        digest = hashlib.sha256(Path("result.h5").read_bytes()).hexdigest()
        send("running", 95, "保存済み", sha256=digest, count=len(ids), energy=energy,
             preview=forces[:20].tolist(), fmax=peak, **fields)
    check()
    send(state, 100, reason)


def main():
    wire = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    req = json.loads(sys.stdin.buffer.readline())
    seq = 0

    def send(state, progress, message, **fields):
        nonlocal seq
        seq += 1
        frame = dict(protocol_version=1, job_id=req["job_id"], seq=seq, state=state,
                     progress=progress, message=message, **fields)
        print(json.dumps(frame, allow_nan=False), file=wire, flush=True)
    try:
        run(req, send)
    except InterruptedError as exc:
        send("stopped", 100, str(exc))
    except Exception as exc:
        oom = isinstance(exc, MemoryError) or any(x in str(exc).lower() for x in
              ("out of memory", "allocate memory", "alloc_failed"))
        send("failed", 100, str(exc)[:1500] or type(exc).__name__, oom=oom)


if __name__ == "__main__":
    main()
