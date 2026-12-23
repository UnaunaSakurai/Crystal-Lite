"""Fixed-cell and isotropic MTK ASE dynamics and DATA-02 trajectory writer."""
import json
import math
from pathlib import Path
import shutil
import time


INTEGRATORS = {"NVT": "Langevin", "NPT": "IsotropicMTKNPT", "NVE": "VelocityVerlet"}


def ensembles(cfg):
    # Legacy sequences heated with Langevin and used a single final ensemble.
    if not cfg.get("heat_steps"):
        return (cfg["ensemble"],)
    return (cfg.get("heat_ensemble", "NVT"), cfg.get("equil_ensemble", cfg["ensemble"]),
            cfg["ensemble"])


def validate(cfg, count):
    if count < 2:
        raise ValueError("並進除去後に自由度が残るよう 2 原子以上必要です")
    if cfg["ensemble"] not in ("NVT", "NVE", "NPT"):
        raise ValueError("アンサンブル不正")
    for name in ("steps", "stride", "seed"):
        if type(cfg[name]) is not int:
            raise ValueError("ステップ・保存間隔・乱数種には整数を指定してください")
    if not 1 <= cfg["stride"] <= cfg["steps"] <= 100000000 or not 0 <= cfg["seed"] <= 2147483647:
        raise ValueError("ステップ・保存間隔・乱数種が範囲外です")
    keys = ["dt_fs", "initial_K"]
    heat, equil = cfg.get("heat_steps", 0), cfg.get("equil_steps", 0)
    modes = ensembles(cfg)
    if "heat_steps" in cfg or "equil_steps" in cfg or "heat_ensemble" in cfg or "equil_ensemble" in cfg:
        if (type(heat) is not int or type(equil) is not int or min(heat, equil) < 1
                or heat + equil >= cfg["steps"] or heat % cfg["stride"] or equil % cfg["stride"]
                or any(m not in ("NPT", "NVT") for m in modes)
                or cfg["target_K"] <= cfg["initial_K"]):
            raise ValueError("昇温・事前緩和の温度とステップ数を確認してください")
    if cfg["ensemble"] != "NVE":
        keys.append("target_K")
    if "NVT" in modes:
        keys.append("friction_fs")
    if "NPT" in modes:
        keys += ["tdamp_fs", "pdamp_fs"]
        if not math.isfinite(cfg["pressure_GPa"]):
            raise ValueError("圧力が不正です")
    for key in keys:
        v = cfg[key]
        if type(v) not in (float, int) or not math.isfinite(v) or v <= 0:
            raise ValueError("温度・時間刻み・摩擦係数には正の有限値が必要です")
    frames = 1 + math.ceil(cfg["steps"] / cfg["stride"])
    if heat:
        frames = 2 * frames + 2
    return 1048576 + count * 128 + frames * (48 * count + 512)


class Writer:
    def __init__(self, f, req, data, info, device, dof):
        import h5py
        self.f = f
        cfg = req["settings"]
        modes = ensembles(cfg)
        self.npt = "NPT" in modes
        self.valid = 0
        f.attrs.update(schema_version=2 if self.npt else 1, job_id=req["job_id"], revision_id=req["revision_id"],
                       input_hash=req["input_hash"], state="running", valid_frames=0,
                       settings_json=json.dumps(cfg), model=info["model"], model_sha256=info["sha256"],
                       environment_json=json.dumps(info), device=device, degrees_of_freedom=dof,
                       nonuniform=bool(cfg["steps"] % cfg["stride"]), pbc=[True]*3,
                       integrator=INTEGRATORS[modes[-1]],
                       initialization="Maxwell-Boltzmann", remove_translation=True)
        a = f.create_group("atoms")
        a.create_dataset("id", data=data["ids"], dtype=h5py.string_dtype("utf-8"))
        a.create_dataset("Z", data=data["z"], dtype="i4")
        a.create_dataset("mass_u", data=data["mass"], dtype="f8")
        f.create_dataset("cell_A", data=data["cell"], dtype="f8")
        f.create_dataset("origin_A", data=data["origin"], dtype="f8")
        frames = f.create_group("frames")
        n = len(data["ids"])
        self.heat = cfg.get("heat_steps", 0)
        self.end = self.heat + cfg.get("equil_steps", 0)

        def allocate(group):
            arrays = []
            names = ["step", "time_fs", "temperature_K", "Epot_eV", "Ekin_eV", "frac", "image"]
            if self.npt:
                names += ["scale", "pressure_GPa", "cell_A"]
            for key in names:
                tail = (n, 3) if key in ("frac", "image") else (3, 3) if key == "cell_A" else ()
                arrays.append(group.create_dataset(
                    key, shape=(0, *tail), maxshape=(None, *tail),
                    chunks=(1 if tail else 128, *tail), dtype="i8" if key in ("step", "image") else "f8"))
            return arrays
        self.arrays = allocate(frames)
        self.phases = []
        if self.heat:
            for name, mode in zip(("heating", "equilibration", "production"), modes):
                group = f.create_group("stages/" + name)
                group.attrs.update(ensemble=mode, integrator=INTEGRATORS[mode])
                self.phases.append(allocate(group))

    def append(self, row, frac, image, extra):
        groups = [self.arrays]
        if self.phases:
            # Boundary frames belong to both adjacent trajectories.
            if row[0] <= self.heat:
                groups.append(self.phases[0])
            if self.heat <= row[0] <= self.end:
                groups.append(self.phases[1])
            if row[0] >= self.end:
                groups.append(self.phases[2])
        for arrays in groups:
            for array, value in zip(arrays, (*row, frac, image, *extra)):
                array.resize(len(array) + 1, axis=0)
                array[-1] = value
        self.f.flush()
        self.f.attrs.modify("valid_frames", self.valid + 1)
        self.f.flush()
        self.valid += 1

    def finish(self, state, message):
        for array in self.arrays:
            if len(array) > self.valid:
                array.resize(self.valid, axis=0)
        for arrays in self.phases:
            valid = min(map(len, arrays))
            if valid and arrays[0][valid-1] > (self.arrays[0][-1] if self.valid else -1):
                valid -= 1
            for array in arrays:
                array.resize(valid, axis=0)
        self.f.attrs.update(state=state, message=message)
        self.f.flush()


def ramp_mtk(dyn, temperature):
    # ASE 3.26 IsotropicMTKNPT has no temperature setter. Update all kT and
    # mass terms from its constructors, keeping chain coordinates, momenta
    # and accumulated cell strain continuous throughout the ramp.
    from ase import units
    ratio = temperature / dyn._temperature_K
    dyn._temperature_K = temperature
    dyn._kT = dyn._thermostat._kT = dyn._barostat._kT = units.kB * temperature
    dyn._thermostat._Q *= ratio
    dyn._barostat._R *= ratio
    dyn._barostat._W *= ratio


def simulate(req, data, info, device, atoms, calc, send, check):
    import h5py
    import numpy as np
    from ase import units
    from ase.constraints import FixCom
    from ase.md.langevin import Langevin
    from ase.md.verlet import VelocityVerlet
    from ase.md.velocitydistribution import MaxwellBoltzmannDistribution, Stationary

    cfg = req["settings"]
    estimate = validate(cfg, len(atoms))
    if shutil.disk_usage(".").free < estimate + 64 * 1024**2:
        raise ValueError("軌跡を保存する容量が不足しています")
    rng = np.random.default_rng(cfg["seed"])
    atoms.calc = calc
    MaxwellBoltzmannDistribution(atoms, temperature_K=cfg["initial_K"], rng=rng)
    Stationary(atoms, preserve_temperature=False)
    heat = cfg.get("heat_steps", 0)
    equil = cfg.get("equil_steps", 0)
    modes = ensembles(cfg)
    npt = "NPT" in modes
    if npt:
        # MTK scales around zero. Store coordinates relative to the input origin.
        atoms.translate(-np.asarray(data["origin"]))
    dof = 3 * len(atoms) - 3
    dt = cfg["dt_fs"] * units.fs

    def integrator(mode, target):
        if mode == "NPT":
            from ase.md.nose_hoover_chain import IsotropicMTKNPT
            atoms.set_constraint()
            return IsotropicMTKNPT(atoms, timestep=dt, temperature_K=target,
                                   pressure_au=cfg["pressure_GPa"] * units.GPa,
                                   tdamp=cfg["tdamp_fs"] * units.fs, pdamp=cfg["pdamp_fs"] * units.fs)
        # The NVT phase fixes the cell reached by the preceding NPT phase.
        atoms.set_constraint(FixCom())
        if mode == "NVT":
            return Langevin(atoms, timestep=dt, temperature_K=target,
                            friction=cfg["friction_fs"] / units.fs, fixcm=False, rng=rng)
        return VelocityVerlet(atoms, timestep=dt)

    mode = modes[0]
    dyn = integrator(mode, cfg["initial_K"] if heat else cfg.get("target_K"))
    inv = np.linalg.inv(atoms.cell.array)
    steps = cfg["steps"]
    last_report = 0
    with h5py.File(Path("trajectory.h5"), "x") as f:
        writer = Writer(f, req, data, info, device, dof)
        try:
            for step in range(steps + 1):
                check()
                index = 0 if not heat or step <= heat else 1 if step <= heat + equil else 2
                phase = ("昇温", "事前緩和", "本計算")[index] if heat else "本計算"
                if step:
                    if modes[index] != mode:
                        mode = modes[index]
                        dyn = integrator(mode, cfg["target_K"])
                    if step <= heat:
                        target = cfg["initial_K"] + (cfg["target_K"] - cfg["initial_K"]) * step / heat
                        if mode == "NPT":
                            ramp_mtk(dyn, target)
                        else:
                            dyn.set_temperature(temperature_K=target)
                    dyn.step()
                    dyn.nsteps += 1
                # ASE integrates unwrapped Cartesian coordinates. Retain all
                # crossings, even when several cells are crossed between saves.
                if npt:
                    inv = np.linalg.inv(atoms.cell.array)
                full = (atoms.positions - (0 if npt else data["origin"])) @ inv
                if not np.isfinite(full).all() or np.abs(full).max() >= 2**52:
                    raise ValueError(f"ステップ {step} の座標異常")
                image = np.floor(full).astype(np.int64)
                frac = full - image
                edge = frac >= 1
                image[edge] += 1
                frac[edge] = 0
                ep = float(atoms.get_potential_energy())
                ek = float(atoms.get_kinetic_energy())
                temp = 2 * ek / (dof * units.kB)
                row = [step, step * cfg["dt_fs"], temp, ep, ek]
                if (not np.isfinite(row).all() or not math.isfinite(ep + ek)
                        or not np.isfinite(atoms.get_forces(apply_constraint=False)).all()):
                    raise ValueError(f"ステップ {step} で非有限値を検出")
                saved = step % cfg["stride"] == 0 or step == steps
                if saved:
                    extra = ()
                    if npt:
                        pressure = -atoms.get_stress(include_ideal_gas=True)[:3].mean() / units.GPa
                        scale = np.linalg.norm(atoms.cell[0]) / np.linalg.norm(data["cell"][0])
                        if not np.isfinite([pressure, scale]).all() or scale <= 0:
                            raise ValueError("圧力・格子が不正です")
                        extra = (scale, pressure, atoms.cell.array)
                    writer.append(row, frac, image, extra)
                now = time.monotonic()
                if saved or now - last_report >= .2:
                    send("running", 55 + 44 * step // steps,
                         f"{phase} ({mode}) {step}/{steps}　{row[1]:.8g} fs　{temp:.6g} K　"
                         f"U {ep:.9g}　K {ek:.9g}　全 {ep+ek:.9g} eV",
                         md=row, valid_frames=writer.valid)
                    last_report = now
            writer.finish("completed", "完了")
        except Exception as exc:
            writer.finish("stopped" if isinstance(exc, InterruptedError) else "failed", str(exc))
            raise
    send("completed", 100, "MD 完了")
