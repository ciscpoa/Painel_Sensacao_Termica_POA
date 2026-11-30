# -*- coding: utf-8 -*-
"""Coleta os avisos publicados pela Defesa Civil de Porto Alegre.

A página municipal informa a data de publicação, título e, quando declarada
no próprio título, a cor do alerta. Ela não fornece vigência horária nem
associação individual a cada subprefeitura. Por isso, a janela de dois dias
abaixo é uma regra operacional do coletor, e não uma vigência oficial.
"""
from __future__ import annotations

import os
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

URL_AVISOS_DEFESA_CIVIL = os.environ.get(
    "URL_AVISOS_DEFESA_CIVIL",
    "https://prefeitura.poa.br/defesa-civil/avisos-e-alertas",
)
VIGENCIA_DIAS = 2
TIMEOUT_S = 20
FUSO_POA = ZoneInfo("America/Sao_Paulo")
_CABECALHOS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9",
}
_MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5,
    "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
    "outubro": 10, "novembro": 11, "dezembro": 12,
}
_RE_ANO = re.compile(r"alertas\s+emitidos\s+em\s+(20\d{2})", re.I)
_RE_DATA = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})")
_RE_COR = re.compile(r"\b(vermelh[oa]|laranja|amarel[oa])\b", re.I)


def _sem_acento(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    ).lower().strip()


def _limpar_titulo(texto: str) -> str:
    t = re.sub(r"[-–—]?\s*\d{1,2}\s*/\s*\d{1,2}\s*$", "", texto).strip()
    return re.sub(r"\s{2,}", " ", t).strip(" -–—·")


def _parse_pagina(html: str, url_base: str = URL_AVISOS_DEFESA_CIVIL) -> list[dict[str, Any]]:
    """Percorre o HTML em ordem, herdando ano da seção e mês do parágrafo."""
    soup = BeautifulSoup(html, "html.parser")
    avisos: list[dict[str, Any]] = []
    ano_atual: int | None = None
    mes_atual: int | None = None

    def marcar(texto: str) -> None:
        nonlocal ano_atual, mes_atual
        m_ano = _RE_ANO.search(texto)
        if m_ano:
            ano_atual = int(m_ano.group(1))
            mes_atual = None
            return
        chave = _sem_acento(texto).strip(" :*.-–—")
        if chave in _MESES:
            mes_atual = _MESES[chave]

    for no in soup.descendants:
        if isinstance(no, NavigableString):
            texto = str(no).strip()
            if texto:
                marcar(texto)
            continue
        if not isinstance(no, Tag):
            continue
        if no.name in ("h1", "h2", "h3", "h4", "strong", "b"):
            marcar(no.get_text(" ", strip=True))
            continue
        if no.name != "a" or not no.get("href"):
            continue

        rotulo = no.get_text(" ", strip=True)
        alvo = _sem_acento(rotulo)
        if not rotulo or ("alerta" not in alvo and "aviso" not in alvo):
            continue
        if ano_atual is None or mes_atual is None:
            continue

        vizinho = BeautifulSoup(
            "".join(str(s) for s in no.next_siblings)[:60], "html.parser"
        ).get_text(" ", strip=True)[:6]
        m_data = None
        for candidato in (rotulo, rotulo + vizinho):
            for m in _RE_DATA.finditer(candidato):
                if 1 <= int(m.group(1)) <= 31 and 1 <= int(m.group(2)) <= 12:
                    m_data = m
            if m_data:
                break
        if not m_data:
            continue

        dia, mes = int(m_data.group(1)), int(m_data.group(2))
        try:
            quando = date(ano_atual, mes, dia)
        except ValueError:
            continue
        m_cor = _RE_COR.search(rotulo)
        avisos.append({
            "data": quando.isoformat(),
            "data_br": quando.strftime("%d/%m/%Y"),
            "titulo": _limpar_titulo(rotulo),
            "cor_declarada": _sem_acento(m_cor.group(1)) if m_cor else None,
            "url": urljoin(url_base, no["href"]),
            "ano": ano_atual,
        })

    vistos: set[tuple[str, str]] = set()
    unicos: list[dict[str, Any]] = []
    for aviso in sorted(avisos, key=lambda x: x["data"], reverse=True):
        chave = (aviso["data"], aviso["url"])
        if chave not in vistos:
            vistos.add(chave)
            unicos.append(aviso)
    return unicos


def coletar_avisos_defesa_civil(hoje: date | None = None) -> dict[str, Any]:
    """Retorna avisos recentes e seu estado de consulta, sem inventar severidade.

    A lista `vigentes` segue a janela operacional de publicação de hoje/ontem
    e avisos futuros. Uma consulta vazia ou com estrutura inesperada é marcada
    como não validada, para não ser confundida com ausência de risco.
    """
    agora = datetime.now(FUSO_POA)
    hoje = hoje or agora.date()
    resultado: dict[str, Any] = {
        "vigentes": [], "ultimo": None, "total": 0, "total_ano": 0,
        "consultado": False, "estrutura_ok": False,
        "fonte": "Defesa Civil de Porto Alegre",
        "url": URL_AVISOS_DEFESA_CIVIL,
        "verificado_em": agora.isoformat(timespec="seconds"),
        "regra_janela_dias": VIGENCIA_DIAS,
        "observacao": (
            "A fonte informa data de publicação, não horário oficial de vigência "
            "nem recorte por subprefeitura."
        ),
    }
    try:
        resposta = requests.get(
            URL_AVISOS_DEFESA_CIVIL, timeout=TIMEOUT_S, headers=_CABECALHOS
        )
        resposta.raise_for_status()
    except Exception as exc:
        resultado["erro"] = f"Falha ao consultar a página: {exc}"
        print(f"[Defesa Civil] {resultado['erro']}")
        return resultado

    try:
        avisos = _parse_pagina(resposta.text, resposta.url or URL_AVISOS_DEFESA_CIVIL)
    except Exception as exc:
        resultado["erro"] = f"Falha ao interpretar a página: {exc}"
        print(f"[Defesa Civil] {resultado['erro']}")
        return resultado

    resultado["consultado"] = True
    resultado["total"] = len(avisos)
    resultado["total_ano"] = sum(1 for a in avisos if a["ano"] == hoje.year)
    resultado["estrutura_ok"] = len(avisos) > 0
    if not resultado["estrutura_ok"]:
        resultado["erro"] = "Nenhum aviso foi interpretado; estrutura da página não validada."
        print(
            "[Defesa Civil] NENHUM aviso interpretado. "
            f"HTML={len(resposta.text)} chars; links={resposta.text.count('<a ')}"
        )
        return resultado

    limite = hoje - timedelta(days=VIGENCIA_DIAS - 1)
    resultado["vigentes"] = [
        a for a in avisos
        if (data_aviso := date.fromisoformat(a["data"])) > hoje or data_aviso >= limite
    ]
    resultado["ultimo"] = avisos[0] if avisos else None
    print(
        f"[Defesa Civil] {len(resultado['vigentes'])} aviso(s) na janela; "
        f"{resultado['total']} aviso(s) interpretado(s)."
    )
    return resultado
