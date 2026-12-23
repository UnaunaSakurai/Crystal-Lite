"""Fixed cell FIRE. The initial configuration is step zero."""
import math
import time


def validate(settings, ids):
    if settings.get("optimizer") != "FIRE":
        raise ValueError("ASE FIRE のみ使用できます")
    steps = settings["steps"]
    if type(steps) is not int or not 1 <= steps <= 100000:
        raise ValueError("ステップ上限は 1～100000 の整数です")
    for key in ("threshold", "maxstep"):
        value = settings[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError("収束条件と最大変位は正の有限値が必要です")
    fixed = settings["fixed"]
    if (not isinstance(fixed, list) or len(set(fixed)) != len(fixed)
            or not set(fixed) < set(ids)):
        raise ValueError("固定 ID の重複・不一致または全原子固定です")


def optimize(atoms, calc, data, settings, send, check):
    import numpy as np
    from ase.constraints import FixAtoms
    from ase.optimize import FIRE

    ids = data["ids"]
    validate(settings, ids)
    fixed = set(settings["fixed"])
    mobile = np.array([key not in fixed for key in ids])
    start = atoms.positions.copy()
    atoms.set_constraint(FixAtoms(mask=~mobile))
    atoms.calc = calc
    fire = FIRE(atoms, maxstep=settings["maxstep"], logfile=None)
    begin = time.monotonic()
    rows = []

    def measure():
        if not np.isfinite(atoms.positions).all() or not np.array_equal(atoms.positions[~mobile], start[~mobile]):
            raise ValueError("座標異常または固定原子の移動")
        energy = float(atoms.get_potential_energy())
        forces = atoms.get_forces(apply_constraint=False).astype(float)
        if forces.shape != (len(ids), 3) or not np.isfinite(forces).all() or not math.isfinite(energy):
            raise ValueError("エネルギーまたは力が非有限です")
        peak = float(np.linalg.norm(forces[mobile], axis=1).max())
        if not math.isfinite(peak):
            raise ValueError("力ノルム異常")
        return energy, forces, peak

    limit = settings["steps"]
    for step in range(limit + 1):
        check()
        energy, forces, peak = measure()
        if peak <= settings["threshold"] or step == limit:
            # Re-evaluate the final geometry without the ASE result cache.
            calc.reset()
            energy, forces, peak = measure()
        elapsed = time.monotonic() - begin
        rows.append([step, energy, peak, elapsed])
        send("running", 55 + 39 * step // limit,
             f"{step}/{limit}　E {energy:.9g} eV　最大力 {peak:.6g} eV/Å　{elapsed:.1f} 秒",
             iteration=rows[-1])
        check()
        if peak <= settings["threshold"] or step == limit:
            break
        before = atoms.positions.copy()
        fire.step()
        if np.linalg.norm(atoms.positions - before, axis=1).max() > settings["maxstep"] + 1e-10:
            raise ValueError("変位上限超過")
    frac = (atoms.positions - data["origin"]) @ np.linalg.inv(atoms.cell.array)
    frac[~mobile] = np.asarray(data["frac"])[~mobile]
    if not np.isfinite(frac).all():
        raise ValueError("最終座標異常")
    return energy, forces, peak, frac, rows
