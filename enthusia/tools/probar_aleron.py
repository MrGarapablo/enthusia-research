"""Experimento local sobre car_visual.cpp de GT4R c24658f5. No modifica el fork."""
import argparse
from pathlib import Path
import shlex
import subprocess


def preparar(fuente):
    def cambio(antes, despues):
        nonlocal fuente
        if fuente.count(antes) != 1:
            raise ValueError(f"Revisar versión de GT4R: {antes}")
        fuente = fuente.replace(antes, despues)

    cambio('#include "base/log.h"', '#include "base/log.h"\n#include "base/file.h"')
    cambio("std::optional<scene::Model> own;", "std::optional<scene::Model> own, raised;")
    cambio("own_body_ = true;", '''own_body_ = true;
            if (mod->glb_path.ends_with(".speed0.glb")) {
                if (auto bytes = gt3r::read_host_file(mod->glb_path + ".out.glb")) {
                    ModCarBody end = *mod;
                    end.glb = std::make_shared<const Bytes>(std::move(*bytes));
                    raised = own_body(end, spec, name, opt.generate_mod_lods);
                    if (raised->meshes.size() != own->meshes.size()) throw FormatError("speed0 mesh count");
                    for (size_t i = 0; i < raised->meshes.size(); ++i) {
                        const auto &a = own->meshes[i], &b = raised->meshes[i];
                        if (a.vertices.size() != b.vertices.size() || a.indices != b.indices)
                            throw FormatError("speed0 topology");
                    }
                    moving_ = std::make_unique<Moving>();
                    moving_->weights.push_back(mdls::kSpeedPartCell);
                }
            }''')
    cambio("for (u16 w : moving_->weights) {", """if (raised) ends.push_back(std::move(*raised));
            else for (u16 w : moving_->weights) {""")
    cambio("const float w = std::clamp(raw, 0.0f, 1.0f);", """const float w = std::clamp(raw, 0.0f, 1.0f);
        if (own_body_ && w != m.shown[k]) LOG_INFO("speed0 t=%u w=%.5f", m.time_ms, w);""")
    fuente = fuente.replace("const size_t b = s.brake_lamps ? 1 : 0;", "const size_t b = !own_body_ && s.brake_lamps ? 1 : 0;")
    return fuente


def compilar(build, salida):
    salida.mkdir(parents=True, exist_ok=True)
    cpp = salida/"car_visual.cpp"
    cpp.write_text(preparar((build.parent/"src/gt4r/race/car_visual.cpp").read_text()))
    cmds = subprocess.check_output(["ninja", "-t", "commands", "gt4r"], cwd=build, text=True).splitlines()
    cc = shlex.split(next(c for c in cmds if c.endswith("/race/car_visual.cpp")))
    obj = salida/"car_visual.o"
    subprocess.run(cc[:cc.index("-MD")] + ["-c", cpp, "-o", obj], cwd=build, check=True)
    ld = shlex.split(next(c for c in cmds if " -o gt4r " in c).split("&&")[1])
    ld = [x for x in ld if not x.startswith("-Wl,--dependency-file=")]
    ld[ld.index("-o")+1] = salida/"gt4r"
    ld.insert(ld.index("libgt4r_engine.a"), obj)
    subprocess.run(ld, cwd=build, check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("build", type=Path)
    p.add_argument("salida", type=Path)
    a = p.parse_args()
    compilar(a.build.resolve(), a.salida.resolve())
