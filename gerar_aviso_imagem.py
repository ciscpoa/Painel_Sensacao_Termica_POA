"""Gera o aviso de sensação térmica em PNG vertical (hoje + 2 dias).

Lê docs/dados/previsao.json, o mesmo arquivo usado pelo painel e pelo PDF. Não baixa
previsão nem altera dados do repositório. Para atualizar antes, execute gerar_painel.py.

Exemplos:
  python gerar_aviso_imagem.py
  python gerar_aviso_imagem.py --hoje 2026-12-10
  python gerar_aviso_imagem.py --saida saida/aviso --executavel-chromium /usr/bin/chromium
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from calor import mensagem
from calor.aviso_imagem import gerar_aviso

AQUI = Path(__file__).resolve().parent
ENTRADA = AQUI / "docs" / "dados" / "previsao.json"
SAIDA = AQUI / "saida" / "aviso"
FUSO_POA = ZoneInfo("America/Sao_Paulo")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--entrada", type=Path, default=ENTRADA, help="previsao.json do painel")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta do PNG e do HTML")
    parser.add_argument(
        "--hoje",
        type=date.fromisoformat,
        default=None,
        help="primeiro dia do aviso (AAAA-MM-DD); padrão: hoje em Porto Alegre",
    )
    parser.add_argument(
        "--executavel-chromium",
        default=None,
        help="caminho opcional do Chromium; no Actions, o Playwright usa o navegador instalado",
    )
    args = parser.parse_args(argv)

    if not args.entrada.exists():
        print(f"Erro: arquivo não encontrado: {args.entrada}", file=sys.stderr)
        return 2
    previsao = json.loads(args.entrada.read_text(encoding="utf-8"))
    hoje = args.hoje or datetime.now(FUSO_POA).date()
    resumo = mensagem.montar_resumo(previsao, hoje, 3)

    if len(resumo["dias"]) != 3:
        print(
            f"Erro: são necessários 3 dias a partir de {hoje.isoformat()}; "
            f"a previsão forneceu {len(resumo['dias'])}.",
            file=sys.stderr,
        )
        return 2
    incompletos = [d["data"] for d in resumo["dias"] if d["horas_previstas"] < 24]
    if incompletos:
        print(
            f"Aviso: série horária incompleta em {', '.join(incompletos)}.",
            file=sys.stderr,
        )

    destino = args.saida / f"aviso_sensacao_termica_{hoje.isoformat()}.png"
    png, html = gerar_aviso(resumo, destino, executavel_chromium=args.executavel_chromium)
    print(f"PNG: {png}")
    print(f"HTML: {html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
