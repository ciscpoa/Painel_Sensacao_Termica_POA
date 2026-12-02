"""Gera a mensagem "Calor e trabalho na rua" (hoje + 2 dias) a partir da previsão do painel.

Lê docs/dados/previsao.json (gravado por gerar_painel.py) e grava em docs/mensagem/:
  whatsapp.txt   texto pronto para colar no WhatsApp (tabela em bloco de largura fixa)
  mensagem.png   a mesma tabela em imagem, com as orientações
  index.html     página com a tabela e o botão "Copiar texto para o WhatsApp"
  mensagem.md    versão em Markdown (Teams, e-mail)
  mensagem.json  resumo estruturado, para outros usos

Depois da publicação, a página fica em
https://ciscpoa.github.io/Painel_Sensacao_Termica_POA/mensagem/

Uso:
  python gerar_mensagem.py                 # grava os arquivos e mostra o texto do WhatsApp
  python gerar_mensagem.py --hoje 2026-12-03 --dias 3
  python gerar_mensagem.py --sem-imagem    # não desenha o PNG
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from calor import mensagem

AQUI = Path(__file__).resolve().parent
ENTRADA = AQUI / "docs" / "dados" / "previsao.json"
SAIDA = AQUI / "docs" / "mensagem"
FUSO_POA = ZoneInfo("America/Sao_Paulo")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--entrada", type=Path, default=ENTRADA, help="previsao.json do painel")
    parser.add_argument("--saida", type=Path, default=SAIDA, help="pasta dos arquivos gerados")
    parser.add_argument("--hoje", type=date.fromisoformat, default=None,
                        help="data de referência (AAAA-MM-DD); padrão: hoje em Porto Alegre")
    parser.add_argument("--dias", type=int, default=3, help="quantidade de dias (padrão: 3)")
    parser.add_argument("--sem-imagem", action="store_true", help="não gera o PNG")
    parser.add_argument("--silencioso", action="store_true", help="não mostra o texto no terminal")
    args = parser.parse_args(argv)

    previsao = json.loads(args.entrada.read_text(encoding="utf-8"))
    hoje = args.hoje or datetime.now(FUSO_POA).date()
    resumo = mensagem.montar_resumo(previsao, hoje, args.dias)

    if len(resumo["dias"]) < args.dias:
        print(f"Aviso: a previsão só tem {len(resumo['dias'])} dia(s) a partir de {hoje.isoformat()}.", file=sys.stderr)
    incompletos = [d["data"] for d in resumo["dias"] if d["horas_previstas"] < 24]
    if incompletos:
        print(f"Aviso: série horária incompleta em {', '.join(incompletos)}.", file=sys.stderr)

    arquivos = mensagem.gravar_tudo(resumo, args.saida, imagem=not args.sem_imagem)
    if not args.silencioso:
        print(arquivos["whatsapp"].read_text(encoding="utf-8"))
    print("Arquivos gravados: " + ", ".join(str(p.relative_to(AQUI)) if p.is_relative_to(AQUI) else str(p)
                                           for p in arquivos.values()), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
