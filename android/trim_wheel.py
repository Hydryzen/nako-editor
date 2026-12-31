"""Recorta el wheel de PySide6 para Android a lo que usa el editor.

Uso: trim_wheel.py <wheel> <carpeta de salida> <llvm-readelf>
Conserva QtCore, QtGui, QtWidgets y los plugins necesarios, más las librerías
de las que dependen según su cabecera ELF. Los .jar y .xml se conservan.
"""
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

MODULES = {"Core", "Gui", "Widgets"}
PLUGINS = {"platforms", "imageformats", "styles"}


def needed(readelf: str, data: bytes) -> set:
    with tempfile.NamedTemporaryFile(suffix=".so") as handle:
        handle.write(data)
        handle.flush()
        output = subprocess.run([readelf, "--needed-libs", handle.name],
                                check=True, capture_output=True, text=True).stdout
    return set(re.findall(r"^\s*(\S+\.so[.\d]*)\s*$", output, re.M))


def trim(source: str, folder: str, readelf: str) -> Path:
    target = Path(folder) / Path(source).name
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as wheel:
        names = wheel.namelist()
        libs = {PurePosixPath(n).name: n for n in names
                if n.startswith("PySide6/Qt/lib/") and ".so" in n}
        keep, pending = set(), []

        for name in names:
            path = PurePosixPath(name)
            parts = path.parts
            if not name.endswith(".so") or parts[0] != "PySide6":
                continue
            module = re.fullmatch(r"Qt(\w+)\.abi3\.so", path.name)
            if len(parts) == 2 and (path.name.startswith("libpyside6.")
                                    or (module and module.group(1) in MODULES)):
                pending.append(name)
            elif parts[1:3] == ("Qt", "plugins") and parts[3] in PLUGINS:
                # Los plugins de módulos que no se incluyen (SVG, PDF...) sobran.
                extra = {n for n in needed(readelf, wheel.read(name))
                         if n in libs and not re.match(r"libQt6(Core|Gui|Widgets|OpenGL|Network|DBus)_", n)}
                if not extra:
                    pending.append(name)

        while pending:
            name = pending.pop()
            if name in keep:
                continue
            keep.add(name)
            pending += [libs[n] for n in needed(readelf, wheel.read(name)) if n in libs]

        def wanted(name: str) -> bool:
            if name in keep:
                return True
            if name.startswith(("PySide6/include/", "PySide6/typesystems/", "PySide6/glue/",
                                "PySide6/Qt/qml/", "PySide6/Qt/translations/")):
                return name.endswith((".jar", ".xml"))
            return not (name.startswith("PySide6/") and name.endswith((".so", ".pyi")))

        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
            for info in wheel.infolist():
                if wanted(info.filename):
                    out.writestr(info, wheel.read(info))

    print("Bibliotecas conservadas:", *sorted(PurePosixPath(n).name for n in keep), sep="\n  ")
    return target


if __name__ == "__main__":
    trim(*sys.argv[1:4])
