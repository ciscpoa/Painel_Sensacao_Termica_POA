# -*- coding: utf-8 -*-
"""Mensagem interna de calor para as equipes de saúde que trabalham na rua (hoje + 2 dias).

É um envio interno: a mensagem não é publicada no site. gerar_mensagem.py grava o PDF (A4,
com senha opcional) e o texto do WhatsApp em saida/mensagem/, pasta fora do git.

Lê o arquivo docs/dados/previsao.json gerado por gerar_painel.py e monta uma tabela com:
  - o nível de calor do protocolo (Calor Nível 1 a 5) de cada dia;
  - a sensação térmica (UTCI) mínima e máxima do dia, com os horários;
  - as horas e os períodos de estresse por calor (UTCI ≥ 28 °C), por faixa;
  - as orientações para o trabalho externo de acordo com o nível de calor do dia.

Todos os números vêm do mesmo arquivo do painel (média ECMWF + GFS), então a mensagem
mostra exatamente o que o painel mostra. Nenhum dado é baixado aqui.

As orientações seguem a ação que o Protocolo de Calor de Porto Alegre indica para cada nível
(Normalidade, Atenção, Alerta, Perigo, Emergência), aplicada às equipes de saúde que trabalham
na rua, com o horário crítico de cada dia calculado pelo protocolo. A hidratação de um copo a
cada 15 a 20 minutos segue a recomendação do NIOSH para atividade moderada no calor. Os textos
ficam nos dicionários abaixo para a equipe revisar sem mexer no código.
"""
from __future__ import annotations

import html
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

URL_PAINEL = "https://ciscpoa.github.io/Painel_Sensacao_Termica_POA/"
URL_MENSAGEM = URL_PAINEL + "mensagem/"
FONTE_ORIENTACOES = "Protocolo de Calor de Porto Alegre (Temporada 2026/2027)"

DIAS_CURTOS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]

# Nome curto de cada nível, para caber na tabela do WhatsApp (largura fixa).
NOME_CURTO_NIVEL = {1: "Normal", 2: "Atenção", 3: "Alerta", 4: "Perigo", 5: "Emerg."}
EMOJI_NIVEL = {1: "🟢", 2: "🟡", 3: "🟠", 4: "🔴", 5: "🟣"}

# Cor forte de cada nível (barra lateral das orientações no PDF).
COR_NIVEL = {1: "#16a34a", 2: "#ca8a04", 3: "#ea580c", 4: "#dc2626", 5: "#7e22ce"}

# Faixas de estresse da UTCI usadas no painel (docs/app.js, FAIXAS) e na NT 01/26.
# (chave, de, até, nome, cor de fundo, cor do texto, emoji)
FAIXA_SEM = ("sem", 11.0, 28.0, "Sem estresse por calor", "#74c476", "#111111", "🟢")
FAIXAS_CALOR = [
    ("moderado", 28.0, 34.0, "Estresse moderado", "#facc15", "#111111", "🟡"),
    ("forte", 34.0, 38.0, "Estresse forte", "#ea580c", "#ffffff", "🟠"),
    ("muito_forte", 38.0, 46.0, "Estresse muito forte", "#dc2626", "#ffffff", "🔴"),
    ("extremo", 46.0, 999.0, "Estresse extremo", "#6b21a8", "#ffffff", "🟣"),
]
LIMIAR_CALOR = 28.0

# Orientações para o trabalho externo (ACS, ACE, equipes de vigilância, Consultório na Rua
# e demais profissionais em campo), por nível de calor do protocolo. A primeira linha de cada
# nível traduz a "ação" do protocolo (calor/protocolo.py, NIVEIS) para o trabalho na rua.
ORIENTACOES_NIVEL = {
    1: [
        "Atividades externas na rotina normal.",
        "Leve garrafa de água e use protetor solar e boné ou chapéu.",
    ],
    2: [
        "Beba um copo de água a cada 15 a 20 minutos em campo, mesmo sem sede.",
        "Use os EPIs (boné ou chapéu, protetor solar, roupa leve e clara) e faça pausas na sombra.",
        "Nas visitas, dê atenção a idosos, crianças pequenas e pessoas com doenças crônicas e oriente a hidratação.",
    ],
    3: [
        "Evite atividades ao sol das 10h às 16h; faça as visitas no início da manhã e no fim da tarde.",
        "Em campo, a cada 45 minutos de trabalho, faça 15 minutos de pausa na sombra.",
        "Beba um copo de água a cada 15 a 20 minutos e use os EPIs.",
        "Faça busca ativa dos usuários mais vulneráveis do território, por visita ou telefone.",
    ],
    4: [
        "Trabalho externo pesado suspenso; mantenha só as visitas prioritárias, fora do horário crítico.",
        "Prefira o contato por telefone com os usuários vulneráveis.",
        "Oriente e encaminhe idosos, pessoas em situação de rua e outros vulneráveis para abrigos ou locais climatizados.",
        "Em campo, faça pausas frequentes na sombra ou em local climatizado e tenha água sempre à mão.",
    ],
    5: [
        "Atividades externas suspensas (interdição geral).",
        "Siga as orientações da SMS, em alerta máximo, e da Defesa Civil.",
        "Em campo, só as ações de resposta definidas pela SMS, em dupla e com água.",
    ],
}

# Ação resumida de cada nível no protocolo (usada se o previsao.json não trouxer "niveis").
ACAO_NIVEL = {
    1: "Atividades físicas e trabalhos livres",
    2: "Hidratação e vigilância aos idosos",
    3: "Pausas 45/15; evitar sol 10h-16h",
    4: "Interdição trab. pesado; abrigos",
    5: "Interdição geral; alerta máximo SMS",
}

SINAIS_ALERTA = (
    "Tontura, dor de cabeça, náusea, cãibras, fraqueza, confusão mental ou pele muito quente. "
    "Pare a atividade, vá para a sombra, afrouxe a roupa, molhe o corpo e beba água se estiver "
    "consciente. Desmaio, confusão ou convulsão: SAMU 192."
)

NOMES_UV = [(0, 2, "baixo"), (3, 5, "moderado"), (6, 7, "alto"), (8, 10, "muito alto"), (11, 99, "extremo")]


# --------------------------------------------------------------------------------------
# Cálculos
# --------------------------------------------------------------------------------------

def arredondar(valor: float | None) -> int | None:
    """Arredonda como o painel (meio para cima), sem o arredondamento bancário do Python."""
    if valor is None or not math.isfinite(float(valor)):
        return None
    return int(math.floor(float(valor) + 0.5))


def faixa_da_utci(valor: float | None) -> tuple:
    """Faixa de estresse por calor de um valor de UTCI (abaixo de 28 °C: sem estresse por calor)."""
    if valor is None or not math.isfinite(float(valor)) or valor < LIMIAR_CALOR:
        return FAIXA_SEM
    for faixa in FAIXAS_CALOR:
        if faixa[1] <= valor < faixa[2]:
            return faixa
    return FAIXAS_CALOR[-1]


def _segmentos(horas: list[int], dentro: list[bool]) -> list[tuple[int, int]]:
    """Agrupa horas consecutivas em que `dentro` é verdadeiro: [(início, fim), ...]."""
    grupos: list[tuple[int, int]] = []
    inicio = fim = None
    for hora, ok in zip(horas, dentro):
        if ok and inicio is None:
            inicio = fim = hora
        elif ok and hora == fim + 1:
            fim = hora
        elif ok:
            grupos.append((inicio, fim))
            inicio = fim = hora
        else:
            if inicio is not None:
                grupos.append((inicio, fim))
            inicio = fim = None
    if inicio is not None:
        grupos.append((inicio, fim))
    return grupos


def texto_periodo(inicio: int, fim: int) -> str:
    """Mesmo formato do painel: '10h às 14h' ou '13h' (hora única)."""
    return f"{inicio:02d}h" if inicio == fim else f"{inicio:02d}h às {fim:02d}h"


def texto_periodos(grupos: list[tuple[int, int]]) -> str:
    partes = [texto_periodo(a, b) for a, b in grupos]
    if len(partes) <= 1:
        return "".join(partes)
    return ", ".join(partes[:-1]) + " e " + partes[-1]


def horas_do_dia(horario: dict, data_iso: str) -> tuple[list[int], list[float]]:
    """Horas e UTCI (média do ensemble) do dia, a partir da série horária do painel."""
    horas, valores = [], []
    for tempo, valor in zip(horario.get("tempo", []), horario.get("sensacao", [])):
        if str(tempo).startswith(data_iso) and valor is not None and math.isfinite(float(valor)):
            horas.append(int(str(tempo)[11:13]))
            valores.append(float(valor))
    return horas, valores


def nome_uv(valor: float | None) -> str | None:
    v = arredondar(valor)
    if v is None:
        return None
    return next(nome for a, b, nome in NOMES_UV if a <= v <= b)


def rotulo_dia(data_iso: str, hoje: date) -> str:
    d = date.fromisoformat(data_iso)
    if d == hoje:
        return "Hoje"
    if d == hoje + timedelta(days=1):
        return "Amanhã"
    return ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"][d.weekday()]


def resumir_dia(dia: dict, horario: dict, hoje: date) -> dict[str, Any]:
    """Junta, para um dia, tudo o que a mensagem mostra."""
    data_iso = dia["data"]
    d = date.fromisoformat(data_iso)
    horas, utci = horas_do_dia(horario, data_iso)

    por_faixa = []
    for chave, de, ate, nome, cor, fg, emoji in FAIXAS_CALOR:
        grupos = _segmentos(horas, [de <= v < ate for v in utci])
        if grupos:
            por_faixa.append({
                "chave": chave, "nome": nome, "de": de, "ate": ate, "cor": cor, "fg": fg, "emoji": emoji,
                "horas": sum(b - a + 1 for a, b in grupos),
                "periodos": [list(g) for g in grupos],
                "texto": texto_periodos(grupos),
            })
    grupos_calor = _segmentos(horas, [v >= LIMIAR_CALOR for v in utci])
    horas_calor = sum(b - a + 1 for a, b in grupos_calor)

    sens = dia.get("sensacao") or {}
    utci_max = sens.get("max")
    faixa_max = faixa_da_utci(max(utci) if utci else utci_max)
    uv = dia.get("uv") or {}

    return {
        "data": data_iso,
        "data_br": d.strftime("%d/%m/%Y"),
        "ddmm": d.strftime("%d/%m"),
        "dia_curto": DIAS_CURTOS[d.weekday()],
        "rotulo": rotulo_dia(data_iso, hoje),
        "nivel": int(dia["nivel"]),
        "nivel_nome": dia.get("nome", ""),
        "nivel_curto": NOME_CURTO_NIVEL.get(int(dia["nivel"]), dia.get("nome", "")),
        "nivel_cor_bg": dia.get("cor_bg", "#ffffff"),
        "nivel_cor_fg": dia.get("cor_fg", "#111111"),
        "nivel_emoji": EMOJI_NIVEL.get(int(dia["nivel"]), "⚪"),
        "motivo": dia.get("motivo", ""),
        "janela_critica": dia.get("janela") if int(dia["nivel"]) > 1 else None,
        "sensacao_min": arredondar(sens.get("min")),
        "h_min": sens.get("h_min"),
        "sensacao_max": arredondar(utci_max),
        "h_max": sens.get("h_max"),
        "horas_previstas": len(horas),
        "horas_calor": horas_calor,
        "periodos_calor": [list(g) for g in grupos_calor],
        "texto_calor": texto_periodos(grupos_calor),
        "faixas": por_faixa,
        "faixa_max": {"chave": faixa_max[0], "nome": faixa_max[3], "cor": faixa_max[4],
                      "fg": faixa_max[5], "emoji": faixa_max[6]},
        "uv_max": arredondar(uv.get("max")),
        "uv_nome": nome_uv(uv.get("max")),
        "h_uv_max": uv.get("h_max"),
    }


def selecionar_dias(previsao: dict, hoje: date, quantidade: int = 3) -> list[dict]:
    """Hoje e os dias seguintes disponíveis na previsão do painel."""
    dias = sorted(previsao.get("dias", []), key=lambda d: d["data"])
    futuros = [d for d in dias if d["data"] >= hoje.isoformat()]
    if not futuros:
        raise ValueError(f"A previsão não tem o dia {hoje.isoformat()} nem dias seguintes.")
    return futuros[:quantidade]


def montar_resumo(previsao: dict, hoje: date, quantidade: int = 3) -> dict[str, Any]:
    horario = previsao.get("horario") or {}
    dias = [resumir_dia(d, horario, hoje) for d in selecionar_dias(previsao, hoje, quantidade)]

    # Orientações por nível de calor do protocolo, do mais grave para o mais leve. Cada grupo
    # traz a ação do protocolo e o horário crítico de cada dia (níveis 2 a 5).
    niveis = previsao.get("niveis") or {}
    grupos = []
    for nivel in (5, 4, 3, 2, 1):
        membros = [d for d in dias if d["nivel"] == nivel]
        if not membros:
            continue
        info = niveis.get(str(nivel)) or niveis.get(nivel) or {}
        grupos.append({
            "nivel": nivel,
            "nome": f"Calor Nível {nivel}, {info.get('nome') or membros[0]['nivel_nome']}",
            "acao": info.get("acao") or ACAO_NIVEL[nivel],
            "cor": membros[0]["nivel_cor_fg"], "cor_bg": membros[0]["nivel_cor_bg"],
            "emoji": EMOJI_NIVEL[nivel],
            "dias": [d["data"] for d in membros],
            "rotulos": [d["rotulo"] for d in membros],
            "horarios": [{"data": d["data"], "rotulo": d["rotulo"], "texto": d["janela_critica"]}
                         for d in membros if d["janela_critica"]],
            "orientacoes": ORIENTACOES_NIVEL[nivel],
        })

    return {
        "titulo": "Calor e trabalho na rua",
        "local": previsao.get("local", "Porto Alegre (RS)"),
        "gerado_em": previsao.get("gerado_em"),
        "hoje": hoje.isoformat(),
        "fonte_previsao": (previsao.get("fontes") or {}).get(
            "sensacao_alertas_e_series", "ECMWF/IFS e NOAA/GFS, via Open-Meteo"),
        "fonte_orientacoes": FONTE_ORIENTACOES,
        "url_painel": URL_PAINEL,
        "url_mensagem": URL_MENSAGEM,
        "dias": dias,
        "orientacoes": grupos,
        "sinais_alerta": SINAIS_ALERTA,
    }


def _hora_gerado(resumo: dict) -> str:
    try:
        return datetime.fromisoformat(resumo["gerado_em"]).strftime("%d/%m/%Y às %H:%M")
    except (TypeError, ValueError, KeyError):
        return str(resumo.get("gerado_em") or "")


def _grau(valor: int | None) -> str:
    return "n/d" if valor is None else f"{valor}°"


def _hora(valor: str | None) -> str:
    """'11:00' vira '11h'; '11:30' vira '11h30'."""
    if not valor:
        return "n/d"
    hh, _, mm = str(valor).partition(":")
    return f"{hh}h" if mm in ("", "00") else f"{hh}h{mm}"


def _titulo_dia(d: dict) -> str:
    if d["rotulo"] in ("Hoje", "Amanhã"):
        return f"{d['rotulo']} ({d['dia_curto'].lower()} {d['ddmm']})"
    return f"{d['rotulo']}, {d['ddmm']}"


def _juntar(rotulos: list[str]) -> str:
    return rotulos[0] if len(rotulos) == 1 else ", ".join(rotulos[:-1]) + " e " + rotulos[-1]


# --------------------------------------------------------------------------------------
# Formatos de saída
# --------------------------------------------------------------------------------------

def texto_whatsapp(resumo: dict) -> str:
    """Texto pronto para colar no WhatsApp: a tabela vai em bloco ``` (fonte de largura fixa)."""
    dias = resumo["dias"]
    linhas = [
        "*🌡️ CALOR E TRABALHO NA RUA · PORTO ALEGRE*",
        f"_Sensação térmica (UTCI) prevista para {dias[0]['ddmm']} a {dias[-1]['ddmm']}. "
        f"Previsão de {_hora_gerado(resumo)}._",
        "",
        "```",
        f"{'DIA':<6} {'NÍVEL':<10} {'MÍN':>4} {'MÁX':>4} {'HORAS':>5}",
    ]
    for d in dias:
        nivel = f"N{d['nivel']} {d['nivel_curto']}"
        linhas.append(
            f"{d['dia_curto'] + ' ' + d['ddmm'][:2]:<6} {nivel:<10} "
            f"{_grau(d['sensacao_min']):>4} {_grau(d['sensacao_max']):>4} {str(d['horas_calor']) + 'h':>5}"
        )
    linhas += [
        "```",
        "_MÍN e MÁX: sensação térmica do dia. HORAS: horas com estresse por calor (sensação de 28 °C ou mais)._",
        "",
    ]

    for d in dias:
        linhas.append(f"{d['nivel_emoji']} *{_titulo_dia(d)} · Calor Nível {d['nivel']}, {d['nivel_nome']}*")
        linhas.append(
            f"Sensação mínima de {_grau(d['sensacao_min'])}C às {_hora(d['h_min'])} "
            f"e máxima de {_grau(d['sensacao_max'])}C às {_hora(d['h_max'])}."
        )
        if d["horas_calor"]:
            faixas = "; ".join(f"{f['emoji']} {f['nome'].lower()} {f['texto']}" for f in d["faixas"])
            linhas.append(f"Estresse por calor por {d['horas_calor']} h. {faixas}.")
        else:
            linhas.append("Sem horas de estresse por calor.")
        if d["uv_max"] is not None and d["uv_max"] >= 6:
            linhas.append(f"UV máximo {d['uv_max']} ({d['uv_nome']}) às {_hora(d['h_uv_max'])}.")
        linhas.append("")

    linhas.append("*👷 ORIENTAÇÕES PARA AS EQUIPES DE CAMPO*")
    for g in resumo["orientacoes"]:
        linhas.append(f"{g['emoji']} *{g['nome']}* · {_juntar(g['rotulos'])}")
        linhas.append(f"_{g['acao']}_")
        if g["horarios"]:
            linhas.append("Horário crítico: " + "; ".join(f"{h['rotulo']} {h['texto']}" for h in g["horarios"]) + ".")
        linhas += [f"• {o}" for o in g["orientacoes"]]
        linhas.append("")

    linhas += [
        "*⚠️ Sinais de alerta no calor*",
        resumo["sinais_alerta"],
        "",
        f"_Orientações conforme o nível do {resumo['fonte_orientacoes']}. Previsão {resumo['fonte_previsao']}._",
        f"Painel: {resumo['url_painel']}",
    ]
    return "\n".join(linhas).strip() + "\n"


def texto_markdown(resumo: dict) -> str:
    """Versão em Markdown (Teams, e-mail, GitHub)."""
    dias = resumo["dias"]
    linhas = [
        f"## {resumo['titulo']} · Porto Alegre",
        "",
        f"Sensação térmica (UTCI) prevista. Previsão de {_hora_gerado(resumo)}.",
        "",
        "| Dia | Nível de calor | Sensação mín. | Sensação máx. | Horas de estresse por calor | Períodos por faixa |",
        "|---|---|---:|---:|---:|---|",
    ]
    for d in dias:
        faixas = "<br>".join(f"{f['nome']}: {f['texto']} ({f['horas']} h)" for f in d["faixas"]) or "Nenhum"
        linhas.append(
            f"| {d['rotulo']}, {d['ddmm']} | Nível {d['nivel']} · {d['nivel_nome']} | "
            f"{_grau(d['sensacao_min'])}C às {_hora(d['h_min'])} | {_grau(d['sensacao_max'])}C às {_hora(d['h_max'])} | "
            f"{d['horas_calor']} h | {faixas} |"
        )
    linhas += ["", "### Orientações para as equipes de campo", ""]
    for g in resumo["orientacoes"]:
        linhas.append(f"**{g['nome']}** · {_juntar(g['rotulos'])} · _{g['acao']}_")
        if g["horarios"]:
            linhas.append("")
            linhas.append("Horário crítico: " + "; ".join(f"{h['rotulo']} {h['texto']}" for h in g["horarios"]) + ".")
        linhas.append("")
        linhas += [f"- {o}" for o in g["orientacoes"]]
        linhas.append("")
    linhas += [
        "**Sinais de alerta no calor.** " + resumo["sinais_alerta"],
        "",
        f"Orientações conforme o nível do {resumo['fonte_orientacoes']}. Previsão {resumo['fonte_previsao']}. "
        f"Painel: {resumo['url_painel']}",
    ]
    return "\n".join(linhas) + "\n"


def pagina_html(resumo: dict, texto_zap: str) -> str:
    """Página autônoma com estilos inline (pode ser copiada para um e-mail)."""
    e = html.escape
    dias = resumo["dias"]
    celula = "padding:10px 12px;border-bottom:1px solid #e5e7eb;vertical-align:top;text-align:left"
    cab = "padding:10px 12px;background:#0f3b4c;color:#fff;text-align:left;font-weight:700"
    linhas = []
    for d in dias:
        faixas = "".join(
            f'<div style="margin:2px 0"><span style="display:inline-block;width:10px;height:10px;border-radius:50%;'
            f'background:{f["cor"]};margin-right:6px"></span>{e(f["nome"])}: <b>{e(f["texto"])}</b> ({f["horas"]} h)</div>'
            for f in d["faixas"]) or '<div style="color:#4b5563">Nenhuma hora</div>'
        linhas.append(
            f'<tr><td style="{celula}"><b>{e(d["rotulo"])}</b><br><span style="color:#4b5563">{e(d["dia_curto"])} {e(d["ddmm"])}</span></td>'
            f'<td style="{celula}"><span style="display:inline-block;padding:4px 10px;border-radius:999px;font-weight:700;'
            f'background:{d["nivel_cor_bg"]};color:{d["nivel_cor_fg"]}">Nível {d["nivel"]} · {e(d["nivel_nome"])}</span></td>'
            f'<td style="{celula}">{_grau(d["sensacao_min"])}C<br><span style="color:#4b5563">às {e(_hora(d["h_min"]))}</span></td>'
            f'<td style="{celula}"><b>{_grau(d["sensacao_max"])}C</b><br><span style="color:#4b5563">às {e(_hora(d["h_max"]))}</span></td>'
            f'<td style="{celula}"><b>{d["horas_calor"]} h</b>{faixas}</td></tr>'
        )
    blocos = []
    for g in resumo["orientacoes"]:
        horarios = (f'<p style="margin:4px 0">Horário crítico: <b>'
                    + e("; ".join(f"{h['rotulo']} {h['texto']}" for h in g["horarios"])) + "</b></p>") if g["horarios"] else ""
        cabeca = f"{g['nome']} · {_juntar(g['rotulos'])}"
        itens = "".join(f"<li>{e(o)}</li>" for o in g["orientacoes"])
        blocos.append(
            f'<div style="border-left:6px solid {g["cor"]};padding:8px 14px;margin:12px 0;background:#f9fafb">'
            f'<p style="margin:0;font-weight:700">{e(cabeca)}</p><p style="margin:2px 0;font-style:italic;color:#4b5563">{e(g["acao"])}</p>'
            f'{horarios}<ul style="margin:6px 0 0;padding-left:20px">{itens}</ul></div>'
        )
    zap_js = json.dumps(texto_zap, ensure_ascii=False)
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Calor e trabalho na rua · Porto Alegre</title>
<meta name="robots" content="noindex">
</head>
<body style="margin:0;background:#f3f6f8;font-family:'Public Sans',Arial,Helvetica,sans-serif;color:#111827">
<div style="max-width:960px;margin:0 auto;padding:24px 16px">
<div style="background:#fff;border-radius:16px;padding:24px;box-shadow:0 1px 3px rgba(0,0,0,.08)">
<h1 style="margin:0 0 4px;font-size:24px;color:#0f3b4c">Calor e trabalho na rua · Porto Alegre</h1>
<p style="margin:0 0 16px;color:#4b5563">Sensação térmica (UTCI) prevista de {e(dias[0]["data_br"])} a {e(dias[-1]["data_br"])}. Previsão de {e(_hora_gerado(resumo))}.</p>
<div style="overflow-x:auto">
<table style="border-collapse:collapse;width:100%;font-size:15px">
<thead><tr><th style="{cab}">Dia</th><th style="{cab}">Nível de calor</th><th style="{cab}">Sensação mín.</th><th style="{cab}">Sensação máx.</th><th style="{cab}">Horas de estresse por calor</th></tr></thead>
<tbody>{"".join(linhas)}</tbody>
</table>
</div>
<p style="font-size:13px;color:#4b5563;margin:8px 0 0">Horas de estresse por calor: horas do dia com sensação térmica de 28 °C ou mais, por faixa da UTCI.</p>
<h2 style="font-size:19px;margin:24px 0 4px;color:#0f3b4c">Orientações para as equipes de campo</h2>
{"".join(blocos)}
<div style="border:1px solid #fecaca;background:#fef2f2;border-radius:12px;padding:12px 14px;margin-top:16px">
<p style="margin:0;font-weight:700;color:#b91c1c">Sinais de alerta no calor</p>
<p style="margin:4px 0 0">{e(resumo["sinais_alerta"])}</p>
</div>
<p style="font-size:13px;color:#4b5563;margin-top:16px">Orientações conforme o nível do {e(resumo["fonte_orientacoes"])}. Previsão {e(resumo["fonte_previsao"])}. <a href="{e(resumo["url_painel"])}">Painel de sensação térmica</a>.</p>
<p style="margin-top:16px"><button id="copiar" type="button" style="font:inherit;font-weight:700;padding:10px 16px;border-radius:10px;border:0;background:#0f3b4c;color:#fff;cursor:pointer">Copiar texto para o WhatsApp</button>
<a href="whatsapp.txt" style="margin-left:12px">texto</a> · <a href="mensagem.png">imagem</a> · <a href="mensagem.md">Markdown</a></p>
</div>
</div>
<script>
(function () {{
  var texto = {zap_js};
  var botao = document.getElementById("copiar");
  botao.addEventListener("click", function () {{
    var ok = function () {{ botao.textContent = "Texto copiado"; setTimeout(function () {{ botao.textContent = "Copiar texto para o WhatsApp"; }}, 2500); }};
    if (navigator.clipboard && navigator.clipboard.writeText) {{ navigator.clipboard.writeText(texto).then(ok, function () {{}}); }}
  }});
}})();
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------------------
# Imagem (para grupos de WhatsApp, onde tabelas em texto ficam estreitas)
# --------------------------------------------------------------------------------------

def _fonte(tamanho: int, negrito: bool = False):
    from PIL import ImageFont
    candidatos = (
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
         "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
        if negrito else
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "C:/Windows/Fonts/arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"]
    )
    for caminho in candidatos:
        if Path(caminho).exists():
            return ImageFont.truetype(caminho, tamanho)
    return ImageFont.load_default(size=tamanho)


def _quebrar(draw, texto: str, fonte, largura: int) -> list[str]:
    linhas, atual = [], ""
    for palavra in texto.split():
        teste = f"{atual} {palavra}".strip()
        if draw.textlength(teste, font=fonte) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas


def _hex(cor: str) -> tuple[int, int, int]:
    cor = cor.lstrip("#")
    return tuple(int(cor[i:i + 2], 16) for i in (0, 2, 4))


def gerar_imagem(resumo: dict, destino: Path, largura: int = 1080) -> Path:
    """Desenha a tabela e as orientações num PNG de 1080 px de largura."""
    from PIL import Image, ImageDraw

    M = 48
    util = largura - 2 * M
    escuro, cinza, linha_cor = _hex("#0f3b4c"), _hex("#4b5563"), _hex("#e5e7eb")
    f_tit, f_sub = _fonte(38, True), _fonte(22)
    f_cab, f_cel, f_cel_b = _fonte(21, True), _fonte(22), _fonte(24, True)
    f_pequena, f_sec, f_item = _fonte(19), _fonte(27, True), _fonte(22)
    f_pilula = _fonte(20, True)

    # Colunas: dia, nível, mínima, máxima, horas de estresse
    col = [M, M + 140, M + 440, M + 550, M + 660]
    larg_horas = largura - M - col[4]

    rascunho = ImageDraw.Draw(Image.new("RGB", (largura, 10)))

    def linhas_faixas(d) -> list[tuple[dict, list[str]]]:
        return [(f, _quebrar(rascunho, f"{f['nome'].replace('Estresse ', '')}: {f['texto']}", f_pequena, larg_horas - 50))
                for f in d["faixas"]]

    def altura_dia(d) -> int:
        n = max(1, sum(len(partes) for _, partes in linhas_faixas(d)))
        return max(96, 52 + 30 * n)

    def blocos_orientacao():
        blocos = []
        for g in resumo["orientacoes"]:
            itens = []
            cabeca = f"{g['nome']} · {_juntar(g['rotulos'])}"
            titulo = _quebrar(rascunho, cabeca, f_cel_b, util - 30)
            horarios = _quebrar(rascunho, g["acao"], f_item, util - 30)
            if g["horarios"]:
                horarios += _quebrar(rascunho, "Horário crítico: " + "; ".join(
                    f"{h['rotulo']} {h['texto']}" for h in g["horarios"]) + ".", f_item, util - 30)
            for o in g["orientacoes"]:
                itens.append(_quebrar(rascunho, o, f_item, util - 60))
            altura = 14 + 32 * len(titulo) + 30 * len(horarios) + sum(30 * len(i) + 6 for i in itens) + 10
            blocos.append((g, titulo, horarios, itens, altura))
        return blocos

    blocos = blocos_orientacao()
    sinais = _quebrar(rascunho, resumo["sinais_alerta"], f_item, util - 30)
    rodape = _quebrar(rascunho, f"Orientações conforme o nível do {resumo['fonte_orientacoes']}. Previsão {resumo['fonte_previsao']}. "
                                f"Painel: {resumo['url_painel']}", f_pequena, util)

    altura = (M + 50 + 64 + 52 + sum(altura_dia(d) for d in resumo["dias"]) + 56 + 56
              + sum(b[4] + 14 for b in blocos) + 20 + 50 + 30 * len(sinais) + 30 + 26 * len(rodape) + M)
    img = Image.new("RGB", (largura, altura), "white")
    draw = ImageDraw.Draw(img)

    y = M
    draw.text((M, y), "CALOR E TRABALHO NA RUA · PORTO ALEGRE", fill=escuro, font=f_tit)
    y += 50
    dias = resumo["dias"]
    draw.text((M, y), f"Sensação térmica (UTCI) prevista de {dias[0]['ddmm']} a {dias[-1]['ddmm']}. "
                      f"Previsão de {_hora_gerado(resumo)}.", fill=cinza, font=f_sub)
    y += 64

    # Cabeçalho da tabela
    draw.rectangle([M, y, largura - M, y + 52], fill=escuro)
    for x, t in zip(col, ["Dia", "Nível de calor", "Mín.", "Máx.", "Horas de estresse"]):
        draw.text((x + 12, y + 26), t, fill="white", font=f_cab, anchor="lm")
    y += 52

    for d in dias:
        h = altura_dia(d)
        draw.line([M, y + h, largura - M, y + h], fill=linha_cor, width=2)
        draw.text((col[0] + 12, y + 18), d["rotulo"], fill=_hex("#111827"), font=f_cel_b)
        draw.text((col[0] + 12, y + 52), f"{d['dia_curto']} {d['ddmm']}", fill=cinza, font=f_cel)
        # Pílula do nível
        txt = f"Nível {d['nivel']} · {d['nivel_nome']}"
        lp = draw.textlength(txt, font=f_pilula) + 28
        draw.rounded_rectangle([col[1] + 8, y + 16, col[1] + 8 + lp, y + 52], radius=18, fill=_hex(d["nivel_cor_bg"]))
        draw.text((col[1] + 22, y + 34), txt, fill=_hex(d["nivel_cor_fg"]), font=f_pilula, anchor="lm")
        draw.text((col[2] + 12, y + 18), f"{_grau(d['sensacao_min'])}C", fill=_hex("#111827"), font=f_cel_b)
        draw.text((col[2] + 12, y + 52), f"às {_hora(d['h_min'])}", fill=cinza, font=f_pequena)
        draw.text((col[3] + 12, y + 18), f"{_grau(d['sensacao_max'])}C", fill=_hex("#111827"), font=f_cel_b)
        draw.text((col[3] + 12, y + 52), f"às {_hora(d['h_max'])}", fill=cinza, font=f_pequena)
        draw.text((col[4] + 12, y + 18), f"{d['horas_calor']} h", fill=_hex("#111827"), font=f_cel_b)
        yy = y + 52
        if not d["faixas"]:
            draw.text((col[4] + 12, yy), "Nenhuma hora", fill=cinza, font=f_pequena)
        for f, partes in linhas_faixas(d):
            draw.ellipse([col[4] + 12, yy + 4, col[4] + 26, yy + 18], fill=_hex(f["cor"]))
            for linha in partes:
                draw.text((col[4] + 34, yy), linha, fill=_hex("#111827"), font=f_pequena)
                yy += 30
        y += h

    y += 14
    draw.text((M, y), "Horas de estresse por calor: sensação térmica de 28 °C ou mais.", fill=cinza, font=f_pequena)
    y += 42
    draw.text((M, y), "Orientações para as equipes de campo", fill=escuro, font=f_sec)
    y += 56

    for g, titulo, horarios, itens, h in blocos:
        draw.rectangle([M, y, largura - M, y + h], fill=_hex("#f9fafb"))
        draw.rectangle([M, y, M + 10, y + h], fill=_hex(g["cor"]))
        yy = y + 14
        for t in titulo:
            draw.text((M + 28, yy), t, fill=_hex("#111827"), font=f_cel_b)
            yy += 32
        for t in horarios:
            draw.text((M + 28, yy), t, fill=cinza, font=f_item)
            yy += 30
        for partes in itens:
            draw.ellipse([M + 32, yy + 10, M + 42, yy + 20], fill=escuro)
            for t in partes:
                draw.text((M + 56, yy), t, fill=_hex("#111827"), font=f_item)
                yy += 30
            yy += 6
        y += h + 14

    y += 20
    caixa_h = 50 + 30 * len(sinais)
    draw.rounded_rectangle([M, y, largura - M, y + caixa_h], radius=14, fill=_hex("#fef2f2"), outline=_hex("#fecaca"), width=2)
    draw.text((M + 18, y + 12), "Sinais de alerta no calor", fill=_hex("#b91c1c"), font=f_cel_b)
    yy = y + 46
    for t in sinais:
        draw.text((M + 18, yy), t, fill=_hex("#111827"), font=f_item)
        yy += 30
    y += caixa_h + 30
    for t in rodape:
        draw.text((M, y), t, fill=cinza, font=f_pequena)
        y += 26

    img = img.crop((0, 0, largura, min(altura, y + M)))
    destino.parent.mkdir(parents=True, exist_ok=True)
    img.save(destino, optimize=True)
    return destino


# --------------------------------------------------------------------------------------
# PDF de uso interno (A4), com senha opcional (AES-256)
# --------------------------------------------------------------------------------------

def _fontes_pdf() -> tuple[str, str]:
    """Registra a DejaVu (acentos e símbolos) se existir; senão usa a Helvetica."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    trios = [
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf"),
        ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/ariali.ttf"),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
         "/System/Library/Fonts/Supplemental/Arial Italic.ttf"),
    ]
    for normal, negrito, italico in trios:
        if Path(normal).exists() and Path(negrito).exists():
            if "CISC" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("CISC", normal))
                pdfmetrics.registerFont(TTFont("CISC-Negrito", negrito))
                pdfmetrics.registerFont(TTFont("CISC-Italico", italico if Path(italico).exists() else normal))
                pdfmetrics.registerFontFamily("CISC", normal="CISC", bold="CISC-Negrito",
                                              italic="CISC-Italico", boldItalic="CISC-Negrito")
            return "CISC", "CISC-Negrito"
    return "Helvetica", "Helvetica-Bold"


def gerar_pdf(resumo: dict, destino: Path, senha: str | None = None) -> Path:
    """Gera o PDF interno: tabela dos três dias, orientações por nível e sinais de alerta.

    Com senha, o arquivo sai criptografado (AES-256, exige o pacote pyaes) e só abre com ela.
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    normal, negrito = _fontes_pdf()
    e = html.escape
    escuro, cinza = colors.HexColor("#0f3b4c"), colors.HexColor("#4b5563")

    def estilo(nome, **kw):
        base = dict(fontName=normal, fontSize=10, leading=13.5, textColor=colors.HexColor("#111827"), alignment=TA_LEFT)
        base.update(kw)
        return ParagraphStyle(nome, **base)

    st = {
        "selo": estilo("selo", fontName=negrito, fontSize=8, textColor=colors.HexColor("#b91c1c")),
        "titulo": estilo("titulo", fontName=negrito, fontSize=18, leading=22, textColor=escuro),
        "sub": estilo("sub", fontSize=9.5, textColor=cinza),
        "cab": estilo("cab", fontName=negrito, fontSize=9, leading=11, textColor=colors.white),
        "cel": estilo("cel", fontSize=9.5, leading=12.5),
        "celb": estilo("celb", fontName=negrito, fontSize=10.5, leading=13),
        "pequeno": estilo("pequeno", fontSize=8.5, leading=11, textColor=cinza),
        "secao": estilo("secao", fontName=negrito, fontSize=12.5, leading=16, textColor=escuro, spaceBefore=6),
        "grupo": estilo("grupo", fontName=negrito, fontSize=10.5, leading=13.5),
        "acao": estilo("acao", fontSize=9.5, leading=12.5, textColor=cinza),
        "item": estilo("item", fontSize=10, leading=13.5, leftIndent=10, bulletIndent=0),
        "alerta_t": estilo("alerta_t", fontName=negrito, fontSize=10.5, textColor=colors.HexColor("#b91c1c")),
    }

    dias = resumo["dias"]
    historia = [
        Paragraph("USO INTERNO · NÃO DIVULGAR", st["selo"]),
        Spacer(1, 2 * mm),
        Paragraph("Calor e trabalho na rua · Porto Alegre", st["titulo"]),
        Spacer(1, 1.5 * mm),
        Paragraph(
            f"Sensação térmica (UTCI) prevista de {e(dias[0]['data_br'])} a {e(dias[-1]['data_br'])}. "
            f"Previsão de {e(_hora_gerado(resumo))}.", st["sub"]),
        Spacer(1, 5 * mm),
    ]

    linhas = [[Paragraph(t, st["cab"]) for t in
               ("Dia", "Nível de calor", "Sensação mín.", "Sensação máx.", "Horas de estresse por calor")]]
    estilos_tabela = [
        ("BACKGROUND", (0, 0), (-1, 0), escuro),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, colors.HexColor("#e5e7eb")),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]
    for i, d in enumerate(dias, start=1):
        faixas = "<br/>".join(
            f'<font color="{f["cor"]}">●</font> {e(f["nome"].replace("Estresse ", ""))}: {e(f["texto"])}'
            for f in d["faixas"]) or '<font color="#4b5563">Nenhuma hora</font>'
        linhas.append([
            Paragraph(f"<b>{e(d['rotulo'])}</b><br/>{e(d['dia_curto'])} {e(d['ddmm'])}", st["cel"]),
            Paragraph(f'<font color="{d["nivel_cor_fg"]}"><b>Nível {d["nivel"]}</b><br/>{e(d["nivel_nome"])}</font>', st["cel"]),
            Paragraph(f"<b>{_grau(d['sensacao_min'])}C</b><br/>às {e(_hora(d['h_min']))}", st["cel"]),
            Paragraph(f"<b>{_grau(d['sensacao_max'])}C</b><br/>às {e(_hora(d['h_max']))}", st["cel"]),
            Paragraph(f"<b>{d['horas_calor']} h</b><br/>{faixas}", st["cel"]),
        ])
        estilos_tabela.append(("BACKGROUND", (1, i), (1, i), colors.HexColor(d["nivel_cor_bg"])))
    tabela = Table(linhas, colWidths=[27 * mm, 34 * mm, 26 * mm, 26 * mm, 67 * mm], repeatRows=1)
    tabela.setStyle(TableStyle(estilos_tabela))
    historia += [
        tabela,
        Spacer(1, 2 * mm),
        Paragraph("Horas de estresse por calor: horas do dia com sensação térmica de 28 °C ou mais, "
                  "por faixa da UTCI (moderado, forte, muito forte, extremo).", st["pequeno"]),
        Spacer(1, 5 * mm),
        Paragraph("Orientações para as equipes de campo", st["secao"]),
        Spacer(1, 1 * mm),
    ]

    for g in resumo["orientacoes"]:
        conteudo = [Paragraph(f"{e(g['nome'])} · {e(_juntar(g['rotulos']))}", st["grupo"]),
                    Paragraph(f"<i>{e(g['acao'])}</i>", st["acao"])]
        if g["horarios"]:
            conteudo.append(Paragraph(
                "Horário crítico: <b>" + e("; ".join(f"{h['rotulo']} {h['texto']}" for h in g["horarios"])) + "</b>",
                st["acao"]))
        conteudo += [Paragraph(e(o), st["item"], bulletText="•") for o in g["orientacoes"]]
        caixa = Table([[conteudo]], colWidths=[180 * mm])
        caixa.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f9fafb")),
            ("LINEBEFORE", (0, 0), (0, -1), 4, colors.HexColor(COR_NIVEL.get(g["nivel"], "#4b5563"))),
            ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        historia += [KeepTogether(caixa), Spacer(1, 3 * mm)]

    alerta = Table([[[Paragraph("Sinais de alerta no calor", st["alerta_t"]),
                      Paragraph(e(resumo["sinais_alerta"]), st["cel"])]]], colWidths=[180 * mm])
    alerta.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef2f2")),
        ("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#fecaca")),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    historia += [Spacer(1, 2 * mm), KeepTogether(alerta), Spacer(1, 4 * mm),
                 Paragraph(f"Orientações conforme o nível do {e(resumo['fonte_orientacoes'])}. "
                           f"Previsão {e(resumo['fonte_previsao'])}, a mesma do painel "
                           f"{e(resumo['url_painel'])}.", st["pequeno"])]

    from zoneinfo import ZoneInfo
    gerado = datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y %H:%M")

    def rodape(canvas, doc):
        canvas.saveState()
        canvas.setFont(normal, 7.5)
        canvas.setFillColor(cinza)
        canvas.drawString(15 * mm, 10 * mm, f"CISC Porto Alegre · Documento de uso interno · gerado em {gerado}")
        canvas.drawRightString(A4[0] - 15 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()

    destino.parent.mkdir(parents=True, exist_ok=True)
    opcoes = {}
    if senha:
        from reportlab.lib.pdfencrypt import StandardEncryption
        opcoes["encrypt"] = StandardEncryption(senha, canModify=0, strength=256)
    doc = SimpleDocTemplate(str(destino), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm,
                            title="Calor e trabalho na rua · Porto Alegre", author="CISC Porto Alegre",
                            subject="Mensagem interna de calor para as equipes de campo", **opcoes)
    doc.build(historia, onFirstPage=rodape, onLaterPages=rodape)
    return destino


FORMATOS = ("pdf", "whatsapp", "png", "html", "markdown", "json")


def gravar_tudo(resumo: dict, pasta: Path, imagem: bool = True, formatos: tuple[str, ...] | None = None,
                senha: str | None = None) -> dict[str, Path]:
    """Grava os formatos pedidos. Padrão: todos (o PDF com a data no nome do arquivo)."""
    formatos = tuple(formatos or FORMATOS)
    if not imagem:
        formatos = tuple(f for f in formatos if f != "png")
    desconhecidos = set(formatos) - set(FORMATOS)
    if desconhecidos:
        raise ValueError(f"Formatos desconhecidos: {sorted(desconhecidos)}")
    pasta.mkdir(parents=True, exist_ok=True)
    zap = texto_whatsapp(resumo)
    arquivos: dict[str, Path] = {}
    if "pdf" in formatos:
        arquivos["pdf"] = gerar_pdf(resumo, pasta / f"mensagem_calor_{resumo['hoje']}.pdf", senha=senha)
    if "whatsapp" in formatos:
        arquivos["whatsapp"] = pasta / "whatsapp.txt"
        arquivos["whatsapp"].write_text(zap, encoding="utf-8")
    if "markdown" in formatos:
        arquivos["markdown"] = pasta / "mensagem.md"
        arquivos["markdown"].write_text(texto_markdown(resumo), encoding="utf-8")
    if "json" in formatos:
        arquivos["json"] = pasta / "mensagem.json"
        arquivos["json"].write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    if "html" in formatos:
        arquivos["html"] = pasta / "index.html"
        arquivos["html"].write_text(pagina_html(resumo, zap), encoding="utf-8")
    if "png" in formatos:
        arquivos["png"] = gerar_imagem(resumo, pasta / "mensagem.png")
    return arquivos
