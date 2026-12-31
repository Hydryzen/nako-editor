"""Ajustes a lo que genera pyside6-android-deploy.

recipe: evita que Qt quede dos veces dentro del APK.
spec <wheel>: quita de --load-local-libs lo que el recorte eliminó.
"""
import re
import sys
import zipfile
from pathlib import Path


def patch_recipe() -> None:
    import PySide6

    template = (Path(PySide6.__file__).parent / "scripts" / "deploy_lib" / "android"
                / "recipes" / "PySide6" / "__init__.tmpl.py")
    text = template.read_text(encoding="utf-8")
    marker = "\nrecipe = PySideRecipe()"
    if marker not in text:
        raise SystemExit("La receta de PySide6 cambió; revisar el parche")
    cleanup = ('\n        # Ya están copiadas en la carpeta de librerías del APK.\n'
               '        shutil.rmtree(lib_dir)\n'
               '        shutil.rmtree(lib_dir.parent / "plugins")\n')
    template.write_text(text.replace(marker, cleanup + marker), encoding="utf-8")


def patch_spec(wheel: str) -> None:
    with zipfile.ZipFile(wheel) as archive:
        files = [Path(n).name for n in archive.namelist() if n.endswith(".so")]
    spec = Path("buildozer.spec")
    text = spec.read_text(encoding="utf-8")

    def keep(match):
        libs = [lib for lib in match.group(1).split(",")
                if lib and any(f.startswith((f"lib{lib}_", f"lib{lib}.")) for f in files)]
        print("Librerías locales:", libs)
        return "--load-local-libs=" + ",".join(libs)

    spec.write_text(re.sub(r"--load-local-libs=(\S*)", keep, text), encoding="utf-8")


if __name__ == "__main__":
    patch_recipe() if sys.argv[1] == "recipe" else patch_spec(sys.argv[2])
