"""Gera o arquivo de versão (recurso VERSIONINFO) que o PyInstaller embute no .exe.

A SignPath Foundation exige que o nome do produto e a versão estejam gravados no binário e
sejam iguais em todo build; o Windows também os mostra nas propriedades do arquivo.
Uso: python packaging/windows/make_version_info.py <saída.txt>
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = "AutoKey Pixel"


def read_version() -> str:
    text = (ROOT / "autokey_pixel" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def render(version: str) -> str:
    nums = [int(p) for p in re.findall(r"\d+", version)[:4]]
    nums += [0] * (4 - len(nums))
    tup = tuple(nums)
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'bsfraga'),
      StringStruct('FileDescription', '{PRODUCT}'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'AutoKeyPixel'),
      StringStruct('OriginalFilename', 'AutoKeyPixel.exe'),
      StringStruct('ProductName', '{PRODUCT}'),
      StringStruct('ProductVersion', '{version}'),
      StringStruct('LegalCopyright', 'MIT License'),
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])]),
  ],
)
"""


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.write_text(render(read_version()), encoding="utf-8")
    print(f"versão {read_version()} -> {out}")
