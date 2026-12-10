"""Lógica do Protocolo de Sensação Térmica (Calor) de Porto Alegre.

Regras operacionais com suavização entre rodadas, histerese, trava diária e memória multidiária:
1. Nível base de cada dia pela UTCI do consenso multimodelo (ECMWF + GFS), opcionalmente
   suavizado em time-lagged ensemble com as últimas rodadas válidas.
   A duração acima dos limiares é calculada por integração sub-horária (grade de 15 min)
   para evitar saltos abruptos de limiar discreto:
   - Nível 5: UTCI ≥ 46 °C por ≥ 1,25 h (equivalente a ~2 registros horários)
   - Nível 4: UTCI ≥ 38 °C por ≥ 2,25 h (equivalente a ~3 registros horários)
   - Nível 3: UTCI ≥ 34 °C por ≥ 2,25 h (equivalente a ~3 registros horários)
   - Nível 2 (carga forte): UTCI ≥ 32 °C por ≥ 3,25 h (equivalente a ~4 registros horários)
   - Nível 2 (carga prolongada): UTCI ≥ 28 °C por ≥ 6,25 h (equivalente a ~7 registros horários)
1b. Recuperação noturna (avaliada preferencialmente na noite subsequente ao dia quente,
    21h de D até 06h de D+1):
    - Se Tmin < 20,0 °C (recuperação plena), carga de Nível 2 atenua para Nível 1;
    - Com carga forte (≥ 32 °C por ≥ 3,25 h) e Tmin ≥ 20,0 °C, Calor Nível 2 vale já no 1º dia;
    - Com carga apenas prolongada (≥ 28 °C por ≥ 6,25 h) e noite amena (20–22 °C), Calor Nível 2
      vale a partir do 2º dia seguido; com noite quente (≥ 22 °C), vale já no 1º dia.
1c. Atenuação de Calor Nível 3 para Calor Nível 2: calor forte pontual (UTCI ≥ 34 °C por
    ≤ 3,0 h efetivas, pico < 36,5 °C) com recuperação noturna profunda (Tmin < 18,5 °C)
    é rebaixado para Calor Nível 2.
2. Rampa antecipatória: dia em Calor Nível 1 vira Calor Nível 2 se o dia seguinte for
   Calor Nível 3 ou superior e a UTCI máxima do dia for ≥ 30 °C.
3. Acúmulo cumulativo:
   - 3 dias seguidos em Calor Nível 3+, se o 4º dia também for Calor Nível 3 → Calor Nível 4;
   - 3 dias seguidos em Calor Nível 4+, se o 4º dia também for Calor Nível 4 → Calor Nível 5.
4. Rescaldo: depois de um dia em Calor Nível 3 ou superior, um dia que cairia para
   Calor Nível 1 permanece em Calor Nível 2.
5. Estabilidade operacional:
   - Hoje (D+0): horas passadas (hora < hora_atual) são congeladas e reinjetadas caso
     ausentes no feed novo; o nível emitido para Hoje nunca é rebaixado no decorrer do dia.
   - Próximos dias (D+1..D+4): histerese assimétrica com banda morta e confirmação em
     rodadas consecutivas antes de rebaixar um nível já anunciado.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

TZ_POA = ZoneInfo("America/Sao_Paulo")

NIVEIS = {
    1: {
        "nome": "Calor Nível 1",
        "cor_fg": "#15803d",
        "cor_bg": "#dcfce7",
        "acao": "Atividades físicas e trabalhos livres",
        "publico": ["Rotina habitual.", "Beba água ao longo do dia."],
        "quando": (
            "Sem calor relevante, ou calor diurno moderado seguido de noite seguinte "
            "fresca (mínima abaixo de 20 °C), permitindo a recuperação do corpo."
        ),
    },
    2: {
        "nome": "Calor Nível 2",
        "cor_fg": "#854d0e",
        "cor_bg": "#fef9c3",
        "acao": "Hidratação e vigilância aos idosos",
        "publico": [
            "Beba água mesmo sem sede.",
            "Fique de olho em idosos, crianças pequenas e pessoas com doenças crônicas.",
        ],
        "quando": (
            "Sensação térmica de 32 °C ou mais por cerca de 3,5 horas ou mais no dia "
            "(sem noite seguinte fresca abaixo de 20 °C); ou de 28 °C por cerca de "
            "6,5 horas com noite seguinte quente (≥ 22 °C) ou a partir do 2º dia seguido "
            "com noite amena (20 a 22 °C); ou calor forte breve atenuado por noite fria "
            "(< 18,5 °C); ou preparação/rescaldo de Calor Nível 3 ou superior."
        ),
    },
    3: {
        "nome": "Calor Nível 3",
        "cor_fg": "#c2410c",
        "cor_bg": "#ffedd5",
        "acao": "Pausas 45/15; evitar sol 10h-16h",
        "publico": [
            "Evite o sol das 10h às 16h.",
            "No trabalho ao ar livre, faça pausas: a cada 45 minutos, 15 de descanso na sombra.",
            "Beba água com frequência.",
        ],
        "quando": (
            "Sensação térmica de 34 °C ou mais por mais de 2 horas e 15 minutos no dia "
            "(equivalente a cerca de 3 horas críticas), sem resfriamento noturno profundo "
            "na noite seguinte."
        ),
    },
    4: {
        "nome": "Calor Nível 4",
        "cor_fg": "#b91c1c",
        "cor_bg": "#fee2e2",
        "acao": "Interdição trab. pesado; abrigos",
        "publico": [
            "Evite esforço físico ao ar livre; trabalho pesado deve ser suspenso.",
            "Procure lugares frescos ou abrigos climatizados.",
            "Não deixe crianças, idosos ou animais em carros fechados.",
        ],
        "quando": (
            "Sensação térmica de 38 °C ou mais por mais de 2 horas e 15 minutos no dia "
            "(equivalente a cerca de 3 horas críticas), ou após 3 dias seguidos em "
            "Calor Nível 3 mantendo condição de Calor Nível 3 no 4º dia."
        ),
    },
    5: {
        "nome": "Calor Nível 5",
        "cor_fg": "#581c87",
        "cor_bg": "#f3e8ff",
        "acao": "Interdição geral; acionamento máximo SMS",
        "publico": [
            "Suspenda atividades ao ar livre.",
            "Permaneça em local fresco e siga as orientações da Saúde e da Defesa Civil.",
        ],
        "quando": (
            "Sensação térmica de 46 °C ou mais por mais de 1 hora e 15 minutos no dia "
            "(equivalente a cerca de 2 horas críticas), ou após 3 dias seguidos em "
            "Calor Nível 4 mantendo condição de Calor Nível 4 no 4º dia."
        ),
    },
}

# Apresentação pública do índice ultravioleta, segundo OMS/WMO/UNEP/ICNIRP (2002).
NIVEIS_UV = [
    {"min": 0, "max": 2, "nome": "Baixo", "cor_fg": "#166534", "cor_bg": "#dcfce7",
     "cuidado": "UV baixo. Para exposição prolongada, considere proteção para a pele e os olhos."},
    {"min": 3, "max": 5, "nome": "Moderado", "cor_fg": "#854d0e", "cor_bg": "#fef9c3",
     "cuidado": "Use protetor solar, roupas, chapéu e óculos; busque sombra perto do meio-dia."},
    {"min": 6, "max": 7, "nome": "Alto", "cor_fg": "#c2410c", "cor_bg": "#ffedd5",
     "cuidado": "Use protetor solar, roupas, chapéu e óculos; busque sombra perto do meio-dia."},
    {"min": 8, "max": 10, "nome": "Muito alto", "cor_fg": "#b91c1c", "cor_bg": "#fee2e2",
     "cuidado": "Evite o sol no meio do dia e use todas as proteções: sombra, roupas, chapéu, óculos e protetor solar."},
    {"min": 11, "max": None, "nome": "Extremo", "cor_fg": "#581c87", "cor_bg": "#f3e8ff",
     "cuidado": "Evite o sol no meio do dia e use todas as proteções: sombra, roupas, chapéu, óculos e protetor solar."},
]


def apresentar_indice_uv(valor) -> int | None:
    """Valor público da OMS: inteiro mais próximo, com empates para cima (2,5 → 3)."""
    if valor is None or not np.isfinite(valor):
        return None
    return max(0, int(np.floor(float(valor) + 0.5)))


def nivel_indice_uv(valor) -> dict | None:
    """Categoria de exposição correspondente ao valor inteiro apresentado ao público."""
    apresentado = apresentar_indice_uv(valor)
    if apresentado is None:
        return None
    return next(f for f in NIVEIS_UV if f["min"] <= apresentado and (f["max"] is None or apresentado <= f["max"]))


def nivel_horario(utci: np.ndarray) -> np.ndarray:
    """Nível de cada hora pela UTCI: 46 / 38 / 34 / 28 °C."""
    return np.select(
        [utci >= 46.0, utci >= 38.0, utci >= 34.0, utci >= 28.0],
        [5, 4, 3, 2],
        default=1,
    )


def _max_horas_consecutivas(condicao: np.ndarray, horas: np.ndarray) -> int:
    """Diagnóstico auxiliar: maior sequência contínua em que `condicao` é True."""
    max_seq = 0
    atual = 0
    hora_ant: int | None = None
    for ok, h in zip(condicao, horas):
        h_int = int(h)
        if bool(ok):
            if hora_ant is not None and h_int == hora_ant + 1:
                atual += 1
            else:
                atual = 1
            hora_ant = h_int
            if atual > max_seq:
                max_seq = atual
        else:
            atual = 0
            hora_ant = None
    return max_seq


def _duracao_acima_limiar(horas: np.ndarray, serie: np.ndarray, limiar: float) -> float:
    """
    Calcula a duração contínua (em horas) com `serie >= limiar` via interpolação linear
    e quadratura pelo ponto médio em passos de 15 min (0,25 h), mitigando o efeito
    degrau da amostragem discreta horária.
    """
    h = np.asarray(horas, dtype=np.float64)
    s = np.asarray(serie, dtype=np.float64)
    valido = np.isfinite(h) & np.isfinite(s)
    h, s = h[valido], s[valido]

    if len(h) == 0:
        return 0.0
    if len(h) == 1:
        return 1.0 if s[0] >= limiar else 0.0

    ordem = np.argsort(h)
    h_ord, idx_unicos = np.unique(h[ordem], return_index=True)
    s_ord = s[ordem][idx_unicos]

    if len(h_ord) < 2:
        return 1.0 if s_ord[0] >= limiar else 0.0

    passo = 0.25
    grid_mid = np.arange(h_ord[0], h_ord[-1], passo) + (passo / 2.0)
    if len(grid_mid) == 0:
        return float(np.sum(s_ord >= limiar))
    s_interp = np.interp(grid_mid, h_ord, s_ord)
    return float(np.sum(s_interp >= limiar) * passo)


def avaliar_dia(
    dia: pd.DataFrame,
    tmin_noite_fixa: float | None = None,
    tmin_noite_seguinte: float | None = None,
    usar_interpolacao_subhoraria: bool = True,
) -> dict:
    """
    Nível base de um dia a partir do consenso multimodelo
    (colunas UTCI_MME, WBGT_MME, T2M_MME, time).

    - `tmin_noite_fixa`: mínima consolidada da madrugada do dia (00h–06h).
    - `tmin_noite_seguinte`: mínima da noite subsequente (21h do dia D às 06h de D+1),
      indicador fisiológico principal da capacidade de recuperação térmica após o
      calor diurno. Se ausente, utiliza `tmin_noite` (madrugada do dia D).
    - `usar_interpolacao_subhoraria`: quando True, avalia a duração acima dos
      limiares com quadratura de 15 min para reduzir saltos entre rodadas.
    """
    dia_ord = dia.sort_values("time")
    utci = dia_ord["UTCI_MME"].to_numpy(dtype=np.float64)
    wbgt = dia_ord["WBGT_MME"].to_numpy(dtype=np.float64)
    t2m = dia_ord["T2M_MME"].to_numpy(dtype=np.float64)
    horas = pd.to_datetime(dia_ord["time"]).dt.hour.to_numpy()
    niveis_h = nivel_horario(utci)

    horas_unicas = int(len(np.unique(horas)))
    dia_completo_24h = horas_unicas >= 24

    # Contagens inteiras mantidas para compatibilidade e diagnóstico
    h_n5 = int(np.sum(niveis_h == 5))
    h_n4 = int(np.sum(niveis_h >= 4))
    h_n3 = int(np.sum(niveis_h >= 3))
    h_n2 = int(np.sum(niveis_h >= 2))
    h_32 = int(np.sum(utci >= 32.0))

    # Durações efetivas (contínuas) usadas nos gatilhos operacionais
    if usar_interpolacao_subhoraria:
        h_n5_ef = _duracao_acima_limiar(horas, utci, 46.0)
        h_n4_ef = _duracao_acima_limiar(horas, utci, 38.0)
        h_n3_ef = _duracao_acima_limiar(horas, utci, 34.0)
        h_32_ef = _duracao_acima_limiar(horas, utci, 32.0)
        h_n2_ef = _duracao_acima_limiar(horas, utci, 28.0)
        lim_n5, lim_n4, lim_n3, lim_32, lim_n2 = 1.25, 2.25, 2.25, 3.25, 6.25
    else:
        h_n5_ef, h_n4_ef, h_n3_ef, h_32_ef, h_n2_ef = (
            float(h_n5), float(h_n4), float(h_n3), float(h_32), float(h_n2)
        )
        lim_n5, lim_n4, lim_n3, lim_32, lim_n2 = 2.0, 3.0, 3.0, 4.0, 7.0

    # Métricas consecutivas mantidas apenas para diagnóstico/compatibilidade
    h_n5_consec = _max_horas_consecutivas(niveis_h == 5, horas)
    h_n4_consec = _max_horas_consecutivas(niveis_h >= 4, horas)
    h_n3_consec = _max_horas_consecutivas(niveis_h >= 3, horas)
    h_n2_consec = _max_horas_consecutivas(niveis_h >= 2, horas)
    h_32_consec = _max_horas_consecutivas(utci >= 32.0, horas)

    pico_utci = float(np.nanmax(utci))
    pico_temp = float(np.nanmax(t2m))
    pico_ibutg = float(np.nanmax(wbgt))

    noite = (horas >= 0) & (horas <= 6)
    madrugada_presente = bool(noite.any())

    if tmin_noite_fixa is not None and np.isfinite(tmin_noite_fixa):
        tmin_noite = float(tmin_noite_fixa)
        madrugada_valida = True
    elif madrugada_presente:
        tmin_noite = float(np.nanmin(t2m[noite]))
        madrugada_valida = True
    else:
        tmin_noite = float(np.nanmin(t2m))
        madrugada_valida = False

    noite_seguinte_valida = (
        tmin_noite_seguinte is not None and np.isfinite(tmin_noite_seguinte)
    )
    if noite_seguinte_valida:
        tmin_recuperacao = float(tmin_noite_seguinte)
        recuperacao_valida = True
        rotulo_noite = "noite seguinte"
    else:
        tmin_recuperacao = tmin_noite
        recuperacao_valida = madrugada_valida
        rotulo_noite = "madrugada"

    noite_quente = recuperacao_valida and (tmin_recuperacao >= 22.0)
    recuperacao_plena = recuperacao_valida and (tmin_recuperacao < 20.0)
    recuperacao_profunda = recuperacao_valida and (tmin_recuperacao < 18.5)

    carga_n2_forte = h_32_ef >= lim_32
    carga_n2_prolongada = h_n2_ef >= lim_n2
    carga_n2 = carga_n2_forte or carga_n2_prolongada
    tipo_n2 = None

    if h_n5_ef >= lim_n5:
        nivel = 5
        gatilho = f"UTCI ≥46°C por {h_n5_ef:.1f}h (≥{lim_n5:.2g}h)"
        motivo = f"Sensação térmica de 46 °C ou mais por cerca de {h_n5_ef:.1f} horas."
    elif h_n4_ef >= lim_n4:
        nivel = 4
        gatilho = f"UTCI ≥38°C por {h_n4_ef:.1f}h (≥{lim_n4:.2g}h)"
        motivo = f"Sensação térmica de 38 °C ou mais por cerca de {h_n4_ef:.1f} horas."
    elif h_n3_ef >= lim_n3:
        n3_marginal = (h_n3_ef <= 3.0) and (pico_utci < 36.5)

        if recuperacao_profunda and n3_marginal:
            nivel = 2
            tipo_n2 = "atenuado_de_n3"
            gatilho = (
                f"Calor Nível 3 atenuado para Calor Nível 2: {rotulo_noite} fria "
                f"({tmin_recuperacao:.1f}°C <18.5°) compensa pico breve"
            )
            motivo = (
                f"Calor forte à tarde ({h_n3_ef:.1f}h com sensação ≥34 °C), "
                f"mas a {rotulo_noite} bem fria (mínima de {tmin_recuperacao:.0f} °C) "
                "permitiu excelente recuperação física."
            )
        else:
            nivel = 3
            gatilho = f"UTCI ≥34°C por {h_n3_ef:.1f}h (≥{lim_n3:.2g}h)"
            motivo = f"Sensação térmica de 34 °C ou mais por cerca de {h_n3_ef:.1f} horas."
    elif carga_n2:
        if recuperacao_plena:
            nivel = 1
            gatilho = (
                f"Calor Nível 2 atenuado por {rotulo_noite} fresca "
                f"({tmin_recuperacao:.1f}°C <20°)"
            )
            motivo = (
                f"Calor durante o dia, mas a {rotulo_noite} fresca "
                f"(mínima de {tmin_recuperacao:.0f} °C) ajuda o corpo a se recuperar."
            )
        elif noite_quente:
            nivel = 2
            gatilho = (
                f"Calor Nível 2: {rotulo_noite} quente ({tmin_recuperacao:.1f}°C) + "
                f"calor ({h_32_ef:.1f}h ≥32° | {h_n2_ef:.1f}h ≥28°)"
            )
            motivo = (
                f"Calor durante o dia e {rotulo_noite} quente "
                f"(mínima de {tmin_recuperacao:.0f} °C)."
            )
            tipo_n2 = "noite_quente"
        elif carga_n2_forte:
            nivel = 2
            gatilho = (
                f"Calor Nível 2: estresse forte ({h_32_ef:.1f}h ≥32°C) sem "
                f"recuperação noturna plena ({tmin_recuperacao:.1f}°C ≥20°)"
            )
            motivo = (
                f"Sensação térmica de 32 °C ou mais por cerca de {h_32_ef:.1f} horas "
                f"e {rotulo_noite} sem resfriamento suficiente ({tmin_recuperacao:.0f} °C)."
            )
            tipo_n2 = "carga_forte"
        else:
            nivel = 2
            gatilho = f"Calor Nível 2 potencial ({h_32_ef:.1f}h ≥32° | {h_n2_ef:.1f}h ≥28°)"
            motivo = (
                f"Calor prolongado: sensação térmica de 28 °C ou mais por cerca de "
                f"{h_n2_ef:.1f} horas."
            )
            tipo_n2 = "potencial"
    else:
        nivel = 1
        gatilho = "Calor Nível 1 (Carga insuficiente para Calor Nível 2)"
        motivo = "Sem calor intenso prolongado previsto."

    limiar = max(2, nivel)
    idx = np.where(niveis_h >= limiar)[0]
    if len(idx) and nivel > 1:
        h_ini, h_fim = int(horas[idx[0]]), int(min(23, horas[idx[-1]] + 1))
        janela = f"{h_ini:02d}h às {h_fim:02d}h"
    else:
        h_ini = h_fim = None
        janela = "Sem janela crítica ativa"

    return {
        "nivel": nivel,
        "gatilho": gatilho,
        "motivo": motivo,
        "pico_ibutg": pico_ibutg,
        "tmin_noite": tmin_noite,
        "tmin_noite_seguinte": float(tmin_noite_seguinte) if noite_seguinte_valida else None,
        "tmin_recuperacao": tmin_recuperacao,
        "rotulo_noite_recuperacao": rotulo_noite,
        "madrugada_valida": madrugada_valida,
        "noite_seguinte_valida": noite_seguinte_valida,
        "dia_completo_24h": dia_completo_24h,
        "horas_avaliadas": horas_unicas,
        "noite_quente": noite_quente,
        "recuperacao_plena": recuperacao_plena,
        "recuperacao_profunda": recuperacao_profunda,
        "candidato_n2": nivel == 2,
        "tipo_n2": tipo_n2,
        "janela": janela,
        "janela_ini": h_ini,
        "janela_fim": h_fim,
        "_niveis_h": niveis_h,
        "_horas": horas,
        "_utci": utci,
        "_t2m": t2m,
        "_wbgt": wbgt,
        "pico_utci": pico_utci,
        "pico_temp": pico_temp,
        "horas_n2": h_n2,
        "horas_n3": h_n3,
        "horas_n4": h_n4,
        "horas_n5": h_n5,
        "horas_32": h_32,
        "horas_n2_efetivas": round(h_n2_ef, 2),
        "horas_n3_efetivas": round(h_n3_ef, 2),
        "horas_n4_efetivas": round(h_n4_ef, 2),
        "horas_n5_efetivas": round(h_n5_ef, 2),
        "horas_32_efetivas": round(h_32_ef, 2),
        "horas_n2_consec": h_n2_consec,
        "horas_n3_consec": h_n3_consec,
        "horas_n4_consec": h_n4_consec,
        "horas_n5_consec": h_n5_consec,
        "horas_32_consec": h_32_consec,
    }


def aplicar_regras_multidiarias(
    diagnosticos: list[dict],
    historico_anterior: list[dict] | None = None,
) -> list[dict]:
    """Persistência de N2 prolongado, rampa antecipatória, acúmulo cumulativo e rescaldo."""
    hist = [dict(h) for h in (historico_anterior or [])]
    n_hist = len(hist)
    serie = hist + diagnosticos
    n = len(serie)

    brutos = [d["nivel"] for d in serie]

    # Passo 1b: persistência apenas para Calor Nível 2 prolongado ("potencial") com noite amena.
    # Cargas fortes (>= 32 °C por >= 3,25 h) e noites quentes (>= 22 °C) já ativam no 1º dia.
    for i in range(n_hist, n):
        d = serie[i]
        if d.get("tipo_n2") == "potencial" and not (i > 0 and brutos[i - 1] >= 2):
            t_rec = d.get("tmin_recuperacao", d["tmin_noite"])
            rotulo = d.get("rotulo_noite_recuperacao", "madrugada")
            d.update(
                nivel=1,
                gatilho=(
                    f"Calor Nível 2 potencial: 1º dia prolongado com {rotulo} amena "
                    f"({t_rec:.1f}°C); aguarda persistência"
                ),
                motivo=(
                    f"Calor prolongado durante o dia, mas a {rotulo} é amena "
                    f"(mínima de {t_rec:.0f} °C). A atenuação noturna ajuda o corpo a se recuperar."
                ),
            )
    niveis = [d["nivel"] for d in serie]

    # Passo 2: rampa antecipatória (olha o nível do dia seguinte)
    for i in range(n_hist, n - 1):
        hoje, amanha = serie[i], serie[i + 1]
        if amanha["nivel"] >= 3 and niveis[i] == 1 and hoje["pico_utci"] >= 30.0:
            niveis[i] = 2
            hoje.update(
                nivel=2,
                gatilho=(
                    f"Rampa: Calor Nível 3 ou superior iminente em D+1 "
                    f"(Pico {hoje['pico_utci']:.1f}°C)"
                ),
                motivo="Preparação: o dia seguinte deve ter calor forte.",
            )

    # Passo 3: acúmulo cumulativo (N3→N4 e N4→N5; sem promoção em desaceleração)
    pre_acumulo = [int(d.get("nivel_pre_acumulo", d["nivel"])) for d in serie]
    for i, d in enumerate(serie):
        d["nivel_pre_acumulo"] = pre_acumulo[i]

    c3 = c4 = 0
    for i in range(n):
        niv = pre_acumulo[i]
        c3 = c3 + 1 if niv >= 3 else 0
        c4 = c4 + 1 if niv >= 4 else 0

        if i < n_hist:
            continue
        if i > 0 and niv < pre_acumulo[i - 1]:
            continue

        if niv == 3 and c3 > 3:
            niveis[i] = 4
            serie[i].update(
                nivel=4,
                gatilho=f"Acúmulo: 3d anteriores + 4º dia em Calor Nível 3 ({c3}d seguidos)",
                motivo=f"Calor acumulado: {c3} dias seguidos em Calor Nível 3.",
            )
        elif niv == 4 and c4 > 3:
            niveis[i] = 5
            serie[i].update(
                nivel=5,
                gatilho=f"Acúmulo: 3d anteriores + 4º dia em Calor Nível 4 ({c4}d seguidos)",
                motivo=f"Calor acumulado: {c4} dias seguidos em Calor Nível 4.",
            )

    # Passo 4: rescaldo (histerese da desescalada)
    for i in range(max(1, n_hist), n):
        if niveis[i - 1] >= 3 and niveis[i] == 1:
            niveis[i] = 2
            serie[i].update(
                nivel=2,
                gatilho="Rescaldo: D-1 em Calor Nível 3+ (Lag biometeorológico)",
                motivo="Recuperação: o dia anterior teve calor forte, e o corpo ainda precisa de cuidado.",
            )

    for d in diagnosticos:
        _recalcular_janela(d)
    return diagnosticos


def _recalcular_janela(d: dict) -> None:
    """Horário crítico do nível final (com mínimo de Calor Nível 2: UTCI ≥ 28 °C)."""
    if "_niveis_h" not in d:
        return
    nh, horas = d["_niveis_h"], d["_horas"]
    idx = []
    if d["nivel"] > 1 and nh.max() >= 2:
        idx = np.where(nh >= max(2, min(d["nivel"], int(nh.max()))))[0]
    if len(idx):
        d["janela_ini"], d["janela_fim"] = int(horas[idx[0]]), int(min(23, horas[idx[-1]] + 1))
        d["janela"] = f"{d['janela_ini']:02d}h às {d['janela_fim']:02d}h"
    else:
        d["janela_ini"] = d["janela_fim"] = None
        d["janela"] = "Sem janela crítica ativa"


# --------------------------------------------------------------------------------------
# Persistência de estado, time-lagged ensemble, histerese e trava diária
# --------------------------------------------------------------------------------------

def carregar_estado_diario(caminho: Path | str | None) -> dict[str, Any]:
    """Carrega o estado persistido de dias consolidados, previsões futuras e rodadas."""
    base: dict[str, Any] = {"dias": {}, "futuros": {}, "rodadas": []}
    if not caminho:
        return base
    p = Path(caminho)
    if not p.exists():
        return base
    try:
        dados = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(dados, dict):
            return {
                "dias": dados.get("dias") if isinstance(dados.get("dias"), dict) else {},
                "futuros": dados.get("futuros") if isinstance(dados.get("futuros"), dict) else {},
                "rodadas": dados.get("rodadas") if isinstance(dados.get("rodadas"), list) else [],
            }
    except (OSError, ValueError, TypeError):
        pass
    return base


def salvar_estado_diario(
    caminho: Path | str | None,
    estado: dict[str, Any],
    hoje_iso: str,
    manter_dias: int = 7,
) -> None:
    """Persiste o estado diário, futuros travados e cache de rodadas em JSON."""
    if not caminho:
        return
    p = Path(caminho)
    limite = (date.fromisoformat(hoje_iso) - timedelta(days=manter_dias)).isoformat()

    dias_filtrados = {
        k: v for k, v in (estado.get("dias") or {}).items()
        if k >= limite
    }
    futuros_filtrados = {
        k: v for k, v in (estado.get("futuros") or {}).items()
        if k > hoje_iso
    }

    rodadas_limpas = []
    for r in (estado.get("rodadas") or [])[-2:]:
        if isinstance(r, dict) and isinstance(r.get("serie"), dict):
            serie_filtrada = {
                ts: vals for ts, vals in r["serie"].items()
                if ts[:10] >= hoje_iso
            }
            if serie_filtrada:
                rodadas_limpas.append({"id": r.get("id", ""), "serie": serie_filtrada})

    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(
            {
                "dias": dias_filtrados,
                "futuros": futuros_filtrados,
                "rodadas": rodadas_limpas,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _aplicar_suavizacao_rodadas(
    df: pd.DataFrame,
    rodadas_salvas: list[dict[str, Any]],
    hoje_iso: str,
    hora_atual: int | None,
) -> tuple[pd.DataFrame, dict[str, dict[str, float]]]:
    """
    Aplica suavização temporal (Time-Lagged Ensemble) para horários presentes/futuros,
    ponderando a rodada atual com até 2 rodadas anteriores (pesos 0,60 / 0,25 / 0,15).
    Retorna o DataFrame suavizado e o snapshot da rodada atual bruta para cache.
    """
    df_out = df.copy()
    df_out["time"] = pd.to_datetime(df_out["time"])
    cols = ("UTCI_MME", "T2M_MME", "WBGT_MME")

    snapshot_atual: dict[str, dict[str, float]] = {}
    for _, row in df_out.iterrows():
        ts_str = row["time"].strftime("%Y-%m-%d %H:00")
        if ts_str[:10] < hoje_iso:
            continue
        snapshot_atual[ts_str] = {
            c: round(float(row[c]), 2) for c in cols if c in row and np.isfinite(row[c])
        }

    validas = [r.get("serie", {}) for r in rodadas_salvas if isinstance(r, dict) and r.get("serie")]
    if not validas:
        return df_out, snapshot_atual

    ultimas = validas[-2:][::-1]  # [R_{-1}, R_{-2}]
    pesos_hist = [0.25, 0.15] if len(ultimas) == 2 else [0.35]
    peso_atual = 1.0 - sum(pesos_hist)

    for idx, row in df_out.iterrows():
        dt = row["time"]
        d_str = dt.strftime("%Y-%m-%d")
        if d_str < hoje_iso:
            continue
        if d_str == hoje_iso and hora_atual is not None and int(dt.hour) < hora_atual:
            continue

        ts_str = dt.strftime("%Y-%m-%d %H:00")
        for c in cols:
            if c not in df_out.columns or not np.isfinite(row[c]):
                continue
            soma = peso_atual * float(row[c])
            peso_tot = peso_atual
            for r_serie, p_r in zip(ultimas, pesos_hist):
                val_r = (r_serie.get(ts_str) or {}).get(c)
                if val_r is not None and np.isfinite(val_r):
                    soma += p_r * float(val_r)
                    peso_tot += p_r
            df_out.at[idx, c] = soma / peso_tot

    return df_out, snapshot_atual


def _congelar_horas_passadas(
    sub_hoje: pd.DataFrame,
    salvo_hoje: dict[str, Any] | None,
    hora_atual: int | None,
    hoje_iso: str | None = None,
) -> pd.DataFrame:
    """
    Preserva e reinjeta valores horários consolidados para horas passadas (hora < hora_atual)
    de Hoje, impedindo que rodadas novas ou feeds truncados alterem ou apaguem o passado.
    """
    if hora_atual is None or not salvo_hoje:
        return sub_hoje
    serie_salva = salvo_hoje.get("serie_horaria")
    if not isinstance(serie_salva, dict) or not serie_salva:
        return sub_hoje

    df_out = sub_hoje.copy()
    df_out["time"] = pd.to_datetime(df_out["time"])

    data_ref = hoje_iso
    if not data_ref and not df_out.empty:
        data_ref = df_out["time"].iloc[0].strftime("%Y-%m-%d")

    horas_existentes = set(df_out["time"].dt.hour.astype(int).tolist())
    novas_linhas: list[dict[str, Any]] = []

    for h_str, vals in serie_salva.items():
        try:
            h_int = int(h_str)
        except (TypeError, ValueError):
            continue
        if h_int >= hora_atual or not isinstance(vals, dict):
            continue

        if h_int in horas_existentes:
            mask = df_out["time"].dt.hour == h_int
            for col in ("UTCI_MME", "T2M_MME", "WBGT_MME"):
                if vals.get(col) is not None:
                    df_out.loc[mask, col] = float(vals[col])
        elif data_ref:
            novas_linhas.append(
                {
                    "time": pd.Timestamp(f"{data_ref} {h_int:02d}:00:00"),
                    "UTCI_MME": float(vals["UTCI_MME"]) if vals.get("UTCI_MME") is not None else np.nan,
                    "T2M_MME": float(vals["T2M_MME"]) if vals.get("T2M_MME") is not None else np.nan,
                    "WBGT_MME": float(vals["WBGT_MME"]) if vals.get("WBGT_MME") is not None else np.nan,
                }
            )

    if novas_linhas:
        df_out = pd.concat([df_out, pd.DataFrame(novas_linhas)], ignore_index=True)

    return df_out.sort_values("time").reset_index(drop=True)


def _extrair_serie_horaria(diag: dict) -> dict[str, dict[str, float]]:
    """Serializa o perfil horário (00h–23h) de um dia avaliado para cache."""
    if "_horas" not in diag or "_utci" not in diag:
        return {}
    out: dict[str, dict[str, float]] = {}
    for h, u, t, w in zip(diag["_horas"], diag["_utci"], diag["_t2m"], diag["_wbgt"]):
        out[str(int(h))] = {
            "UTCI_MME": round(float(u), 2),
            "T2M_MME": round(float(t), 2),
            "WBGT_MME": round(float(w), 2),
        }
    return out


def _horas_restantes_no_nivel(diag: dict, nivel_alvo: int, hora_atual: int) -> int:
    """Conta quantas horas com `hora >= hora_atual` ainda atingem o nível alvo."""
    if "_niveis_h" not in diag or "_horas" not in diag:
        return 0
    nh = diag["_niveis_h"]
    horas = diag["_horas"]
    limiar = max(2, min(nivel_alvo, int(nh.max()))) if nh.max() >= 2 else nivel_alvo
    return int(np.sum((horas >= hora_atual) & (nh >= limiar)))


def aplicar_trava_diaria(
    hoje_iso: str,
    diagnostico_hoje: dict,
    estado_dia_hoje: dict | None,
    permitir_upgrade_intradiario: bool = True,
    hora_atual: int | None = None,
    min_horas_futuras_upgrade: int = 2,
) -> dict:
    """
    Trava diária anti-retroatividade para Hoje (D+0):
    - O nível já emitido para Hoje nunca é rebaixado no decorrer do dia.
    - Se `nivel_novo > nivel_travado` e `hora_atual` for informado, só permite
      subir se ainda restarem `min_horas_futuras_upgrade` horas críticas
      (hora >= hora_atual), evitando elevar o nível à noite por calor já passado.
    """
    if not estado_dia_hoje or estado_dia_hoje.get("data") != hoje_iso:
        out = dict(diagnostico_hoje)
        out["data"] = hoje_iso
        out["travado_de"] = None
        return out

    nivel_travado = int(estado_dia_hoje["nivel"])
    nivel_novo = int(diagnostico_hoje["nivel"])
    out = dict(diagnostico_hoje)
    out["data"] = hoje_iso

    bloquear_por_passado = False
    horas_fut = None
    if nivel_novo > nivel_travado and permitir_upgrade_intradiario and hora_atual is not None:
        horas_fut = _horas_restantes_no_nivel(diagnostico_hoje, nivel_novo, hora_atual)
        if horas_fut < min_horas_futuras_upgrade:
            bloquear_por_passado = True

    if (
        nivel_novo < nivel_travado
        or (not permitir_upgrade_intradiario and nivel_novo != nivel_travado)
        or bloquear_por_passado
    ):
        out["nivel"] = nivel_travado
        out["travado_de"] = nivel_novo
        razao = (
            f"calor para Calor Nível {nivel_novo} já passou ({horas_fut}h restantes ≥ {hora_atual:02d}h)"
            if bloquear_por_passado
            else f"cálculo atual daria Calor Nível {nivel_novo}"
        )
        out["gatilho"] = (
            f"{estado_dia_hoje.get('gatilho', '')} "
            f"[trava diária manteve Calor Nível {nivel_travado}; {razao}]"
        )
        out["motivo"] = estado_dia_hoje.get("motivo", out["motivo"])
        _recalcular_janela(out)
    else:
        out["travado_de"] = None
        if nivel_novo > nivel_travado:
            out["gatilho"] = (
                f"{out['gatilho']} "
                f"[escalonado de Calor Nível {nivel_travado} → Calor Nível {nivel_novo}]"
            )

    return out


def aplicar_histerese_futuros(
    futuros_e_hoje: list[dict],
    futuros_salvos: dict[str, dict[str, Any]],
    hoje_iso: str,
    confirmacoes_rebaixamento: int = 2,
) -> list[dict]:
    """
    Histerese assimétrica para os dias futuros (D+1..D+4):
    - Subidas de nível são aplicadas de imediato (princípio da precaução).
    - Rebaixamentos só ocorrem quando o recuo ultrapassa a banda morta (deadband) E
      se confirma por `confirmacoes_rebaixamento` rodadas consecutivas.
    """
    for d in futuros_e_hoje:
        data_d = d["data"]
        if data_d <= hoje_iso:
            continue

        salvo = futuros_salvos.get(data_d)
        niv_novo = int(d["nivel"])
        if not salvo:
            futuros_salvos[data_d] = {
                "nivel": niv_novo,
                "quedas_consecutivas": 0,
                "gatilho": d["gatilho"],
                "motivo": d["motivo"],
            }
            continue

        niv_ant = int(salvo["nivel"])
        if niv_novo >= niv_ant:
            futuros_salvos[data_d] = {
                "nivel": niv_novo,
                "quedas_consecutivas": 0,
                "gatilho": d["gatilho"],
                "motivo": d["motivo"],
            }
            continue

        pico = float(d["pico_utci"])
        h_n3_ef = float(d.get("horas_n3_efetivas", d["horas_n3"]))
        h_32_ef = float(d.get("horas_32_efetivas", d["horas_32"]))
        h_n2_ef = float(d.get("horas_n2_efetivas", d["horas_n2"]))

        dentro_banda_morta = (
            (niv_ant >= 3 and pico >= 33.0 and h_n3_ef >= 1.75)
            or (niv_ant == 2 and pico >= 31.0 and (h_32_ef >= 2.75 or h_n2_ef >= 5.5))
        )

        if dentro_banda_morta:
            quedas = 0
            manter = True
            razao = f"na banda morta (pico {pico:.1f}°C)"
        else:
            quedas = int(salvo.get("quedas_consecutivas", 0)) + 1
            manter = quedas < confirmacoes_rebaixamento
            razao = f"aguardando confirmação ({quedas}/{confirmacoes_rebaixamento} rodadas)"

        if manter:
            d["nivel"] = niv_ant
            d["travado_de"] = niv_novo
            d["gatilho"] = (
                f"{salvo.get('gatilho', d['gatilho'])} "
                f"[histerese manteve Calor Nível {niv_ant}; {razao}]"
            )
            d["motivo"] = salvo.get("motivo", d["motivo"])
            _recalcular_janela(d)
            futuros_salvos[data_d] = {
                "nivel": niv_ant,
                "quedas_consecutivas": quedas,
                "gatilho": salvo.get("gatilho", d["gatilho"]),
                "motivo": salvo.get("motivo", d["motivo"]),
            }
        else:
            futuros_salvos[data_d] = {
                "nivel": niv_novo,
                "quedas_consecutivas": 0,
                "gatilho": d["gatilho"],
                "motivo": d["motivo"],
            }

    return futuros_e_hoje


def _calcular_tmin_noites_seguintes(df_ord: pd.DataFrame) -> dict[str, float]:
    """
    Calcula a temperatura mínima da noite subsequente a cada dia D, considerando
    a janela contínua das 21h de D até as 06h de D+1.
    """
    tempos = pd.to_datetime(df_ord["time"])
    t2m = df_ord["T2M_MME"].to_numpy(dtype=np.float64)
    datas_unicas = sorted(df_ord["_data_iso"].unique().tolist())

    out: dict[str, float] = {}
    for d_iso in datas_unicas:
        d_dt = date.fromisoformat(d_iso)
        d_prox_iso = (d_dt + timedelta(days=1)).isoformat()
        if d_prox_iso not in datas_unicas:
            continue

        ini = pd.Timestamp(f"{d_iso} 21:00:00")
        fim = pd.Timestamp(f"{d_prox_iso} 06:00:00")
        mask = (tempos >= ini) & (tempos <= fim)
        if mask.any():
            vals = t2m[mask]
            if np.isfinite(vals).any():
                out[d_iso] = float(np.nanmin(vals))
    return out


def executar_protocolo_completo(
    df: pd.DataFrame,
    hoje_iso: str,
    caminho_estado: Path | str | None = None,
    dias_historico: int = 4,
    permitir_upgrade_intradiario: bool = True,
    hora_atual: int | None = None,
    min_horas_futuras_upgrade: int = 2,
    suavizar_rodadas: bool = True,
    confirmacoes_rebaixamento_futuros: int = 2,
) -> list[dict]:
    """
    Pipeline completo recomendado para o painel:
    1. Aplica suavização em time-lagged ensemble sobre horários futuros (opcional).
    2. Congela e reinjeta horas passadas (hora < hora_atual) de Hoje com o cache salvo.
    3. Calcula a mínima da noite subsequente (21h D → 06h D+1) para recuperação noturna.
    4. Aplica `aplicar_regras_multidiarias` com o histórico recente.
    5. Aplica `aplicar_trava_diaria` a Hoje (D+0) e histerese assimétrica aos dias futuros.
    """
    if df.empty:
        return []

    if hora_atual is None:
        hora_atual = datetime.now(TZ_POA).hour

    df_ord = df.copy()
    df_ord["time"] = pd.to_datetime(df_ord["time"])
    df_ord = df_ord.sort_values("time").reset_index(drop=True)

    estado = carregar_estado_diario(caminho_estado)
    dias_salvos: dict[str, dict] = estado.setdefault("dias", {})
    futuros_salvos: dict[str, dict] = estado.setdefault("futuros", {})
    rodadas_salvas: list[dict] = estado.setdefault("rodadas", [])

    snapshot_atual: dict[str, dict[str, float]] | None = None
    if suavizar_rodadas and caminho_estado is not None:
        df_ord, snapshot_atual = _aplicar_suavizacao_rodadas(
            df_ord, rodadas_salvas, hoje_iso, hora_atual
        )

    df_ord["_data_iso"] = df_ord["time"].dt.strftime("%Y-%m-%d")
    tmins_seguintes = _calcular_tmin_noites_seguintes(df_ord)

    hoje_dt = date.fromisoformat(hoje_iso)
    inicio_hist_iso = (hoje_dt - timedelta(days=dias_historico)).isoformat()

    historico_anterior: list[dict] = []
    futuros_e_hoje: list[dict] = []

    for data_iso, sub in df_ord.groupby("_data_iso", sort=True):
        if data_iso < inicio_hist_iso:
            continue

        salvo = dias_salvos.get(data_iso)
        if data_iso < hoje_iso and salvo is not None:
            diag = dict(salvo)
            diag["data"] = data_iso
            historico_anterior.append(diag)
            continue

        if data_iso == hoje_iso:
            sub = _congelar_horas_passadas(sub, salvo, hora_atual, hoje_iso=hoje_iso)

        tmin_fixa = (
            float(salvo["tmin_noite"])
            if (salvo is not None and salvo.get("madrugada_valida") and "tmin_noite" in salvo)
            else None
        )
        diag = avaliar_dia(
            sub,
            tmin_noite_fixa=tmin_fixa,
            tmin_noite_seguinte=tmins_seguintes.get(data_iso),
        )
        diag["data"] = data_iso

        if data_iso < hoje_iso:
            historico_anterior.append(diag)
        else:
            futuros_e_hoje.append(diag)

    if not futuros_e_hoje:
        return []

    if historico_anterior:
        aplicar_regras_multidiarias(futuros_e_hoje, historico_anterior=historico_anterior)
    else:
        aplicar_regras_multidiarias(futuros_e_hoje)

    if futuros_e_hoje[0]["data"] == hoje_iso:
        futuros_e_hoje[0] = aplicar_trava_diaria(
            hoje_iso,
            futuros_e_hoje[0],
            dias_salvos.get(hoje_iso),
            permitir_upgrade_intradiario=permitir_upgrade_intradiario,
            hora_atual=hora_atual,
            min_horas_futuras_upgrade=min_horas_futuras_upgrade,
        )

    if confirmacoes_rebaixamento_futuros > 1:
        aplicar_histerese_futuros(
            futuros_e_hoje,
            futuros_salvos,
            hoje_iso,
            confirmacoes_rebaixamento=confirmacoes_rebaixamento_futuros,
        )

    for d in historico_anterior + [futuros_e_hoje[0]]:
        data_d = d["data"]
        if data_d <= hoje_iso:
            registro = {
                "data": data_d,
                "nivel": int(d["nivel"]),
                "nivel_pre_acumulo": int(d.get("nivel_pre_acumulo", d["nivel"])),
                "gatilho": d["gatilho"],
                "motivo": d["motivo"],
                "tmin_noite": float(d["tmin_noite"]),
                "tmin_noite_seguinte": d.get("tmin_noite_seguinte"),
                "tmin_recuperacao": float(d.get("tmin_recuperacao", d["tmin_noite"])),
                "madrugada_valida": bool(d.get("madrugada_valida", True)),
                "tipo_n2": d.get("tipo_n2"),
                "pico_utci": float(d["pico_utci"]),
            }
            if data_d == hoje_iso:
                serie_h = _extrair_serie_horaria(d)
                if serie_h:
                    registro["serie_horaria"] = serie_h
            dias_salvos[data_d] = registro

    if snapshot_atual:
        run_id = datetime.now(TZ_POA).strftime("%Y-%m-%dT%H:%M")
        if not rodadas_salvas or rodadas_salvas[-1].get("id") != run_id:
            rodadas_salvas.append({"id": run_id, "serie": snapshot_atual})

    salvar_estado_diario(caminho_estado, estado, hoje_iso)
    return futuros_e_hoje


# ---------------------------------------------------------------------------- tempo (chuva, vento, condição)
CODIGOS_CHUVA = [51, 53, 55, 61, 63, 65, 80, 81, 82, 95, 96, 99]
ORDEM_CODIGO = {0: 0, 2: 1, 3: 2, 51: 3, 63: 4, 95: 5}
DESCRICAO_CODIGO = {0: "Ensolarado", 2: "Parcialmente nublado", 3: "Nublado", 51: "Chuva fraca", 63: "Chuva", 95: "Tempestade"}


def codigo_representativo(codigos, chuva_dia: float) -> int:
    c = set(int(x) for x in codigos if np.isfinite(x))
    if c & {95, 96, 99}:
        return 95
    if chuva_dia >= 2.0 or c & {61, 63, 65, 80, 81, 82}:
        return 63
    if chuva_dia >= 0.3 or c & {51, 53, 55}:
        return 51
    if 3 in c:
        return 3
    if c & {1, 2}:
        return 2
    return 0


def vento_predominante(velocidades, direcoes) -> tuple[str, str]:
    rad = np.radians(np.asarray(direcoes, dtype=np.float64))
    v = np.asarray(velocidades, dtype=np.float64)
    u, w = -np.mean(v * np.sin(rad)), -np.mean(v * np.cos(rad))
    direcao = np.degrees(np.arctan2(-u, -w)) % 360
    setores = [("N", "↓"), ("NE", "↙"), ("L", "←"), ("SE", "↖"), ("S", "↑"), ("SO", "↗"), ("O", "→"), ("NO", "↘")]
    return setores[int((direcao + 22.5) // 45) % 8]


def estabilidade(p_cen, p_max, codigo, nmep_10=0.0, nmep_25=0.0, nmep_50=0.0) -> dict:
    """Classificação de estabilidade atmosférica: estável, instável ou instável severo."""
    instavel = (p_cen >= 0.5) or (codigo in CODIGOS_CHUVA) or (p_max >= 5.0) or (nmep_10 >= 35.0) or (nmep_25 >= 20.0)
    if not instavel:
        return {"classe": "estavel", "texto": "Estável", "fg": "#166534", "bg": "#dcfce7"}
    if codigo in (95, 96, 99) or nmep_50 >= 15.0 or nmep_25 >= 40.0 or p_max >= 25.0:
        return {"classe": "severo", "texto": "Instável", "fg": "#991b1b", "bg": "#fee2e2"}
    return {"classe": "instavel", "texto": "Instável", "fg": "#9a3412", "bg": "#ffedd5"}


def estabilidade_publico(ec: dict, gf: dict) -> str:
    """Resumo para o público a partir dos dois modelos."""
    if "severo" in (ec["classe"], gf["classe"]):
        return "Risco de temporal"
    if ec["classe"] == gf["classe"] == "estavel":
        return "Tempo estável"
    if ec["classe"] != "estavel" and gf["classe"] != "estavel":
        return "Tempo instável, com chuva"
    return "Pode haver chuva"


# Faixas de cor das tabelas técnicas
def faixa_bioclimatica(v: float) -> tuple[str, str]:
    if v >= 46.0: return "#6b21a8", "#ffffff"
    if v >= 38.0: return "#dc2626", "#ffffff"
    if v >= 34.0: return "#ea580c", "#ffffff"
    if v >= 28.0: return "#facc15", "#111111"
    if v >= 12.0: return "#74c476", "#111111"
    if v >= 6.0: return "#6baed6", "#111111"
    if v >= 0.0: return "#3182bd", "#ffffff"
    return "#08519c", "#ffffff"


def faixa_ibutg(v: float) -> tuple[str, str]:
    if v >= 33.0: return "#6b21a8", "#ffffff"
    if v >= 30.0: return "#dc2626", "#ffffff"
    if v >= 28.0: return "#ea580c", "#ffffff"
    if v >= 24.0: return "#facc15", "#111111"
    return "#74c476", "#111111"
