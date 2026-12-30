"""The build: pick the presets, export the models, write the project, check it."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import orca as orca_module
from . import project, scad
from . import settings as settings_module
from .config import Config, Filament, Printer
from .errors import BuildError, suggest
from .orca import Orca, Preset, summary
from .printfile import ONLY, Condition, Entry, Pick, Placement, Plate, Print, PrintObject, matching


def _split_overrides(overrides: list[str], objects: dict) -> dict[str | None, dict[str, str]]:
    """--set values, by object name; None holds those for the whole print."""
    out: dict[str | None, dict[str, str]] = {None: {}, **{name: {} for name in objects}}
    single = []
    for text in overrides:
        key, sep, value = text.partition("=")
        if not sep or not key.strip() or not value.strip():
            raise BuildError(f"--set {text}: write it as name=value or object.name=value")
        name, dot, setting = key.strip().rpartition(".")
        if dot:
            if name not in objects:
                raise BuildError(f"--set {text}: there is no object '{name}'.{suggest(name, objects)}")
            single.append((name, setting, value.strip()))
        else:
            for target in objects if settings_module.works_per_object(setting) and setting in settings_module.known()["process"] else (None,):
                out[target][setting] = value.strip()
    for name, setting, value in single:  # last, since they say more exactly what is meant
        out[name][setting] = value
    return out


def _picks(design: Print, flags: list[str]) -> dict[str, Pick]:
    picks = dict(design.picks)
    for text in flags:
        role, sep, name = text.rpartition("=")
        if sep and role not in design.materials or not sep and ONLY not in design.materials:
            raise BuildError(f"--filament {text}: this print needs " + (
                "just the name of a filament" if ONLY in design.materials else f"MATERIAL=FILAMENT, with one of: {', '.join(design.materials)}"))
        picks[role] = Pick(name)
    return picks


def _filaments(design: Print, config: Config, picks: dict[str, Pick]) -> dict[str, tuple[Filament, str | None]]:
    """By role: the filament, and the preset if the user named one."""
    out = {}
    for role, material in design.materials.items():
        pick = picks.get(role)
        filament = config.filament(pick.filament) if pick else config.default_filament(material.types[0])
        if filament.material not in material.types:
            raise BuildError(f"{filament.name} is {filament.material}, but this design needs {' or '.join(material.types)}" + (f" for '{role}'" if role else ""))
        out[role] = filament, pick.preset if pick else None
    return out


def _process(printer: Printer, material: str, config: Config) -> str:
    if material not in printer.processes:
        raise BuildError(f"printer '{printer.name}' in {config.path} has no process for {material}. It has: {', '.join(printer.processes)}")
    return printer.processes[material]


def _models(obj: PrintObject, defines: dict, slots: dict[str, int], work: Path, program: str) -> tuple[list[project.Body], dict, list[str]]:
    """An object's bodies, one for each filament it uses, its support regions, and warnings."""
    work.mkdir()
    roles, warnings = [], []
    if not obj.whole and len({slots[r] for r in obj.roles.values()}) > 1:
        roles = scad.materials(obj.source, defines, list(obj.roles), work, program, warnings)
    with ThreadPoolExecutor(2) as pool:
        regions = pool.submit(scad.regions, obj.source, defines, work, program)
        if roles:
            jobs = [(r, pool.submit(scad.export_material, obj.source, defines, r, work / f"role{i}.stl", program)) for i, r in enumerate(roles)]
            bodies = [project.Body(f"{obj.name}_{r}", mesh, slots[obj.roles[r]]) for r, job in jobs if (mesh := job.result())]
            if not bodies:
                raise BuildError(f"{obj.source.name} is empty")
        else:
            bodies = [project.Body(obj.name, scad.export(obj.source, defines, work / "body.stl", program, warnings), slots[obj.own])]
        return bodies, regions.result(), warnings


def _defines(entries: list[Entry]) -> dict:
    out = {}
    for entry in entries:
        out.update(entry.values)
    return {k: v for k, v in out.items() if v is not None}


def build(
    design: Print, config: Config, printer: str | None = None, filaments: list[str] = (), overrides: list[str] = (),
    output: Path | None = None, check: bool = True, force: bool = False,
    say: Callable[[str], None] = print, warn: Callable[[str], None] = print,
) -> Path:
    machine = config.printer(printer or design.printer)
    other = printer if printer and printer != (design.printer or config.default_printer) else None
    output = (output or design.path.with_name(f"{design.name}.{other}.3mf" if other else f"{design.name}.3mf")).resolve()
    if output.exists() and not force and not project.is_generated(output):
        raise BuildError(f"{output} was not made by buildprint, so it will not be replaced. Use -o to write elsewhere, or --force")
    if not output.parent.is_dir():
        raise BuildError(f"{output.parent} does not exist")
    changes = _split_overrides(list(overrides), design.objects)
    chosen = _filaments(design, config, _picks(design, list(filaments)))
    kinds = {role: filament.material for role, (filament, _) in chosen.items()}
    main = next(iter(kinds.values()))
    process_name = _process(machine, main, config)
    plate = machine.plates.get(main, machine.plate)
    scad_program = scad.find(config.scad_executable)
    orca_program = orca_module.find(config.orca_executable)

    with tempfile.TemporaryDirectory(prefix="buildprint-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        orca = Orca(orca_program, config.orca_data_dir or orca_module.default_data_dir(), work)
        printer_preset = orca.find_preset("machine", machine.preset)
        process = orca.find_preset("process", process_name)
        # roles that use the same filament share a slot, so they need no filament change
        loaded: list[tuple[Filament, Preset]] = []
        slots, warnings = {}, []
        for role, (filament, wanted) in chosen.items():
            preset, remark = orca.pick_filament(filament, wanted, printer_preset)
            if remark and remark not in warnings:
                warnings.append(remark)
            if (filament, preset) not in loaded:
                loaded.append((filament, preset))
            slots[role] = loaded.index((filament, preset)) + 1
        if len(loaded) > 1 and not machine.multi_filament:
            raise BuildError(
                f"this print uses {len(loaded)} filaments ({', '.join(f.name for f, _ in loaded)}), and your config doesn't say that "
                f"printer '{machine.name}' can change them (multi_filament: true). To print it in one, choose the same filament for all its materials"
            )
        base = orca.resolve(printer_preset, process, [preset for _, preset in loaded])
        base_settings = project.read_settings(base)
        nozzle = float(base_settings["nozzle_diameter"][0])
        if not any(abs(nozzle - n) < 1e-6 for n in design.nozzles):
            raise BuildError(
                f"this design is for a {' or '.join(f'{n:g}' for n in design.nozzles)} mm nozzle, but '{machine.preset}' has {nozzle:g} mm. "
                f"If the design works with that too, add it to 'nozzle' in {design.path}"
            )
        tints = [f.color or next((design.materials[r].color for r, s in slots.items() if s == i and design.materials[r].color), None)
                 for i, (f, _) in enumerate(loaded, 1)]
        if len(base_settings.get("filament_colour", [])) == len(tints):
            base_settings["filament_colour"] = [t or old for t, old in zip(tints, base_settings["filament_colour"])]

        with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
            version_job = pool.submit(scad.version, scad_program)
            jobs = {
                name: pool.submit(_models, obj, _defines(matching(obj.defines, nozzle, obj.own, kinds)), slots, work / f"model{i}", scad_program)
                for i, (name, obj) in enumerate(design.objects.items())
            }
            models = {name: job.result() for name, job in jobs.items()}
            scad_version = version_job.result()

        versions = {"orca": project.metadata(base).get("OrcaSlicer", "unknown"), "scad": scad_version}
        for tool, tested in design.tested_with.items():
            if str(tested) != versions[tool]:
                warn(f"this design was tested with {tool} {tested}; you have {versions[tool]}")
        say(f"{machine.name}, {nozzle:g} mm nozzle, {plate}, OrcaSlicer {versions['orca']}")
        say(f"process: {process.name}")
        for filament, preset in loaded:
            used_for = [r for r, s in slots.items() if loaded[s - 1] == (filament, preset) and r != ONLY]
            say(f"filament: {filament.name}, preset '{preset.name}'" + (f", for {', '.join(used_for)}" if used_for else ""))
            if orca.fits(preset, printer_preset) is None:
                say("  (which printers it is for depends on something buildprint can't read, so check that it suits this one)")

        tweaks = settings_module.resolve(matching(design.plate_settings, nozzle, ONLY, kinds), base_settings, changes[None], "plate_settings")
        full = project.project_settings(base_settings, tweaks.values, plate)
        lines = [f"all plates: {line}" for line in tweaks.report]
        warnings += tweaks.warnings
        parts, supported, brims = [], [], set()
        for name, obj in design.objects.items():
            bodies, regions, notes = models[name]
            warnings += [f"{name}: {n.removeprefix('WARNING:').strip()}" for n in notes]
            entries = matching(obj.settings, nozzle, obj.own, kinds)
            if "support_enforcer" in regions:
                style = "tree" if full["support_type"].startswith("tree") else "normal"
                entries.insert(0, Entry({"enable_support": True, "support_type": f"{style}(manual)"}, Condition(), "its support tags"))
            own = settings_module.resolve(entries, full, changes[name], f"objects.{name}", per_object=True)
            lines += [f"{name}: {line}" for line in own.report]
            warnings += [f"{name}: {w}" for w in own.warnings]
            values = {k: ",".join(v) if isinstance(v, list) else v for k, v in own.values.items()}
            if "support_enforcer" in regions and values["enable_support"] == "1":
                supported.append(name)
            if values.get("brim_type", "no_brim") != "no_brim":
                brims.add(name)
            parts.append(project.Part(name, bodies, regions, values, slots[obj.own]))
        for line in lines:
            say(f"  {line}")
        for warning in warnings:
            warn(warning)

        _, _, width, depth = project.bed(full)
        candidate = work / "candidate.3mf"
        layout = design.layout_for(width, depth)
        if layout:
            plates = list(layout.plates)
            say(f"layout: the one for a {layout.bed[0]:g} x {layout.bed[1]:g} bed")
            for name, obj in design.objects.items():
                placed = sum(p.object == name for plate_ in plates for p in plate_.place)
                if not placed:
                    warn(f"{name} is not in this layout, so it will not be printed")
                elif obj.count not in (1, placed):
                    warn(f"{name} has count {obj.count}, but this layout places {placed}")
        else:
            if design.layouts:
                warn(f"no layout fits a {width:g} x {depth:g} bed, so the objects are arranged automatically")
            start = Plate(tuple(Placement(name, 0, 0) for name, obj in design.objects.items() for _ in range(obj.count)))
            project.write(candidate, base, full, parts, [start])
            arranged, _ = orca.run("--arrange", "1", candidate.name, purpose="arranging the objects")
            plates = project.read_layout(arranged / "out.3mf")
            say(f"layout: automatic, {len(plates)} plate{'s' if len(plates) > 1 else ''}")
        by_name = {p.name: p for p in parts}
        for i, plate_ in enumerate(plates, 1):
            for place in plate_.place:
                if project.outside(by_name[place.object], place, width, depth):
                    on = f" on plate {i}" if len(plates) > 1 else ""
                    raise BuildError(f"{place.object} at [{place.x:g}, {place.y:g}]{on} reaches over the edge of the {width:g} x {depth:g} bed")
        used = {place.object for plate_ in plates for place in plate_.place}
        parts = [p for p in parts if p.name in used]
        project.write(candidate, base, full, parts, plates, f" from {design.name}/{design.path.name}")

        if check:
            one_by_one = any(p.settings.get("print_sequence", full["print_sequence"]) == "by object" for p in plates)
            hint = "do any objects overlap?" + (" They are printed one by one, which needs a lot of room around each" if one_by_one else "")
            sliced, _ = orca.run("--slice", "0", candidate.name, purpose=f"slicing the project ({hint})")
            if wrong := project.differences(candidate, sliced / "out.3mf"):
                raise BuildError("OrcaSlicer did not accept everything in the project:\n  " + "\n  ".join(wrong))
            for i, plate_ in enumerate(plates, 1):
                gcode = sliced / f"plate_{i}.gcode"
                on = f"plate {i}{f' ({plate_.name})' if plate_.name else ''}: " if len(plates) > 1 else ""
                if not gcode.is_file():
                    raise BuildError(f"{on}OrcaSlicer made no G-code")
                info = summary(gcode.read_text(encoding="utf-8", errors="replace"))
                here = {p.object for p in plate_.place}
                if here & set(supported) and not any("support" in f.lower() for f in info["features"]):
                    warn(f"{on}the support tags made no supports. Do they touch a surface that needs them?")
                if here & brims and "Brim" not in info["features"]:
                    warn(f"{on}the design asks for a brim, but none was made. Supports around the foot can leave no room for it")
                say(f"{on}sliced without errors" + (f": {info['time']}" if info["time"] else "") + (f", {info['grams']} g" if info["grams"] else ""))

        partial = output.with_name(output.name + ".partial")
        try:
            partial.write_bytes(candidate.read_bytes())
            os.replace(partial, output)
        except OSError as e:
            partial.unlink(missing_ok=True)
            raise BuildError(f"cannot write {output}: {e}. Is it open in another program?") from e
    return output
