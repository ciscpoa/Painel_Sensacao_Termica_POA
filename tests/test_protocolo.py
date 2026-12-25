"""Testes dos gatilhos do protocolo com dias sintéticos (24 horas cada)."""
import numpy as np
import pandas as pd
import pytest

from calor import indices, protocolo


def dia(utci_pico=20.0, horas_pico=0, base=20.0, tmin_noite=18.0, data="2026-12-01"):
    """Dia com UTCI = base e `horas_pico` horas consecutivas (a partir das 12h) em `utci_pico`; madrugada com tmin_noite."""
    tempo = pd.date_range(f"{data} 00:00", periods=24, freq="h", tz="America/Sao_Paulo")
    utci = np.full(24, base, dtype=float)
    utci[12:12 + horas_pico] = utci_pico
    t2m = np.full(24, 25.0, dtype=float)
    t2m[0:7] = tmin_noite
    return pd.DataFrame({"time": tempo, "UTCI_MME": utci, "T2M_MME": t2m, "WBGT_MME": np.full(24, 24.0)})


# Cada nível exige horas no dia acima do limiar:
# Calor Nível 5: ≥2 h ≥46 °C; Calor Nível 4: ≥3 h ≥38 °C; Calor Nível 3: ≥3 h ≥34 °C.
# O pico de 37 °C testa o gatilho padrão de Calor Nível 3, fora da atenuação para Calor Nível 2.
@pytest.mark.parametrize(
    "pico,horas,nivel",
    [
        (46.0, 2, 5),
        (46.0, 1, 1),
        (46.5, 3, 5),
        (45.5, 3, 4),
        (39.0, 3, 4),
        (39.0, 2, 1),
        (37.0, 3, 3),
        (35.0, 2, 1),
    ],
)
def test_niveis_por_horas_de_utci(pico, horas, nivel):
    assert protocolo.avaliar_dia(dia(pico, horas, tmin_noite=18.0))["nivel"] == nivel


def test_horas_nao_consecutivas_tambem_ativam_gatilho():
    # 3 horas não consecutivas >= 34 °C (11h, 13h, 15h) ativam Calor Nível 3
    df_n3_alt = dia(20.0, 0, tmin_noite=21.0).copy()
    for h in (11, 13, 15):
        df_n3_alt.loc[df_n3_alt["time"].dt.hour == h, "UTCI_MME"] = 35.0
    res_n3 = protocolo.avaliar_dia(df_n3_alt)
    assert res_n3["horas_n3"] == 3
    assert res_n3["horas_n3_consec"] == 1
    assert res_n3["nivel"] == 3

    # 7 horas não consecutivas >= 28 °C ativam Calor Nível 2
    df_n2_alt = dia(20.0, 0, tmin_noite=22.5).copy()
    for h in (9, 10, 11, 13, 14, 15, 17):
        df_n2_alt.loc[df_n2_alt["time"].dt.hour == h, "UTCI_MME"] = 29.0
    res_n2 = protocolo.avaliar_dia(df_n2_alt)
    assert res_n2["horas_n2"] == 7
    assert res_n2["horas_n2_consec"] == 3
    assert res_n2["nivel"] == 2


def test_atenuacao_de_nivel3_com_madrugada_fria():
    # Com todas as salvaguardas presentes, o Calor Nível 3 marginal é atenuado para Calor Nível 2.
    atenuado = protocolo.avaliar_dia(dia(35.0, 3, tmin_noite=18.0))
    assert atenuado["nivel"] == 2
    assert atenuado["tipo_n2"] == "atenuado_de_n3"
    assert "Calor Nível 3 atenuado" in atenuado["gatilho"]

    # Sem qualquer uma das salvaguardas, o dia permanece em Calor Nível 3.
    assert protocolo.avaliar_dia(dia(35.0, 3, tmin_noite=18.5))["nivel"] == 3  # madrugada não profunda
    assert protocolo.avaliar_dia(dia(36.5, 3, tmin_noite=18.0))["nivel"] == 3  # pico não marginal
    assert protocolo.avaliar_dia(dia(35.0, 4, tmin_noite=18.0))["nivel"] == 3  # exposição acima de 3 h

    ibutg_alto = dia(35.0, 3, tmin_noite=18.0)
    ibutg_alto["WBGT_MME"] = 28.0
    assert protocolo.avaliar_dia(ibutg_alto)["nivel"] == 2  # o IBUTG não interfere na classificação


def test_nivel2_noite_quente_e_noite_fresca():
    calor = dict(utci_pico=33.0, horas_pico=4)  # 4 h consecutivas >=32 °C: carga de Calor Nível 2
    assert protocolo.avaliar_dia(dia(**calor, tmin_noite=23.0))["nivel"] == 2   # noite quente: N2
    assert protocolo.avaliar_dia(dia(**calor, tmin_noite=21.0))["nivel"] == 2   # noite intermediária: N2
    d = protocolo.avaliar_dia(dia(**calor, tmin_noite=19.0))                    # noite fresca: atenuado
    assert d["nivel"] == 1 and "noite fresca" in d["gatilho"]


def test_nivel2_por_exposicao_prolongada():
    assert protocolo.avaliar_dia(dia(29.0, 7, tmin_noite=21.0))["nivel"] == 2   # >=28 °C por 7 h consecutivas
    assert protocolo.avaliar_dia(dia(29.0, 6, tmin_noite=21.0))["nivel"] == 1   # 6 h não basta


def test_nomenclatura_padronizada_e_faixa_46():
    proibidos = ("normalidade", "atenção", "alerta", "perigo", "emergência")
    for nivel in range(1, 6):
        info = protocolo.NIVEIS[nivel]
        assert info["nome"] == f"Calor Nível {nivel}"
        texto = f"{info['nome']} {info['acao']} {info['quando']}".lower()
        assert not any(p in texto for p in proibidos)

    # Nível 4 não cita mais acúmulo de dias em Nível 3
    assert "3 dias seguidos" not in protocolo.NIVEIS[4]["quando"].lower()
    assert protocolo.faixa_bioclimatica(46.0) == ("#6b21a8", "#ffffff")
    assert protocolo.faixa_bioclimatica(45.9) == ("#dc2626", "#ffffff")


def test_madrugada_ausente_nao_simula_noite_quente():
    # Se a série tiver apenas horas da tarde (sem 00h-06h), não deve marcar noite quente.
    df_tarde = dia(33.0, 4, tmin_noite=18.0).iloc[10:].copy()
    res = protocolo.avaliar_dia(df_tarde)
    assert res["madrugada_valida"] is False
    assert res["noite_quente"] is False
    assert res["dia_completo_24h"] is False


def test_apresentacao_cientifica_do_indice_uv():
    # OMS: inteiro mais próximo (empates para cima) e categorias pelo valor apresentado.
    assert [protocolo.apresentar_indice_uv(v) for v in (0.0, 2.49, 2.5, 5.49, 5.5, 10.5, 11.0)] == [0, 2, 3, 5, 6, 11, 11]
    assert [protocolo.nivel_indice_uv(v)["nome"] for v in (0.0, 2.5, 5.5, 7.5, 10.5)] == [
        "Baixo", "Moderado", "Alto", "Muito alto", "Extremo"]
    assert protocolo.apresentar_indice_uv(None) is None
    assert protocolo.nivel_indice_uv(np.nan) is None


def _diags(niveis, picos=None, tipos=None):
    picos = picos or [30.0] * len(niveis)
    tipos = tipos or [None] * len(niveis)
    return [{"nivel": n, "pico_utci": p, "gatilho": "", "motivo": "", "tipo_n2": t, "tmin_noite": 21.0}
            for n, p, t in zip(niveis, picos, tipos)]


def test_persistencia_do_nivel2_com_madrugada_amena():
    # madrugada amena (20–22 °C) em exposição prolongada: Calor Nível 2 só vale a partir do 2º dia seguido
    r = protocolo.aplicar_regras_multidiarias(_diags([2, 2, 2], tipos=["potencial"] * 3))
    assert [d["nivel"] for d in r] == [1, 2, 2] and "aguarda persistência" in r[0]["gatilho"]
    # carga diurna forte (>= 32 °C por >= 4h) ou madrugada quente (>= 22 °C): vale já no 1º dia
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([2], tipos=["carga_forte"]))] == [2]
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([2], tipos=["noite_quente"]))] == [2]
    # dia anterior sem calor: o potencial não se confirma
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([1, 2], tipos=[None, "potencial"]))] == [1, 1]


def test_horario_critico_do_nivel_final():
    # Sem rampa antecipatória: dia com UTCI 31 °C por 3 h permanece em N1 sem janela crítica
    hoje = protocolo.avaliar_dia(dia(31.0, 3, tmin_noite=18.0, data="2026-12-01"))
    amanha = protocolo.avaliar_dia(dia(35.0, 4, tmin_noite=18.0, data="2026-12-02"))
    assert hoje["nivel"] == 1 and hoje["janela_ini"] is None
    r = protocolo.aplicar_regras_multidiarias([hoje, amanha])
    assert r[0]["nivel"] == 1 and r[0]["janela_ini"] is None
    assert r[1]["nivel"] == 3 and (r[1]["janela_ini"], r[1]["janela_fim"]) == (12, 16)

    # Sem acúmulo N3 -> N4: 4 dias em N3 permanecem em N3 com janela 12h–15h
    serie_n3 = [
        protocolo.avaliar_dia(dia(37.0, 3, tmin_noite=22.0, data=f"2026-12-0{d}"))
        for d in (1, 2, 3, 4)
    ]
    r_n3 = protocolo.aplicar_regras_multidiarias(serie_n3)
    assert r_n3[3]["nivel"] == 3 and (r_n3[3]["janela_ini"], r_n3[3]["janela_fim"]) == (12, 15)

    # Em acúmulo N4 -> N5 no 4º dia, a janela crítica acompanha as horas mais críticas
    serie_n4 = [
        protocolo.avaliar_dia(dia(39.0, 3, tmin_noite=22.0, data=f"2026-12-0{d}"))
        for d in (1, 2, 3, 4)
    ]
    r_n5 = protocolo.aplicar_regras_multidiarias(serie_n4)
    assert r_n5[3]["nivel"] == 5 and (r_n5[3]["janela_ini"], r_n5[3]["janela_fim"]) == (12, 15)


def test_fator_area_projetada_jendritzky():
    # fp = 0,308·cos[h·(0,998 − h²/50000)], h em graus
    assert float(indices.fator_area_projetada(60.0)) == pytest.approx(0.308 * np.cos(np.radians(30 * (0.998 - 900 / 50000))), abs=1e-9)
    assert float(indices.fator_area_projetada(0.0)) == pytest.approx(0.0785, abs=0.001)


def test_sem_rampa_antecipatoria():
    # Dias sem carga suficiente não sobem de nível apenas por previsão de Nível 3 no dia seguinte
    r = protocolo.aplicar_regras_multidiarias(_diags([1, 3], picos=[31.0, 36.0]))
    assert [d["nivel"] for d in r] == [1, 3]


def test_acumulo_sem_rescaldo():
    # Dias em Calor Nível 2 e Calor Nível 3 permanecem no próprio nível (sem acúmulo N2->N3 nem N3->N4)
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([2, 2, 2, 2, 2]))] == [2, 2, 2, 2, 2]
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([3, 3, 3, 3]))] == [3, 3, 3, 3]
    # 3 dias em N4 + 4º dia em N4 -> N5
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([4, 4, 4, 4]))] == [4, 4, 4, 5]

    # Se no dia seguinte o nível for menor, a lógica de acúmulo não se aplica
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([3, 3, 3, 2]))] == [3, 3, 3, 2]
    assert [d["nivel"] for d in protocolo.aplicar_regras_multidiarias(_diags([4, 4, 4, 3]))] == [4, 4, 4, 3]

    # Sem rescaldo após dia em Calor Nível 3+: dia subsequente sem carga térmica permanece em Nível 1
    r = protocolo.aplicar_regras_multidiarias(_diags([3, 1], picos=[36.0, 25.0]))
    assert [d["nivel"] for d in r] == [3, 1]


def test_nivel2_carga_forte_e_noite_seguinte():
    # Cenário equivalente a tardes com >= 32 °C por >= 4h (2h >= 34 °C, sem atingir N3)
    d1 = dia(32.5, 5, tmin_noite=21.0, data="2026-12-01")
    d1.loc[d1["time"].dt.hour.isin([13, 14]), "UTCI_MME"] = 35.0

    # Noite seguinte amena (21 °C, sem recuperação < 20 °C): aciona Nível 2 já no 1º dia
    d2_amena = dia(25.0, 0, tmin_noite=21.0, data="2026-12-02")
    res_n2 = protocolo.executar_protocolo_completo(
        pd.concat([d1, d2_amena], ignore_index=True), "2026-12-01"
    )
    assert res_n2[0]["nivel"] == 2
    assert res_n2[0]["tipo_n2"] == "carga_forte"

    # Noite seguinte fresca (19 °C < 20 °C): permite recuperação física e atenua para Nível 1
    d2_fresca = dia(25.0, 0, tmin_noite=19.0, data="2026-12-02")
    res_n1 = protocolo.executar_protocolo_completo(
        pd.concat([d1, d2_fresca], ignore_index=True), "2026-12-01"
    )
    assert res_n1[0]["nivel"] == 1
    assert "noite seguinte" in res_n1[0]["gatilho"]


def test_trava_diaria_e_memoria_multidiaria(tmp_path):
    estado_path = tmp_path / "estado_protocolo.json"
    datas = ("2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05")
    df_4d = pd.concat(
        [dia(37.0, 3, tmin_noite=22.0, data=d) for d in datas[:-1]]
        + [dia(39.0, 3, tmin_noite=22.0, data="2026-12-05")],
        ignore_index=True,
    )

    # 1) Manhã de 2026-12-05: Nível 4 direto (3h >= 38 °C)
    res_manha = protocolo.executar_protocolo_completo(
        df_4d, "2026-12-05", caminho_estado=estado_path
    )
    assert res_manha[0]["nivel"] == 4

    # 2) Tarde de 2026-12-05: duas rodadas seguidas com redução da previsão (cairia para N1).
    #    A trava mantém N4, não duplica o sufixo em `gatilho` e mantém `motivo` transparente.
    df_tarde_fria = pd.concat(
        [dia(37.0, 3, tmin_noite=22.0, data=d) for d in datas[:-1]]
        + [dia(24.0, 0, tmin_noite=18.0, data="2026-12-05").iloc[12:]],
        ignore_index=True,
    )
    res_tarde_1 = protocolo.executar_protocolo_completo(
        df_tarde_fria, "2026-12-05", caminho_estado=estado_path
    )
    res_tarde_2 = protocolo.executar_protocolo_completo(
        df_tarde_fria, "2026-12-05", caminho_estado=estado_path
    )
    assert res_tarde_1[0]["nivel"] == 4 and res_tarde_1[0]["travado_de"] == 1
    assert res_tarde_2[0]["nivel"] == 4 and res_tarde_2[0]["travado_de"] == 1
    assert res_tarde_2[0]["gatilho"].count("[trava diária") == 1
    assert "mantido pela trava diária" in res_tarde_2[0]["motivo"]

    # 3) Tarde com agravamento extremo (>=46 °C por 2h): trava permite subir para N5
    df_tarde_extrema = pd.concat(
        [dia(37.0, 3, tmin_noite=22.0, data=d) for d in datas[:-1]]
        + [dia(46.5, 2, tmin_noite=22.0, data="2026-12-05")],
        ignore_index=True,
    )
    res_extrema = protocolo.executar_protocolo_completo(
        df_tarde_extrema, "2026-12-05", caminho_estado=estado_path
    )
    assert res_extrema[0]["nivel"] == 5


def test_trava_inicia_na_run_das_09h(tmp_path):
    estado_path = tmp_path / "estado_protocolo.json"
    data = "2026-12-25"

    # 03h (pré-referência): previsão dá Nível 4, mas a trava ainda NÃO ativa
    r_03h = protocolo.executar_protocolo_completo(
        dia(39.0, 3, tmin_noite=22.0, data=data), data, caminho_estado=estado_path, hora_atual=3
    )
    assert r_03h[0]["nivel"] == 4
    assert r_03h[0]["trava_ativa"] is False
    assert "pré-referência" in r_03h[0]["gatilho"]

    # 06h (pré-referência): previsão recua para Nível 3 -> desce livremente sem trava
    r_06h = protocolo.executar_protocolo_completo(
        dia(35.0, 3, tmin_noite=22.0, data=data), data, caminho_estado=estado_path, hora_atual=6
    )
    assert r_06h[0]["nivel"] == 3
    assert r_06h[0]["trava_ativa"] is False
    assert r_06h[0]["travado_de"] is None

    # 09h (run de referência): fixa e trava o nível atual (Nível 2)
    r_09h = protocolo.executar_protocolo_completo(
        dia(33.0, 4, tmin_noite=22.0, data=data), data, caminho_estado=estado_path, hora_atual=9
    )
    assert r_09h[0]["nivel"] == 2
    assert r_09h[0]["trava_ativa"] is True
    assert r_09h[0]["hora_referencia_trava"] == 9
    assert r_09h[0]["travado_de"] is None

    # 12h e 15h (pós-referência): mesmo com queda para N1, a trava mantém N2 sem duplicar texto
    df_frio = dia(24.0, 0, tmin_noite=18.0, data=data)
    r_12h = protocolo.executar_protocolo_completo(
        df_frio, data, caminho_estado=estado_path, hora_atual=12
    )
    r_15h = protocolo.executar_protocolo_completo(
        df_frio, data, caminho_estado=estado_path, hora_atual=15
    )
    assert r_12h[0]["nivel"] == 2 and r_12h[0]["travado_de"] == 1
    assert r_15h[0]["nivel"] == 2 and r_15h[0]["travado_de"] == 1
    assert r_15h[0]["gatilho"].count("[trava diária") == 1
    assert "mantido pela trava diária" in r_15h[0]["motivo"]


def test_futuros_sem_trava_refletem_previsao_atual(tmp_path):
    estado_path = tmp_path / "estado_protocolo.json"
    d0_quente = dia(39.0, 3, tmin_noite=22.0, data="2026-12-18")
    d1_quente = dia(39.0, 3, tmin_noite=22.0, data="2026-12-19")

    # Rodada 1: Hoje e D+1 em Calor Nível 4
    r1 = protocolo.executar_protocolo_completo(
        pd.concat([d0_quente, d1_quente], ignore_index=True),
        "2026-12-18",
        caminho_estado=estado_path,
        confirmacoes_rebaixamento_futuros=2,
    )
    assert r1[0]["nivel"] == 4 and r1[1]["nivel"] == 4

    # Rodada 2: previsão esfria. Hoje mantém N4 pela trava diária, mas D+1 cai direto para N3.
    d0_frio = dia(24.0, 0, tmin_noite=18.0, data="2026-12-18")
    d1_n3 = dia(35.0, 5, tmin_noite=22.0, data="2026-12-19")
    d1_n3.loc[d1_n3["time"].dt.hour == 12, "UTCI_MME"] = 37.0

    r2 = protocolo.executar_protocolo_completo(
        pd.concat([d0_frio, d1_n3], ignore_index=True),
        "2026-12-18",
        caminho_estado=estado_path,
        confirmacoes_rebaixamento_futuros=2,
    )
    assert r2[0]["nivel"] == 4 and r2[0]["travado_de"] == 1
    assert r2[1]["nivel"] == 3 and r2[1].get("travado_de") is None


def test_suavizacao_time_lagged_ensemble(tmp_path):
    estado_path = tmp_path / "estado_protocolo.json"
    d0 = dia(22.0, 0, tmin_noite=18.0, data="2026-12-01")

    # Rodada 1: D+1 sem pico forte (26 °C)
    d1_r1 = dia(26.0, 3, tmin_noite=19.0, data="2026-12-02")
    protocolo.executar_protocolo_completo(
        pd.concat([d0, d1_r1], ignore_index=True),
        "2026-12-01",
        caminho_estado=estado_path,
        suavizar_rodadas=True,
    )

    # Rodada 2: D+1 salta isoladamente para 35 °C; a ponderação 0,65/0,35 amortece o pico para ~31,85 °C
    d1_r2 = dia(35.0, 3, tmin_noite=19.0, data="2026-12-02")
    r2 = protocolo.executar_protocolo_completo(
        pd.concat([d0, d1_r2], ignore_index=True),
        "2026-12-01",
        caminho_estado=estado_path,
        suavizar_rodadas=True,
    )
    assert r2[1]["pico_utci"] == pytest.approx(0.65 * 35.0 + 0.35 * 26.0, abs=0.05)
    assert r2[1]["nivel"] == 1


def test_nao_sobe_de_nivel_a_noite_por_calor_passado(tmp_path):
    estado_path = tmp_path / "estado_protocolo.json"
    # Manhã (08h): previsão do dia dá Calor Nível 2 (4h em 33 °C das 12h às 15h)
    df_manha = dia(33.0, 4, tmin_noite=22.0, data="2026-12-05")
    res_08h = protocolo.executar_protocolo_completo(
        df_manha, "2026-12-05", caminho_estado=estado_path, hora_atual=8
    )
    assert res_08h[0]["nivel"] == 2

    # Noite (21h): nova rodada reescreve 12h–15h para 36 °C (Nível 3 no passado).
    # Tanto o congelamento horário quanto o filtro de horas futuras mantêm Nível 2.
    df_noite = dia(36.0, 4, tmin_noite=22.0, data="2026-12-05")
    res_21h = protocolo.executar_protocolo_completo(
        df_noite, "2026-12-05", caminho_estado=estado_path, hora_atual=21
    )
    assert res_21h[0]["nivel"] == 2


def test_trava_permite_upgrade_quando_calor_ainda_e_futuro():
    estado_n2 = {"data": "2026-12-05", "nivel": 2, "gatilho": "N2", "motivo": "Calor"}
    diag_n3 = protocolo.avaliar_dia(dia(36.0, 4, tmin_noite=22.0, data="2026-12-05"))  # 12h–15h >= 34 °C

    # Às 21h (0h restantes >= 21h), a trava bloqueia a subida retroativa
    bloqueado = protocolo.aplicar_trava_diaria(
        "2026-12-05", diag_n3, estado_n2, hora_atual=21, min_horas_futuras_upgrade=2
    )
    assert bloqueado["nivel"] == 2
    assert bloqueado["travado_de"] == 3
    assert "mantido pela trava diária" in bloqueado["motivo"]

    # Às 10h (4h futuras >= 10h), o calor ainda vai acontecer e a trava permite subir para Nível 3
    escalonado = protocolo.aplicar_trava_diaria(
        "2026-12-05", diag_n3, estado_n2, hora_atual=10, min_horas_futuras_upgrade=2
    )
    assert escalonado["nivel"] == 3
    assert escalonado["travado_de"] is None


def test_indices_valores_de_referencia():
    # UTCI: exemplo da documentação da pythermalcomfort (Ta = Tmrt = 25 °C, vento 1 m/s, UR 50%) = 24,6 °C
    assert float(indices.utci(25.0, 25.0, 1.0, 50.0)) == pytest.approx(24.6, abs=0.1)
    assert indices.utci(np.array([30.0, 35.0]), np.array([30.0, 50.0]), np.array([0.1, 25.0]), np.array([50.0, 50.0])).shape == (2,)
