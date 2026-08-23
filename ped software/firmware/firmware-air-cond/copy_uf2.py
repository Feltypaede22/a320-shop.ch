Import("env")
import shutil
from pathlib import Path

def copy_uf2(source, target, env):
    build_dir = Path(env.subst("$BUILD_DIR"))
    uf2_files = list(build_dir.glob("*.uf2"))
    if not uf2_files:
        return
    src = uf2_files[0]
    # ped software/firmware/build/ohp_air_cond_firmware.uf2
    dest = Path(env.subst("$PROJECT_DIR")).parent / "build" / "ohp_air_cond_firmware.uf2"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    print(f"Copied {src.name} -> {dest}")

env.AddPostAction("$BUILD_DIR/${PROGNAME}.uf2", copy_uf2)
