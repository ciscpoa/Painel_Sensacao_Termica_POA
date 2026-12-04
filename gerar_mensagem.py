"""Gera o Informativo de Sensação Térmica (hoje + 2 dias) a partir da previsão do painel.

Os arquivos ficam em saida/mensagem/, pasta ignorada pelo git. Lê docs/dados/previsao.json
(gravado por gerar_painel.py) e grava:
  mensagem_calor_AAAA-MM-DD.pdf   PDF A4 com a tabela, as orientações por nível e os sinais de alerta
  whatsapp.txt                    o mesmo conteúdo em texto para o WhatsApp
Com --formatos dá para pedir também png, html, markdown e json.

Pelo GitHub, use o workflow "Mensagem interna de calor (PDF)": ele gera o PDF com a senha do
secret SENHA_PDF_MENSAGEM e o entrega como artefato da execução.

Uso:
  python gerar_mensagem.py                                   # PDF e texto do WhatsApp em saida/mensagem/
  python gerar_mensagem.py --hoje 2026-12-03 --dias 3
  python gerar_mensagem.py --formatos pdf --senha-env SENHA_PDF_MENSAGEM
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from calor import mensagem

AQUI = Path(__file__).resolve().parent
ENTRADA = AQUI / "docs" / "dados" / "previsao.json"
SAIDA = AQUI / "saida" / "mensagem"
FUSO_POA = ZoneInfo("America/Sao_Paulo")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--entrada",
        type=Path,
        default=ENTRADA,
        help="previsao.json do painel",
    )
    parser.add_argument(
        "--saida",
        type=Path,
        default=SAIDA,
        help="pasta dos arquivos gerados (fora do site)",
    )
    parser.add_argument(
        "--hoje",
        type=date.fromisoformat,
        default=None,
        help="data de referência (AAAA-MM-DD); padrão: hoje em Porto Alegre",
    )
    parser.add_argument(
        "--dias",
        type=int,
        default=3,
        help="quantidade de dias (padrão: 3)",
    )
    parser.add_argument(
        "--formatos",
        default="pdf,whatsapp",
        help=(
            "lista separada por vírgula: "
            + ",".join(mensagem.FORMATOS)
            + " (padrão: pdf,whatsapp)"
        ),
    )
    parser.add_argument(
        "--senha-env",
        default=None,
        help="nome da variável de ambiente com a senha do PDF (AES-256)",
    )
    parser.add_argument(
        "--silencioso",
        action="store_true",
        help="não mostra o texto no terminal",
    )
    args = parser.parse_args(argv)

    senha = None
    if args.senha_env:
        senha = os.environ.get(args.senha_env, "")
        if not senha:
            print(
                f"Erro: a variável {args.senha_env} está vazia; o PDF não foi gerado.",
                file=sys.stderr,
            )
            return 2

    previsao = json.loads(args.entrada.read_text(encoding="utf-8"))
    hoje = args.hoje or datetime.now(FUSO_POA).date()
    resumo = mensagem.montar_resumo(previsao, hoje, args.dias)

    if len(resumo["dias"]) < args.dias:
        print(
            f"Aviso: a previsão só tem {len(resumo['dias'])} dia(s) a partir de {hoje.isoformat()}.",
            file=sys.stderr,
        )
    incompletos = [d["data"] for d in resumo["dias"] if d["horas_previstas"] < 24]
    if incompletos:
        print(
            f"Aviso: série horária incompleta em {', '.join(incompletos)}.",
            file=sys.stderr,
        )

    formatos = tuple(f.strip() for f in args.formatos.split(",") if f.strip())
    arquivos = mensagem.gravar_tudo(
        resumo,
        args.saida,
        formatos=formatos,
        senha=senha,
    )
    if not args.silencioso and "whatsapp" in arquivos:
        print(arquivos["whatsapp"].read_text(encoding="utf-8"))
    print(
        "Arquivos gravados: "
        + ", ".join(
            str(p.relative_to(AQUI)) if p.is_relative_to(AQUI) else str(p)
            for p in arquivos.values()
        ),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
