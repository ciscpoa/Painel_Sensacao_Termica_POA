"""Gera os dados de previsão do painel público do Protocolo de Calor de Porto Alegre.

Coleta a previsão diária pública do PoaClima/Catavento e as séries ECMWF/IFS e NOAA/GFS via
Open-Meteo.

A coleta das 10 estações Helper, o cálculo de UTCI/Tmrt das estações e a associação das
subprefeituras são executados separadamente por atualizar_estacoes.py, com atualização
independente a cada 15 minutos. Este arquivo mantém somente a rotina de previsão, executada
a cada 3 horas.

O modelo de cada dia (média ensemble, NOAA/GFS ou ECMWF/IFS) é escolhido no arquivo
modelo_gatilhos.txt, na raiz do repositório; sem ele, vale a média (ensemble). O modelo
escolhido define o nível do protocolo e os valores de sensação térmica do painel naquele dia.

Grava:
  docs/dados/previsao.js             lido pela página (window.PREVISAO)
  docs/dados/previsao.json           os mesmos dados, para reutilização
  docs/dados/estado_protocolo.json   estado persistido (trava diária + futuros + rodadas)
  docs/img/compartilhar.png          cartão 1200x630 de Hoje (og:image)
  docs/alerta/*.html                 páginas Open Graph individuais por dia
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
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from calor import poaclima, previsao, protocolo

AQUI = Path(__file__).resolve().parent
SAIDA = AQUI / "docs" / "dados"
ESTADO_PROTOCOLO = SAIDA / "estado_protocolo.json"

# Modelo de cada dia: arquivo de configuração editável pela equipe (ver o próprio arquivo).
# O modelo escolhido define a sensação térmica, a temperatura da madrugada e o IBUTG que o
# protocolo avalia, e também a sensação térmica mostrada no painel, nas imagens de
# compartilhamento e na mensagem interna daquele dia.
CONFIG_MODELOS = AQUI / "modelo_gatilhos.txt"
MODELO_PADRAO = "ensemble"
NOMES_MODELOS = {
    "ensemble": "Média (ensemble) dos modelos ECMWF/IFS e NOAA/GFS",
    "gfs": "NOAA/GFS",
    "ecmwf": "ECMWF/IFS",
}
APELIDOS_MODELOS = {
    "ensemble": "ensemble", "media": "ensemble", "média": "ensemble", "mme": "ensemble",
    "gfs": "gfs", "noaa": "gfs", "noaa/gfs": "gfs",
    "ecmwf": "ecmwf", "ifs": "ecmwf", "ecmwf/ifs": "ecmwf",
}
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
    return {
        "min": s.min(),
        "h_min": dia.loc[s.idxmin(), "time"].strftime("%H:%M"),
        "max": s.max(),
        "h_max": dia.loc[s.idxmax(), "time"].strftime("%H:%M"),
    }


def resumo_uv(dia_gfs: pd.DataFrame) -> dict:
    com_nuvens, ceu_limpo = extremos(dia_gfs, "uv_index"), extremos(dia_gfs, "uv_index_clear_sky")
    return {
        "max": com_nuvens["max"],
        "h_max": com_nuvens["h_max"],
        "max_ceu_limpo": ceu_limpo["max"],
        "h_max_ceu_limpo": ceu_limpo["h_max"],
    }


def resumo_modelo(dia: pd.DataFrame, nmep: dict | None) -> dict:
    p_cen, p_max = float(dia["precip_center"].sum()), float(dia["precip_grid_max"].sum())
    codigo = protocolo.codigo_representativo(dia["weather_code"], p_cen)
    n = nmep or {10.0: None, 25.0: None, 50.0: None}
    est = protocolo.estabilidade(p_cen, p_max, codigo, n[10.0] or 0.0, n[25.0] or 0.0, n[50.0] or 0.0)
    seta, direcao = protocolo.vento_predominante(dia["wind_kmh"], dia["wind_dir"])
    return {
        "codigo": codigo,
        "condicao": protocolo.DESCRICAO_CODIGO[codigo],
        "estabilidade": est,
        "chuva_mm": p_cen,
        "chuva_max_grade_mm": p_max,
        "nmep_10": n[10.0],
        "nmep_25": n[25.0],
        "nmep_50": n[50.0],
        "ur_min": dia["rh2m"].min(),
        "ur_max": dia["rh2m"].max(),
        "vento_min": dia["wind_kmh"].min(),
        "vento_max": dia["wind_kmh"].max(),
        "rajada_max": dia["wind_gust_kmh"].max(),
        "vento_dir": direcao,
        "vento_seta": seta,
        "t2m": extremos(dia, "t2m"),
        "utci": extremos(dia, "utci"),
        "ibutg": extremos(dia, "wbgt"),
    }


COLUNAS_MME = ("UTCI_MME", "T2M_MME", "WBGT_MME")
COLUNAS_MODELO = ("utci", "t2m", "wbgt")


def _sincronizar_mme_com_congelamento(
    mme: pd.DataFrame,
    diag_dia: dict | None,
    data_dia,
    colunas: tuple[str, str, str] = COLUNAS_MME,
) -> None:
    """
    Aplica em `mme` as séries horárias consolidadas de um dia avaliado pelo protocolo
    (com horas passadas congeladas e/ou suavização entre rodadas), garantindo
    consistência entre o nível e as séries horárias/extremos exibidos no painel.
    `colunas` são as colunas de UTCI, temperatura e IBUTG que recebem os valores
    (as da média, ou as do modelo que aciona os gatilhos).
    """
    if not diag_dia or "_horas" not in diag_dia:
        return
    mask_dia = mme["date"] == data_dia
    if not mask_dia.any():
        return
    horas_mme = mme.loc[mask_dia, "time"].dt.hour
    for h, u, t, w in zip(
        diag_dia["_horas"],
        diag_dia["_utci"],
        diag_dia["_t2m"],
        diag_dia["_wbgt"],
    ):
        idx = mask_dia & (horas_mme == int(h))
        if idx.any():
            mme.loc[idx, colunas[0]] = float(u)
            mme.loc[idx, colunas[1]] = float(t)
            mme.loc[idx, colunas[2]] = float(w)


def _sincronizar_mme_com_diagnosticos(
    mme: pd.DataFrame,
    diag_por_data: dict[str, dict],
    dias: list,
    colunas: tuple[str, str, str] = COLUNAS_MME,
) -> None:
    """Sincroniza em `mme` todos os dias futuros e Hoje com a série utilizada no protocolo."""
    for d in dias:
        _sincronizar_mme_com_congelamento(mme, diag_por_data.get(d.isoformat()), d, colunas)


def _ler_data_config(texto: str) -> str | None:
    """Aceita AAAA-MM-DD ou DD/MM/AAAA e devolve a data em AAAA-MM-DD."""
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(texto.strip(), formato).date().isoformat()
        except ValueError:
            continue
    return None


def ler_modelos_por_dia(caminho: Path = CONFIG_MODELOS) -> tuple[str, dict[str, str]]:
    """
    Lê o modelo padrão e os modelos escolhidos por dia em modelo_gatilhos.txt.

    Cada linha útil tem a forma "padrao = MODELO" ou "DATA = MODELO" (DATA em AAAA-MM-DD
    ou DD/MM/AAAA; MODELO ensemble, gfs ou ecmwf). O que vem depois de # é comentário.
    Linhas inválidas são ignoradas com aviso, sem interromper a geração do painel.
    """
    padrao, por_dia = MODELO_PADRAO, {}
    if not caminho.exists():
        print(f"Aviso: {caminho.name} não encontrado; todos os dias usam {NOMES_MODELOS[padrao]}.", file=sys.stderr)
        return padrao, por_dia
    for n, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), start=1):
        linha = linha.split("#", 1)[0].strip()
        if not linha:
            continue
        if "=" not in linha:
            print(f"Aviso: {caminho.name}, linha {n}: falta '='; linha ignorada.", file=sys.stderr)
            continue
        chave, valor = (x.strip() for x in linha.split("=", 1))
        modelo = APELIDOS_MODELOS.get(valor.lower())
        if modelo is None:
            print(
                f"Aviso: {caminho.name}, linha {n}: modelo {valor!r} desconhecido "
                "(use ensemble, gfs ou ecmwf); linha ignorada.",
                file=sys.stderr,
            )
            continue
        if chave.lower() in ("padrao", "padrão"):
            padrao = modelo
            continue
        data_iso = _ler_data_config(chave)
        if data_iso is None:
            print(
                f"Aviso: {caminho.name}, linha {n}: data {chave!r} inválida "
                "(use AAAA-MM-DD ou DD/MM/AAAA); linha ignorada.",
                file=sys.stderr,
            )
            continue
        por_dia[data_iso] = modelo
    return padrao, por_dia


def serie_adotada(
    ec: pd.DataFrame,
    gf: pd.DataFrame,
    mme: pd.DataFrame,
    padrao: str,
    por_dia: dict[str, str],
) -> pd.DataFrame:
    """
    Monta a série horária adotada: em cada dia, UTCI, temperatura e IBUTG do modelo
    escolhido para aquele dia (média ensemble, GFS ou ECMWF). As colunas têm os nomes
    que o protocolo lê (UTCI_MME, T2M_MME, WBGT_MME); a coluna "modelo" registra a escolha.
    """
    modelo = np.array([por_dia.get(d.isoformat(), padrao) for d in mme["date"]])
    out = pd.DataFrame({"time": mme["time"], "date": mme["date"], "modelo": modelo})
    for col_mme, col_mod in zip(COLUNAS_MME, COLUNAS_MODELO):
        out[col_mme] = np.select(
            [modelo == "gfs", modelo == "ecmwf"],
            [gf[col_mod].to_numpy(dtype=float), ec[col_mod].to_numpy(dtype=float)],
            default=mme[col_mme].to_numpy(dtype=float),
        )
    return out


def executar_protocolo_por_modelo(adotada: pd.DataFrame, noites_seguintes: dict[str, float], **opcoes) -> list[dict]:
    """
    Roda protocolo.executar_protocolo_completo sobre a série adotada, trocando a mínima da
    noite seguinte de cada dia pela do modelo escolhido para aquele dia. Sem isso, numa
    troca de modelo entre D e D+1, a madrugada de D+1 viria do modelo de D+1.

    O calor/protocolo.py não foi alterado (o arquivo usa fim de linha CRLF e é editado
    fora do GitHub): a função interna que calcula essa mínima é envolvida só durante a
    chamada e restaurada em seguida.
    """
    original = getattr(protocolo, "_calcular_tmin_noites_seguintes", None)
    if original is None:
        print("Aviso: protocolo sem _calcular_tmin_noites_seguintes; noite seguinte calculada pela série adotada.", file=sys.stderr)
        return protocolo.executar_protocolo_completo(adotada, **opcoes)

    def com_modelo_do_dia(df_ord: pd.DataFrame) -> dict[str, float]:
        tmins = original(df_ord)
        tmins.update(noites_seguintes)
        return tmins

    protocolo._calcular_tmin_noites_seguintes = com_modelo_do_dia
    try:
        return protocolo.executar_protocolo_completo(adotada, **opcoes)
    finally:
        protocolo._calcular_tmin_noites_seguintes = original


def noites_seguintes_por_modelo(
    ec: pd.DataFrame,
    gf: pd.DataFrame,
    mme: pd.DataFrame,
    padrao: str,
    por_dia: dict[str, str],
) -> dict[str, float]:
    """
    Mínima da noite seguinte a cada dia D (21h de D até 06h de D+1), sempre com o modelo
    escolhido para D, mesmo quando D+1 usa outro modelo.
    """
    t2m = {"ensemble": mme["T2M_MME"], "gfs": gf["t2m"], "ecmwf": ec["t2m"]}
    horas = mme["time"].dt.hour
    datas = sorted(set(mme["date"]))
    out: dict[str, float] = {}
    for d in datas:
        prox = d + timedelta(days=1)
        if prox not in datas:
            continue
        janela = ((mme["date"] == d) & (horas >= 21)) | ((mme["date"] == prox) & (horas <= 6))
        vals = t2m[por_dia.get(d.isoformat(), padrao)][janela].to_numpy(dtype=float)
        if np.isfinite(vals).any():
            out[d.isoformat()] = float(np.nanmin(vals))
    return out


def descartar_estado_de_modelo_trocado(
    caminho: Path,
    hoje_iso: str,
    modelo_do_dia: dict[str, str],
) -> list[str]:
    """
    Antes de rodar o protocolo, apaga do estado salvo os dias cujo modelo foi trocado em
    modelo_gatilhos.txt desde a última rodada, para que o gatilho seja reavaliado do zero
    com o modelo escolhido.

    Hoje: sem o registro salvo, o protocolo não congela as horas passadas, não fixa a
    mínima da madrugada e não aplica a trava diária; o dia inteiro (00h a 23h) é
    recalculado com o modelo novo, e o nível pode subir ou descer. Um registro de Hoje sem
    modelo anotado (gravado antes desta regra) também é tratado como troca.
    Dias futuros: zera a histerese, para que o nível do modelo novo valha já nesta rodada.
    Registros futuros sem modelo anotado são mantidos.

    Devolve a lista de datas reavaliadas. A partir da rodada seguinte, as horas passadas
    voltam a ser congeladas, agora com os valores do modelo novo.
    """
    estado = protocolo.carregar_estado_diario(caminho)
    reavaliados: list[str] = []

    salvo_hoje = estado["dias"].get(hoje_iso)
    if salvo_hoje is not None and salvo_hoje.get("modelo") != modelo_do_dia.get(hoje_iso):
        del estado["dias"][hoje_iso]
        reavaliados.append(hoje_iso)

    for data_iso, salvo in list(estado["futuros"].items()):
        anterior = salvo.get("modelo") if isinstance(salvo, dict) else None
        if anterior is not None and anterior != modelo_do_dia.get(data_iso, anterior):
            del estado["futuros"][data_iso]
            reavaliados.append(data_iso)

    if reavaliados:
        protocolo.salvar_estado_diario(caminho, estado, hoje_iso)
    return reavaliados


def anotar_modelo_no_estado(caminho: Path, hoje_iso: str, modelo_do_dia: dict[str, str]) -> None:
    """Depois do protocolo, anota no estado salvo o modelo usado em Hoje e em cada dia futuro."""
    estado = protocolo.carregar_estado_diario(caminho)
    for data_iso, salvo in estado["dias"].items():
        if data_iso == hoje_iso and isinstance(salvo, dict) and data_iso in modelo_do_dia:
            salvo["modelo"] = modelo_do_dia[data_iso]
    for data_iso, salvo in estado["futuros"].items():
        if isinstance(salvo, dict) and data_iso in modelo_do_dia:
            salvo["modelo"] = modelo_do_dia[data_iso]
    protocolo.salvar_estado_diario(caminho, estado, hoje_iso)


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
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    )
    for caminho in candidatas:
        if Path(caminho).exists():
            return ImageFont.truetype(caminho, tamanho)
    return ImageFont.load_default(size=tamanho)


def _quebrar_linhas(
    draw: ImageDraw.ImageDraw,
    texto: str,
    fonte: ImageFont.ImageFont,
    largura_max: int,
    max_linhas: int = 2,
) -> list[str]:
    linhas, atual = [], ""
    for palavra in str(texto).split():
        teste = f"{atual} {palavra}".strip()
        if draw.textlength(teste, font=fonte) <= largura_max or not atual:
            atual = teste
        else:
            linhas.append(atual)
            if len(linhas) >= max_linhas:
                linhas[-1] = linhas[-1].rstrip(".,;:") + "…"
                return linhas
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas[:max_linhas]


def gerar_imagem_compartilhar(
    dia: dict,
    horario: dict,
    agora: datetime,
    destino: Path | None = None,
    eh_hoje: bool = True,
) -> None:
    """Gera imagem PNG (1200x630) com o alerta de um dia específico."""
    LARGURA, ALTURA = 1200, 630
    bg, fg = dia["cor_bg"], dia["cor_fg"]

    img = Image.new("RGBA", (LARGURA, ALTURA), bg)
    draw = ImageDraw.Draw(img)

    f_cab = _carregar_fonte(23, negrito=True)
    f_data = _carregar_fonte(23, negrito=False)
    f_selo = _carregar_fonte(50, negrito=True)
    f_motivo = _carregar_fonte(27, negrito=True)
    f_info = _carregar_fonte(23, negrito=True)
    f_sec = _carregar_fonte(22, negrito=True)
    f_item = _carregar_fonte(20, negrito=False)
    f_rodape = _carregar_fonte(18, negrito=False)

    data_br = datetime.fromisoformat(dia["data"]).strftime("%d/%m/%Y")
    rotulo_dia = "Hoje" if eh_hoje else dia["dia_semana"]
    draw.text((60, 34), "PAINEL DE SENSAÇÃO TÉRMICA DE PORTO ALEGRE", fill=fg, font=f_cab)
    draw.text((1140, 34), f"{rotulo_dia}, {data_br}", fill=fg, font=f_data, anchor="ra")

    selo_txt = f"CALOR NÍVEL {dia['nivel']}"
    larg_selo = draw.textlength(selo_txt, font=f_selo) + 96
    x0_selo = (LARGURA - larg_selo) / 2
    draw.rounded_rectangle([x0_selo, 76, x0_selo + larg_selo, 174], radius=49, fill=fg)
    draw.text((600, 125), selo_txt, fill=bg, font=f_selo, anchor="mm")

    y = 194
    for linha in _quebrar_linhas(draw, dia["motivo"], f_motivo, 1080, max_linhas=2):
        draw.text((600, y), linha, fill=fg, font=f_motivo, anchor="ma")
        y += 34

    utci_atual = hora_atual = None
    if eh_hoje:
        agora_str = agora.strftime("%Y-%m-%dT%H:%M")
        for t_str, val in zip(horario["tempo"], horario["sensacao"]):
            if t_str.startswith(dia["data"]) and t_str <= agora_str and val is not None:
                utci_atual, hora_atual = float(val), t_str[11:16]

    janela = (
        f"{dia['janela_ini']}h às {dia['janela_fim']}h"
        if dia.get("janela_ini") is not None
        else "sem janela crítica ativa"
    )
    utci_max = dia["sensacao"].get("max")
    h_max = dia["sensacao"].get("h_max") or "—"
    max_str = f"{round(utci_max)} °C" if utci_max is not None else "—"

    if utci_atual is not None:
        sens_txt = f"Sensação térmica ({hora_atual}): {round(utci_atual)} °C"
    elif eh_hoje:
        sens_txt = f"Sensação térmica máxima: {max_str}"
    else:
        sens_txt = f"Sensação térmica: previsão para {dia['dia_semana'].lower()}"

    uv_raw = (dia.get("uv") or {}).get("max")
    uv_int = protocolo.apresentar_indice_uv(uv_raw)
    uv_niv = protocolo.nivel_indice_uv(uv_raw)
    uv_txt = (
        f"UV máx.: {uv_int} · {uv_niv['nome']}"
        if uv_int is not None and uv_niv is not None
        else "UV máx.: indisponível nesta atualização"
    )
    max_txt = f"Máxima do dia: {max_str} às {h_max}"
    linhas_info = [f"Horário mais crítico: {janela}", sens_txt, uv_txt, max_txt]

    quadro_topo = y + 10
    altura_quadro = 172
    overlay = Image.new("RGBA", (LARGURA, ALTURA), (0, 0, 0, 0))
    d_over = ImageDraw.Draw(overlay)
    d_over.rounded_rectangle(
        [50, quadro_topo, 1150, quadro_topo + altura_quadro],
        radius=16,
        fill=(255, 255, 255, 118),
    )
    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    for idx_l, texto_l in enumerate(linhas_info):
        cy = quadro_topo + 32 + idx_l * 36
        draw.ellipse([72, cy - 6, 84, cy + 6], fill=fg)
        draw.text((98, cy), texto_l, fill=fg, font=f_info, anchor="lm")

    y = quadro_topo + altura_quadro + 18
    titulo_rec = "O que fazer" if dia["nivel"] > 1 else "Recomendações"
    draw.text((60, y), titulo_rec, fill=fg, font=f_sec)
    y += 30
    for rec in dia.get("publico", [])[:2]:
        for j, linha in enumerate(_quebrar_linhas(draw, f"• {rec}", f_item, 1080, max_linhas=2)):
            txt = linha if j == 0 else f"  {linha}"
            draw.text((60, y), txt, fill=fg, font=f_item)
            y += 26
        y += 3

    draw.text(
        (1140, 608),
        "ciscpoa.github.io/Painel_Sensacao_Termica_POA/",
        fill=fg,
        font=f_rodape,
        anchor="rs",
    )

    caminho = destino or (AQUI / "docs" / "img" / "compartilhar.png")
    caminho.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(caminho, format="PNG", optimize=True)


def gerar_paginas_alerta(dias: list[dict], horario: dict, agora: datetime, versao: str) -> None:
    """Gera PNG + HTML Open Graph individual para cada um dos dias e limpa dias antigos."""
    base_url = "https://ciscpoa.github.io/Painel_Sensacao_Termica_POA"
    dir_img = AQUI / "docs" / "img"
    dir_alerta = AQUI / "docs" / "alerta"
    dir_img.mkdir(parents=True, exist_ok=True)
    dir_alerta.mkdir(parents=True, exist_ok=True)

    for antigo in dir_img.glob("alerta-*.png"):
        antigo.unlink(missing_ok=True)
    for antigo in dir_alerta.glob("*.html"):
        antigo.unlink(missing_ok=True)

    for i, dia in enumerate(dias):
        data_iso = dia["data"]
        data_br = datetime.fromisoformat(data_iso).strftime("%d/%m/%Y")
        eh_hoje = i == 0
        rotulo = "Hoje" if eh_hoje else dia["dia_semana"]

        img_nome = f"alerta-{data_iso}.png"
        gerar_imagem_compartilhar(dia, horario, agora, destino=dir_img / img_nome, eh_hoje=eh_hoje)
        if eh_hoje:
            gerar_imagem_compartilhar(dia, horario, agora, destino=dir_img / "compartilhar.png", eh_hoje=True)

        utci_max = (dia.get("sensacao") or {}).get("max")
        max_desc = f"{round(utci_max)} °C" if utci_max is not None else "indisponível"
        titulo = f"Calor Nível {dia['nivel']} — {rotulo}, {data_br} | Painel de Sensação Térmica de Porto Alegre"
        desc = f"{dia['motivo']} Máxima prevista: {max_desc}."
        url_pagina = f"{base_url}/alerta/{data_iso}.html"
        url_img = f"{base_url}/img/{img_nome}?v={versao}"
        url_destino = f"{base_url}/?dia={data_iso}"

        html_dia = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>{titulo}</title>
<meta property="og:type" content="website">
<meta property="og:title" content="{titulo}">
<meta property="og:description" content="{desc}">
<meta property="og:url" content="{url_pagina}">
<meta property="og:image" content="{url_img}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta http-equiv="refresh" content="0;url={url_destino}">
</head>
<body>
<script>location.replace({json.dumps(url_destino)});</script>
<p>Redirecionando para <a href="{url_destino}">{titulo}</a>...</p>
</body>
</html>
"""
        (dir_alerta / f"{data_iso}.html").write_text(html_dia, encoding="utf-8")
    print(f"Geradas {len(dias)} imagens e páginas Open Graph em docs/alerta/.")


def carimbar_versao(versao: str) -> None:
    """Troca ?v=... nos endereços de app.js, dados/previsao.js, lib/d3.min.js e img/compartilhar.png do index.html."""
    pagina = AQUI / "docs" / "index.html"
    html = pagina.read_text(encoding="utf-8")
    novo, n = re.subn(
        r'((?:app\.js|dados/previsao\.js|lib/d3\.min\.js|img/compartilhar\.png)\?v=)[^"]*"',
        rf'\g<1>{versao}"',
        html,
    )
    pagina.write_text(novo, encoding="utf-8")
    print(f"versão {versao} carimbada em {n} endereços de docs/index.html")


def main() -> None:
    om = previsao.cliente(str(AQUI / ".cache_openmeteo"))
    pontos, centro = previsao.pontos_vizinhanca()
    print(f"Vizinhança: {len(pontos)} pontos num raio de {previsao.RAIO_KM:.0f} km")
    det = previsao.baixar_deterministico(om, pontos)
    print("Calculando índices (UTCI e IBUTG)...")
    ec, gf = previsao.processar_modelo(det["ecmwf"], centro), previsao.processar_modelo(det["gfs"], centro)
    if not ec["time"].equals(gf["time"]):
        raise SystemExit("os horários do ECMWF/IFS e do NOAA/GFS não coincidem")

    mme = pd.DataFrame({"time": ec["time"]})
    for nome, col in [("T2M", "t2m"), ("UTCI", "utci"), ("WBGT", "wbgt")]:
        mme[f"{nome}_MME"] = (ec[col] + gf[col]) / 2.0
    for df in (ec, gf, mme):
        df["date"] = df["time"].dt.date

    agora = datetime.now(ZoneInfo(previsao.FUSO))
    hoje_iso = agora.date().isoformat()
    todos_dias = list(dict.fromkeys(ec["date"]))
    dias = [d for d in todos_dias if d >= agora.date()]

    print("Coletando a previsão diária do PoaClima/Catavento...")
    try:
        clima_poa = poaclima.coletar_previsao(hoje=agora.date())
        poa_por_data = {x["data"]: x for x in clima_poa["dias"]}
        poaclima_ok = True
    except Exception as erro:
        print(f"Aviso: PoaClima indisponível ({erro}); usando consenso Open-Meteo como contingência.", file=sys.stderr)
        clima_poa = {"atualizado_em": None, "coletado_em": agora.isoformat(timespec="minutes"), "dias": []}
        poa_por_data = {}
        poaclima_ok = False

    try:
        cubos = previsao.baixar_ensemble(om, pontos)
        nmep = {k: previsao.nmep_diario(c["cubo"], c["datas"], dias) for k, c in cubos.items()}
        ensemble_ok = True
    except Exception as erro:
        print(f"Aviso: ensemble indisponível ({erro})", file=sys.stderr)
        nmep, ensemble_ok = {"ecmwf": {}, "gfs": {}}, False

    # Executa o protocolo completo com:
    # - avaliação da recuperação noturna pela noite subsequente,
    # - congelamento das horas passadas de Hoje (hora < agora.hour),
    # - trava diária anti-retroatividade em Hoje e histerese para dias futuros.
    modelo_padrao, modelos_por_dia = ler_modelos_por_dia()
    adotada = serie_adotada(ec, gf, mme, modelo_padrao, modelos_por_dia)
    modelo_do_dia = {d.isoformat(): modelos_por_dia.get(d.isoformat(), modelo_padrao) for d in todos_dias}
    print("Modelo de cada dia: " + ", ".join(f"{k[8:10]}/{k[5:7]} {v}" for k, v in modelo_do_dia.items()))
    # Dia com modelo trocado desde a última rodada: o gatilho é reavaliado do zero com o
    # modelo novo (em Hoje, sem congelamento das horas passadas e sem trava diária).
    reavaliados = descartar_estado_de_modelo_trocado(ESTADO_PROTOCOLO, hoje_iso, modelo_do_dia)
    if reavaliados:
        print("Modelo trocado; gatilho reavaliado do zero em: " + ", ".join(f"{k[8:10]}/{k[5:7]}" for k in reavaliados))
    diagnosticos = executar_protocolo_por_modelo(
        adotada,
        noites_seguintes_por_modelo(ec, gf, mme, modelo_padrao, modelos_por_dia),
        hoje_iso=hoje_iso,
        caminho_estado=ESTADO_PROTOCOLO,
        dias_historico=4,
        permitir_upgrade_intradiario=True,
        hora_atual=agora.hour,
        min_horas_futuras_upgrade=2,
        # Suavização entre rodadas (média ponderada 60/25/15 com as 2 rodadas anteriores,
        # time-lagged ensemble) desligada em 14/12/2026 a pedido da equipe; para religar, True.
        suavizar_rodadas=False,
        confirmacoes_rebaixamento_futuros=2,
    )
    anotar_modelo_no_estado(ESTADO_PROTOCOLO, hoje_iso, modelo_do_dia)
    diag_por_data = {x["data"]: x for x in diagnosticos}

    # Sincroniza a série adotada com as séries consolidadas (horas passadas congeladas)
    # usadas no protocolo antes de calcular extremos e séries para o painel.
    _sincronizar_mme_com_diagnosticos(adotada, diag_por_data, dias, COLUNAS_MME)

    # Lê os dias anteriores consolidados a partir do estado persistido.
    estado_salvo = protocolo.carregar_estado_diario(ESTADO_PROTOCOLO)
    anteriores = [
        {"data": k, "nivel": v["nivel"], "gatilho": v["gatilho"]}
        for k, v in sorted((estado_salvo.get("dias") or {}).items())
        if k < hoje_iso
    ]

    saida_dias = []
    for d in dias:
        diag = diag_por_data[d.isoformat()]
        dia_ec, dia_gf, dia_m = ec[ec["date"] == d], gf[gf["date"] == d], adotada[adotada["date"] == d]
        r_ec, r_gf = resumo_modelo(dia_ec, nmep["ecmwf"].get(d)), resumo_modelo(dia_gf, nmep["gfs"].get(d))
        seta, direcao = protocolo.vento_predominante(
            pd.concat([dia_ec["wind_kmh"], dia_gf["wind_kmh"]]),
            pd.concat([dia_ec["wind_dir"], dia_gf["wind_dir"]]),
        )
        nivel = diag["nivel"]
        poa = poa_por_data.get(d.isoformat())
        t_mme = extremos(dia_m, "T2M_MME")

        if poa is not None:
            fonte_tempo = "PoaClima · Catavento"
        else:
            cod = r_gf["codigo"]
            poa = {
                "data": d.isoformat(),
                "temp_min_c": t_mme["min"],
                "temp_max_c": t_mme["max"],
                "chuva_mm": round((r_ec["chuva_mm"] + r_gf["chuva_mm"]) / 2.0, 1),
                "umidade_min_pct": round((r_ec["ur_min"] + r_gf["ur_min"]) / 2.0),
                "umidade_max_pct": round((r_ec["ur_max"] + r_gf["ur_max"]) / 2.0),
                "vento_kmh": round((r_ec["vento_max"] + r_gf["vento_max"]) / 2.0),
                "vento_dir": direcao,
                "clima": r_gf["condicao"],
                "icone": _MAPA_ICONE.get(cod, "nublado"),
                "condicao": r_gf["condicao"],
            }
            fonte_tempo = "ECMWF/IFS + NOAA/GFS (PoaClima indisponível)"

        saida_dias.append({
            "data": d.isoformat(),
            "dia_semana": DIAS_SEMANA[d.weekday()],
            "modelo_gatilho": modelo_do_dia[d.isoformat()],
            "nivel": nivel,
            **{k: protocolo.NIVEIS[nivel][k] for k in ("nome", "cor_fg", "cor_bg", "acao", "publico")},
            "motivo": diag["motivo"],
            "gatilho": diag["gatilho"],
            "travado_de": diag.get("travado_de"),
            "janela": diag["janela"],
            "janela_ini": diag["janela_ini"],
            "janela_fim": diag["janela_fim"],
            "tmin_noite": diag["tmin_noite"],
            "tmin_noite_seguinte": diag.get("tmin_noite_seguinte"),
            "tmin_recuperacao": diag.get("tmin_recuperacao", diag["tmin_noite"]),
            "noite_quente": diag["noite_quente"],
            "noite_fresca": diag["recuperacao_plena"],
            "pico_ibutg": diag["pico_ibutg"],
            "horas_utci_28": diag["horas_n2"],
            "horas_utci_32": diag["horas_32"],
            "horas_utci_34": diag["horas_n3"],
            "horas_utci_38": diag["horas_n4"],
            "horas_utci_46": diag["horas_n5"],
            "horas_utci_48": diag["horas_n5"],
            "horas_utci_28_consec": diag["horas_n2_consec"],
            "horas_utci_32_consec": diag["horas_32_consec"],
            "horas_utci_34_consec": diag["horas_n3_consec"],
            "horas_utci_38_consec": diag["horas_n4_consec"],
            "horas_utci_46_consec": diag["horas_n5_consec"],
            "temp": {"min": poa["temp_min_c"], "h_min": None, "max": poa["temp_max_c"], "h_max": None},
            "temp_openmeteo": t_mme,
            "sensacao": extremos(dia_m, "UTCI_MME"),
            "uv": resumo_uv(dia_gf),
            "clima": poa["clima"],
            "icone": poa["icone"],
            "condicao": poa["condicao"],
            "tempo": fonte_tempo,
            "vento_max": poa["vento_kmh"],
            "vento_dir": poa["vento_dir"],
            "vento_openmeteo": {
                "max": max(r_ec["vento_max"], r_gf["vento_max"]),
                "rajada_max": max(r_ec["rajada_max"], r_gf["rajada_max"]),
                "dir": direcao,
                "seta": seta,
            },
            "poaclima": poa,
            "modelos": {"ecmwf": r_ec, "gfs": r_gf},
        })

    f = (ec["date"] >= agora.date()).to_numpy()
    horario = {
        "tempo": [t.strftime("%Y-%m-%dT%H:%M") for t in ec["time"][f]],
        "temp": adotada["T2M_MME"].to_numpy()[f],
        "sensacao": adotada["UTCI_MME"].to_numpy()[f],
        "sensacao_ecmwf": ec["utci"].to_numpy()[f],
        "sensacao_gfs": gf["utci"].to_numpy()[f],
        "temp_ecmwf": ec["t2m"].to_numpy()[f],
        "temp_gfs": gf["t2m"].to_numpy()[f],
        "chuva_ecmwf": ec["precip_center"].to_numpy()[f],
        "chuva_gfs": gf["precip_center"].to_numpy()[f],
        "umidade": ((ec["rh2m"] + gf["rh2m"]) / 2.0).to_numpy()[f],
        "vento": ((ec["wind_kmh"] + gf["wind_kmh"]) / 2.0).to_numpy()[f],
        "rajadas": ((ec["wind_gust_kmh"] + gf["wind_gust_kmh"]) / 2.0).to_numpy()[f],
        "ibutg": adotada["WBGT_MME"].to_numpy()[f],
        "uv": gf["uv_index"].to_numpy()[f],
        "uv_ceu_limpo": gf["uv_index_clear_sky"].to_numpy()[f],
    }

    dados = limpar({
        "gerado_em": agora.isoformat(timespec="minutes"),
        "local": "Porto Alegre (RS)",
        "centro": [previsao.LAT_CENTRAL, previsao.LON_CENTRAL],
        "raio_km": previsao.RAIO_KM,
        "pontos": len(pontos),
        "ensemble": ensemble_ok,
        "modelo_gatilho_padrao": modelo_padrao,
        "niveis": protocolo.NIVEIS,
        "niveis_uv": protocolo.NIVEIS_UV,
        "fontes": {
            "previsao_diaria": poaclima.FONTE if poaclima_ok else "ECMWF/IFS e NOAA/GFS (contingência)",
            "sensacao_alertas_e_series": "ECMWF/IFS e NOAA/GFS, via Open-Meteo",
            "uv": "NOAA/GFS, via Open-Meteo",
            "gatilhos_protocolo": f"modelo escolhido por dia em {CONFIG_MODELOS.name} (padrão: {NOMES_MODELOS[modelo_padrao]})",
        },
        "poaclima": {
            "url": poaclima.URL_PAINEL,
            "atualizado_em": clima_poa["atualizado_em"],
            "coletado_em": clima_poa["coletado_em"],
            "disponivel": poaclima_ok,
        },
        "uv_fonte": "NOAA/GFS, via Open-Meteo",
        "dias": saida_dias,
        "dias_anteriores": anteriores,
        "horario": {k: list(v) for k, v in horario.items()},
    })
    SAIDA.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
    (SAIDA / "previsao.json").write_text(texto, encoding="utf-8")
    (SAIDA / "previsao.js").write_text(f"window.PREVISAO={texto};\n", encoding="utf-8")

    versao = agora.strftime("%Y%m%d%H%M")
    if dados["dias"]:
        try:
            gerar_paginas_alerta(dados["dias"], dados["horario"], agora, versao)
        except Exception as erro:
            print(f"Aviso: falha ao gerar imagens de compartilhamento ({erro})", file=sys.stderr)

    if os.environ.get("GITHUB_ACTIONS") or "--carimbar" in sys.argv:
        carimbar_versao(versao)

    print(
        f"\nPrevisão gerada em {agora:%d/%m/%Y %H:%M} "
        f"(ensemble: {'sim' if ensemble_ok else 'não'}; modelo padrão dos gatilhos: {NOMES_MODELOS[modelo_padrao]})."
    )


if __name__ == "__main__":
    main()
