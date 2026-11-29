"""Transforma os ``report-*.json`` dos testes de integração em Markdown para o resumo do job.

Uso: python tests/integration/summary.py PASTA >> $GITHUB_STEP_SUMMARY
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def render(folder: Path) -> str:
    reports = sorted(folder.glob("report-*.json"))
    if not reports:
        return "### Precisão de tempo\n\nNenhum relatório foi gerado.\n"
    out = ["### Precisão de tempo medida no sistema real", ""]
    for path in reports:
        data = json.loads(path.read_text(encoding="utf-8"))
        out += [f"**{data.get('sistema', path.stem)}**", "", "| Cenário | Resultado |", "|---|---|"]
        for name, value in data.items():
            if name == "sistema":
                continue
            cells = "; ".join(f"{k}: {v}" for k, v in value.items())
            out.append(f"| {name} | {cells} |")
        out.append("")
    out.append("_Erro = medido no hook global menos o pedido. Valores informativos: o teste só reprova acima de uma tolerância folgada._")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(render(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))
