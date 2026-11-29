"""Monta o corpo do rascunho da Release: notas, SHA256 e o checklist manual como lista de tarefas.

Uso: release_body.py TAG SHA256SUMS > body.md
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def checklist_tasks(text: str) -> str:
    """Itens ``- [ ]`` do docs/RELEASE_CHECKLIST.md, cabeçalhos preservados."""
    return text.strip()


def build_body(tag: str, sums: str, notes: str, checklist: str) -> str:
    return "\n".join([
        f"> **Rascunho de {tag}.** Não publique antes de baixar os arquivos e marcar o checklist abaixo.",
        "> Os binários são exatamente os que o CI testou: nada é recompilado na publicação.",
        "",
        notes.strip(),
        "",
        "## SHA256",
        "```",
        sums.strip(),
        "```",
        "",
        "## Checklist de release (manual)",
        checklist_tasks(checklist),
        "",
    ])


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    tag, sums_path = argv[1], Path(argv[2])
    notes = (ROOT / ".github" / "release-notes.md").read_text(encoding="utf-8")
    checklist = (ROOT / "docs" / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    sys.stdout.write(build_body(tag, sums_path.read_text(encoding="utf-8"), notes, checklist))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
