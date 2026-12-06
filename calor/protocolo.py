# -*- coding: utf-8 -*-
"""Lógica do Protocolo de Calor de Porto Alegre (Temporada 2026/2027).

Regras operacionais com gatilhos em horas consecutivas, trava diária e memória multidiária:
1. Nível base de cada dia (24h completas, 00h–23h) pela UTCI do consenso multimodelo
   (média ECMWF + GFS), exigindo horas consecutivas e filtro noturno (00h–06h) para
   Calor Nível 2 e Calor Nível 3.
1b. Persistência de Calor Nível 2: com madrugada amena (mínima entre 20 e 22 °C),
   o Calor Nível 2 só vale a partir do 2º dia seguido de calor; com madrugada quente
   (≥ 22 °C), vale já no 1º dia.
1c. Atenuação de Calor Nível 3 para Calor Nível 2: calor forte pontual (UTCI ≥ 34 °C
   por até 3 horas consecutivas, pico < 36,5 °C) com recuperação noturna profunda
   (mínima < 18,5 °C) é rebaixado para Calor Nível 2.
2. Rampa antecipatória: dia em Calor Nível 1 vira Calor Nível 2 se o dia seguinte for
   Calor Nível 3 ou superior e a UTCI máxima do dia for ≥ 30 °C.
3. Acúmulo cumulativo:
   - 3 dias seguidos em Calor Nível 3+, se o 4º dia também for Calor Nível 3 → Calor Nível 4;
   - 3 dias seguidos em Calor Nível 4+, se o 4º dia também for Calor Nível 4 → Calor Nível 5.
   Se o dia seguinte tiver nível mais baixo, o acúmulo é interrompido e não se aplica.
   (Dias seguidos em Calor Nível 2 permanecem em Calor Nível 2.)
4. Rescaldo: depois de um dia em Calor Nível 3 ou superior, um dia que cairia para
   Calor Nível 1 permanece em Calor Nível 2.
5. Trava diária anti-retroatividade:
   - Horas passadas (hora < hora_atual) de Hoje são congeladas no estado para que
     rodadas novas dos modelos não reescrevam o passado;
   - O nível já emitido para Hoje nunca é rebaixado ao longo do dia, e só pode subir
     se ainda houver horas críticas no presente/futuro (hora >= hora_atual).
Por fim, o horário crítico é recalculado para o nível final do dia.
"""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

NIVEIS = {
    1: {
        "nome": "Calor Nível 1",
        "cor_fg": "#15803d",
        "cor_bg": "#dcfce7",
        "acao": "Atividades físicas e trabalhos livres",
        "publico": ["Rotina habitual.", "Beba água ao longo do dia."],
        "quando": (
            "Sem calor relevante, ou calor durante o dia seguido de noite fresca "
            "(mínima abaixo de 20 °C)."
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
            "Sensação térmica de 32 °C ou mais por 4 horas consecutivas ou de 28 °C por "
            "7 horas consecutivas (com madrugada quente ≥ 22 °C ou a partir do 2º dia "
            "seguido), calor forte breve atenuado por madrugada fria (mínima abaixo de "
            "18,5 °C), preparação antes de Calor Nível 3 ou superior, ou rescaldo após "
            "dia em Calor Nível 3 ou superior."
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
            "Sensação térmica de 34 °C ou mais por 3 horas consecutivas ou mais "
            "(sem resfriamento noturno suficiente)."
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
            "Sensação térmica de 38 °C ou mais por 3 horas consecutivas ou mais, ou após "
            "3 dias seguidos em Calor Nível 3 mantendo condição de Calor Nível 3 no 4º dia."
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
            "Sensação térmica de 46 °C ou mais por 2 horas consecutivas ou mais, ou após "
            "3 dias seguidos em Calor Nível 4 mantendo condição de Calor Nível 4 no 4º dia."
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
    """Maior sequência de horas consecutivas (h == h_ant + 1) em que `condicao` é True."""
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


def avaliar_dia(
    dia: pd.DataFrame,
    tmin_noite_fixa: float | None = None,
) -> dict:
    """
    Nível base de um dia a partir do consenso multimodelo
    (colunas UTCI_MME, WBGT_MME, T2M_MME, time).
    """
    dia_ord = dia.sort_values("time")
    utci = dia_ord["UTCI_MME"].to_numpy(dtype=np.float64)
    wbgt = dia_ord["WBGT_MME"].to_numpy(dtype=np.float64)
    t2m = dia_ord["T2M_MME"].to_numpy(dtype=np.float64)
    horas = pd.to_datetime(dia_ord["time"]).dt.hour.to_numpy()
    niveis_h = nivel_horario(utci)

    horas_unicas = int(len(np.unique(horas)))
    dia_completo_24h = horas_unicas >= 24

    h_n5_consec = _max_horas_consecutivas(niveis_h == 5, horas)
    h_n4_consec = _max_horas_consecutivas(niveis_h >= 4, horas)
    h_n3_consec = _max_horas_consecutivas(niveis_h >= 3, horas)
    h_n2_consec = _max_horas_consecutivas(niveis_h >= 2, horas)
    h_32_consec = _max_horas_consecutivas(utci >= 32.0, horas)

    h_n5 = int(np.sum(niveis_h == 5))
    h_n4 = int(np.sum(niveis_h >= 4))
    h_n3 = int(np.sum(niveis_h >= 3))
    h_n2 = int(np.sum(niveis_h >= 2))
    h_32 = int(np.sum(utci >= 32.0))

    pico_utci = float(np.max(utci))
    pico_temp = float(np.max(t2m))
    pico_ibutg = float(np.max(wbgt))

    noite = (horas >= 0) & (horas <= 6)
    madrugada_presente = bool(noite.any())

    if tmin_noite_fixa is not None and np.isfinite(tmin_noite_fixa):
        tmin_noite = float(tmin_noite_fixa)
        madrugada_valida = True
    elif madrugada_presente:
        tmin_noite = float(np.min(t2m[noite]))
        madrugada_valida = True
    else:
        tmin_noite = float(np.min(t2m))
        madrugada_valida = False

    noite_quente = madrugada_valida and (tmin_noite >= 22.0)
    recuperacao_plena = madrugada_valida and (tmin_noite < 20.0)
    recuperacao_profunda = madrugada_valida and (tmin_noite < 18.5)
    carga_n2 = (h_32_consec >= 4) or (h_n2_consec >= 7)
    tipo_n2 = None

    if h_n5_consec >= 2:
        nivel = 5
        gatilho = f"UTCI ≥46°C por {h_n5_consec}h consecutivas (≥2h)"
        motivo = f"Sensação térmica de 46 °C ou mais por {h_n5_consec} horas consecutivas."
    elif h_n4_consec >= 3:
        nivel = 4
        gatilho = f"UTCI ≥38°C por {h_n4_consec}h consecutivas (≥3h)"
        motivo = f"Sensação térmica de 38 °C ou mais por {h_n4_consec} horas consecutivas."
    elif h_n3_consec >= 3:
        n3_marginal = (h_n3_consec <= 3) and (pico_utci < 36.5)

        if recuperacao_profunda and n3_marginal:
            nivel = 2
            tipo_n2 = "atenuado_de_n3"
            gatilho = (
                f"Calor Nível 3 atenuado para Calor Nível 2: madrugada fria "
                f"({tmin_noite:.1f}°C <18.5°) compensa pico breve"
            )
            motivo = (
                f"Calor forte à tarde ({h_n3_consec}h consecutivas com sensação ≥34 °C), "
                f"mas a madrugada bem fria (mínima de {tmin_noite:.0f} °C) permitiu "
                "excelente recuperação física."
            )
        else:
            nivel = 3
            gatilho = f"UTCI ≥34°C por {h_n3_consec}h consecutivas (≥3h)"
            motivo = f"Sensação térmica de 34 °C ou mais por {h_n3_consec} horas consecutivas."
    elif carga_n2:
        if recuperacao_plena:
            nivel = 1
            gatilho = f"Calor Nível 2 atenuado por noite fresca ({tmin_noite:.1f}°C <20°)"
            motivo = (
                f"Calor durante o dia, mas a madrugada fresca (mínima de {tmin_noite:.0f} °C) "
                "ajuda o corpo a se recuperar."
            )
        elif noite_quente:
            nivel = 2
            gatilho = (
                f"Calor Nível 2: noite quente ({tmin_noite:.1f}°C) + "
                f"calor ({h_32_consec}h consec. ≥32° | {h_n2_consec}h consec. ≥28°)"
            )
            motivo = f"Calor durante o dia e madrugada quente (mínima de {tmin_noite:.0f} °C)."
            tipo_n2 = "noite_quente"
        else:
            nivel = 2
            gatilho = (
                f"Calor Nível 2 potencial ({h_32_consec}h consec. ≥32° | "
                f"{h_n2_consec}h consec. ≥28°)"
            )
            motivo = (
                f"Calor prolongado: sensação térmica de 28 °C ou mais por "
                f"{h_n2_consec} horas consecutivas."
            )
            tipo_n2 = "potencial"
    else:
        nivel = 1
        gatilho = "Calor Nível 1 (Carga consecutiva insuficiente para Calor Nível 2)"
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
        "madrugada_valida": madrugada_valida,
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
    """Rampa antecipatória, acúmulo cumulativo (N3→N4 e N4→N5) e rescaldo."""
    hist = [dict(h) for h in (historico_anterior or [])]
    n_hist = len(hist)
    serie = hist + diagnosticos
    n = len(serie)

    brutos = [d["nivel"] for d in serie]

    # Passo 1b: persistência de Calor Nível 2 com madrugada amena (não altera histórico)
    for i in range(n_hist, n):
        d = serie[i]
        if d.get("tipo_n2") == "potencial" and not (i > 0 and brutos[i - 1] >= 2):
            d.update(
                nivel=1,
                gatilho=(
                    f"Calor Nível 2 potencial: 1º dia com madrugada amena "
                    f"({d['tmin_noite']:.1f}°C); aguarda persistência"
                ),
                motivo=(
                    f"Calor prolongado, mas é o 1º dia e a madrugada é amena "
                    f"(mínima de {d['tmin_noite']:.0f} °C). "
                    "Se o calor continuar amanhã, sobe para Calor Nível 2."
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
# Congelamento de horas passadas e trava diária anti-retroatividade
# --------------------------------------------------------------------------------------

def carregar_estado_diario(caminho: Path | str | None) -> dict[str, Any]:
    """Carrega o estado persistido dos níveis travados e séries horárias por data."""
    if not caminho:
        return {"dias": {}}
    p = Path(caminho)
    if not p.exists():
        return {"dias": {}}
    try:
        dados = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(dados, dict) and isinstance(dados.get("dias"), dict):
            return dados
    except (OSError, ValueError, TypeError):
        pass
    return {"dias": {}}


def salvar_estado_diario(
    caminho: Path | str | None,
    estado: dict[str, Any],
    hoje_iso: str,
    manter_dias: int = 7,
) -> None:
    """Persiste o estado diário em JSON, podando datas antigas."""
    if not caminho:
        return
    p = Path(caminho)
    limite = (date.fromisoformat(hoje_iso) - timedelta(days=manter_dias)).isoformat()
    dias_filtrados = {
        k: v for k, v in (estado.get("dias") or {}).items()
        if k >= limite
    }
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({"dias": dias_filtrados}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _congelar_horas_passadas(
    sub_hoje: pd.DataFrame,
    salvo_hoje: dict[str, Any] | None,
    hora_atual: int | None,
) -> pd.DataFrame:
    """
    Preserva os valores horários já consolidados para horas passadas (hora < hora_atual)
    de Hoje, impedindo que rodadas novas dos modelos alterem retroativamente o passado.
    """
    if hora_atual is None or not salvo_hoje:
        return sub_hoje
    serie_salva = salvo_hoje.get("serie_horaria")
    if not isinstance(serie_salva, dict) or not serie_salva:
        return sub_hoje

    df_out = sub_hoje.copy()
    horas_df = pd.to_datetime(df_out["time"]).dt.hour
    for h_str, vals in serie_salva.items():
        try:
            h_int = int(h_str)
        except (TypeError, ValueError):
            continue
        if h_int >= hora_atual:
            continue
        mask = horas_df == h_int
        if mask.any() and isinstance(vals, dict):
            for col in ("UTCI_MME", "T2M_MME", "WBGT_MME"):
                if col in vals and vals[col] is not None:
                    df_out.loc[mask, col] = float(vals[col])
    return df_out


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
    Trava diária anti-retroatividade:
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


def executar_protocolo_completo(
    df: pd.DataFrame,
    hoje_iso: str,
    caminho_estado: Path | str | None = None,
    dias_historico: int = 4,
    permitir_upgrade_intradiario: bool = True,
    hora_atual: int | None = None,
    min_horas_futuras_upgrade: int = 2,
) -> list[dict]:
    """
    Pipeline completo recomendado para o painel:
    1. Congela horas passadas (hora < hora_atual) de Hoje com o cache salvo,
       impedindo que rodadas novas alterem retroativamente a tarde já ocorrida.
    2. Preserva `tmin_noite` e níveis consolidados dos últimos `dias_historico` dias.
    3. Aplica `aplicar_regras_multidiarias` com o histórico recente.
    4. Aplica `aplicar_trava_diaria` a Hoje (nunca rebaixa e só sobe se o calor
       crítico ainda tiver >= `min_horas_futuras_upgrade` horas a partir de `hora_atual`).
    """
    if df.empty:
        return []

    df_ord = df.copy()
    df_ord["time"] = pd.to_datetime(df_ord["time"])
    df_ord = df_ord.sort_values("time")
    df_ord["_data_iso"] = df_ord["time"].dt.strftime("%Y-%m-%d")

    hoje_dt = date.fromisoformat(hoje_iso)
    inicio_hist_iso = (hoje_dt - timedelta(days=dias_historico)).isoformat()

    estado = carregar_estado_diario(caminho_estado)
    dias_salvos: dict[str, dict] = estado.setdefault("dias", {})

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
            sub = _congelar_horas_passadas(sub, salvo, hora_atual)

        tmin_fixa = (
            float(salvo["tmin_noite"])
            if (salvo is not None and salvo.get("madrugada_valida") and "tmin_noite" in salvo)
            else None
        )
        diag = avaliar_dia(sub, tmin_noite_fixa=tmin_fixa)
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
                "madrugada_valida": bool(d.get("madrugada_valida", True)),
                "tipo_n2": d.get("tipo_n2"),
                "pico_utci": float(d["pico_utci"]),
            }
            if data_d == hoje_iso:
                serie_h = _extrair_serie_horaria(d)
                if serie_h:
                    registro["serie_horaria"] = serie_h
            dias_salvos[data_d] = registro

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
