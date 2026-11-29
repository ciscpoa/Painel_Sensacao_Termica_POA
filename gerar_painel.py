"""Gera os dados do painel público do Protocolo de Calor de Porto Alegre.

Coleta a previsão diária pública do PoaClima/Catavento, as séries ECMWF/IFS e NOAA/GFS via
Open-Meteo, os avisos meteorológicos do INMET e as leituras das 10 estações Helper +
subprefeituras (rop.shp).
Grava:
  docs/dados/previsao.js      lido pela página (window.PREVISAO)
  docs/dados/previsao.json    os mesmos dados, para reutilização
  docs/img/compartilhar.png   cartão 1200x630 de Hoje (og:image)
  docs/alerta/*.html          páginas Open Graph individuais por dia
No GitHub Actions (variável GITHUB_ACTIONS) ou com --carimbar, também carimba a versão nos
endereços de docs/index.html (?v=AAAAMMDDHHMM), incluindo img/compartilhar.png.
Uso: python gerar_painel.py
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from calor import estacoes, inmet, poaclima, previsao, protocolo

AQUI = Path(__file__).resolve().parent
SAIDA = AQUI / "docs" / "dados"
DIAS_SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]

_MAPA_ICONE = {
    0: "sol", 1: "sol-poucas-nuvens", 2: "sol-poucas-nuvens",
    3: "nublado", 51: "chuvisco", 63: "chuva", 95: "chuva-raios",
}


def limpar(x):
    """Converte para tipos do JSON (NaN vira null)."""
    if isinstance(x, dict):
        return {str(k): limpar(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [limpar(v) for v in x]
    if isinstance(x, (np.floating, float)):
        return None if not math.isfinite(float(x)) else round(float(x), 2)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, np.bool_):
        return bool(x)
    return x


def extremos(dia: pd.DataFrame, coluna: str) -> dict:
    s = dia[coluna].dropna()
    if s.empty:
        return {"min": None, "h_min": None, "max": None, "h_max": None}
    return {"min": s.min(), "h_min": dia.loc[s.idxmin(), "time"].strftime("%H:%M"),
            "max": s.max(), "h_max": dia.loc[s.idxmax(), "time"].strftime("%H:%M")}


def resumo_uv(dia_gfs: pd.DataFrame) -> dict:
    com_nuvens, ceu_limpo = extremos(dia_gfs, "uv_index"), extremos(dia_gfs, "uv_index_clear_sky")
    return {"max": com_nuvens["max"], "h_max": com_nuvens["h_max"],
            "max_ceu_limpo": ceu_limpo["max"], "h_max_ceu_limpo": ceu_limpo["h_max"]}


def resumo_modelo(dia: pd.DataFrame, nmep: dict | None) -> dict:
    p_cen, p_max = float(dia["precip_center"].sum()), float(dia["precip_grid_max"].sum())
    codigo = protocolo.codigo_representativo(dia["weather_code"], p_cen)
    n = nmep or {10.0: None, 25.0: None, 50.0: None}
    est = protocolo.estabilidade(p_cen, p_max, codigo, n[10.0] or 0.0, n[25.0] or 0.0, n[50.0] or 0.0)
    seta, direcao = protocolo.vento_predominante(dia["wind_kmh"], dia["wind_dir"])
    return {
        "codigo": codigo, "condicao": protocolo.DESCRICAO_CODIGO[codigo], "estabilidade": est,
        "chuva_mm": p_cen, "chuva_max_grade_mm": p_max, "nmep_10": n[10.0], "nmep_25": n[25.0], "nmep_50": n[50.0],
        "ur_min": dia["rh2m"].min(), "ur_max": dia["rh2m"].max(),
        "vento_min": dia["wind_kmh"].min(), "vento_max": dia["wind_kmh"].max(), "rajada_max": dia["wind_gust_kmh"].max(),
        "vento_dir": direcao, "vento_seta": seta,
        "t2m": extremos(dia, "t2m"), "utci": extremos(dia, "utci"), "ibutg": extremos(dia, "wbgt"),
    }


def _carregar_fonte(tamanho: int, negrito: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidatas = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
        if negrito
        else [
