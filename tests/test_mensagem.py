"""Testes da mensagem "Calor e trabalho na rua" com previsões sintéticas."""
from datetime import date

import pytest

from calor import mensagem


def previsao_sintetica(perfis: dict[str, list[float]], niveis: dict[str, int] | None = None) -> dict:
    """Monta um previsao.json mínimo: um perfil horário de UTCI (24 valores) por data."""
    niveis = niveis or {}
    tempo, sensacao, dias = [], [], []
    for data, valores in perfis.items():
        assert len(valores) == 24
        tempo += [f"{data}T{h:02d}:00" for h in range(24)]
        sensacao += valores
        hmax = max(range(24), key=lambda h: valores[h])
        hmin = min(range(24), key=lambda h: valores[h])
        n = niveis.get(data, 1)
        dias.append({
            "data": data, "nivel": n, "nome": {1: "Normalidade", 2: "Atenção", 3: "Alerta", 4: "Perigo", 5: "Emergência"}[n],
            "cor_bg": "#ffffff", "cor_fg": "#000000", "janela": "12h às 15h",
            "sensacao": {"min": min(valores), "h_min": f"{hmin:02d}:00", "max": max(valores), "h_max": f"{hmax:02d}:00"},
            "uv": {"max": 9.4, "h_max": "13:00"},
        })
    return {"gerado_em": "2026-12-02T16:13-03:00", "dias": dias, "horario": {"tempo": tempo, "sensacao": sensacao}}


def perfil(base=20.0, picos: dict[int, float] | None = None) -> list[float]:
    valores = [base] * 24
    for hora, valor in (picos or {}).items():
        valores[hora] = valor
    return valores


@pytest.mark.parametrize("valor,chave", [(27.99, "sem"), (28.0, "moderado"), (33.9, "moderado"), (34.0, "forte"),
                                         (38.0, "muito_forte"), (45.9, "muito_forte"), (46.0, "extremo"), (55, "extremo")])
def test_faixas_da_utci(valor, chave):
    assert mensagem.faixa_da_utci(valor)[0] == chave


def test_arredonda_como_o_painel():
    assert mensagem.arredondar(30.5) == 31
    assert mensagem.arredondar(30.49) == 30
    assert mensagem.arredondar(None) is None


def test_periodos_e_horas_por_faixa():
    prev = previsao_sintetica({"2026-12-02": perfil(picos={10: 29, 11: 30, 12: 35, 13: 35, 14: 29, 17: 28.5})})
    d = mensagem.montar_resumo(prev, date(2026, 12, 2), 1)["dias"][0]
    assert d["horas_calor"] == 6
    assert d["texto_calor"] == "10h às 14h e 17h"
    faixas = {f["chave"]: f for f in d["faixas"]}
    assert faixas["moderado"]["texto"] == "10h às 11h, 14h e 17h"
    assert faixas["moderado"]["horas"] == 4
    assert faixas["forte"]["texto"] == "12h às 13h"
    assert d["faixa_max"]["chave"] == "forte"


def test_seleciona_hoje_e_dois_dias_seguintes():
    prev = previsao_sintetica({f"2026-12-0{i}": perfil() for i in range(1, 7)})
    resumo = mensagem.montar_resumo(prev, date(2026, 12, 2))
    assert [d["data"] for d in resumo["dias"]] == ["2026-12-02", "2026-12-03", "2026-12-04"]
    assert [d["rotulo"] for d in resumo["dias"]] == ["Hoje", "Amanhã", "Sexta"]


def test_orientacoes_seguem_o_nivel_do_protocolo():
    prev = previsao_sintetica({
        "2026-12-02": perfil(picos={12: 31}),                        # Nível 2
        "2026-12-03": perfil(),                                     # Nível 1
        "2026-12-04": perfil(picos={11: 31, 13: 47, 14: 47}),       # Nível 2, apesar das horas extremas
    }, niveis={"2026-12-02": 2, "2026-12-04": 2})
    grupos = mensagem.montar_resumo(prev, date(2026, 12, 2))["orientacoes"]
    assert [g["nivel"] for g in grupos] == [2, 1]
    n2, n1 = grupos
    assert n2["rotulos"] == ["Hoje", "Sexta"]
    assert n2["orientacoes"] == mensagem.ORIENTACOES_NIVEL[2]
    assert n2["acao"] == mensagem.ACAO_NIVEL[2]
    assert [h["texto"] for h in n2["horarios"]] == ["12h às 15h", "12h às 15h"]   # horário crítico do protocolo
    assert n1["rotulos"] == ["Amanhã"] and n1["horarios"] == []


def test_ordem_do_mais_grave_para_o_mais_leve():
    prev = previsao_sintetica({"2026-12-02": perfil(), "2026-12-03": perfil(picos={12: 39}), "2026-12-04": perfil(picos={12: 49})},
                              niveis={"2026-12-03": 4, "2026-12-04": 5})
    grupos = mensagem.montar_resumo(prev, date(2026, 12, 2))["orientacoes"]
    assert [g["nivel"] for g in grupos] == [5, 4, 1]
    assert grupos[0]["orientacoes"][0].startswith("Atividades externas suspensas")


def test_texto_do_whatsapp_tem_tabela_alinhada_e_sem_travessao():
    prev = previsao_sintetica({
        "2026-12-02": perfil(picos={12: 31}), "2026-12-03": perfil(), "2026-12-04": perfil(picos={14: 36}),
    }, niveis={"2026-12-02": 2, "2026-12-04": 3})
    texto = mensagem.texto_whatsapp(mensagem.montar_resumo(prev, date(2026, 12, 2)))
    bloco = texto.split("```")[1].strip().splitlines()
    assert bloco[0].split() == ["DIA", "NÍVEL", "MÍN", "MÁX", "HORAS"]
    assert len(bloco) == 4
    assert len({len(linha) for linha in bloco}) == 1          # todas as linhas com a mesma largura
    assert max(len(linha) for linha in bloco) <= 34           # cabe na tela do celular
    assert "Qua 02 N2 Atenção" in bloco[1]
    assert "—" not in texto


def test_grava_todos_os_formatos(tmp_path):
    prev = previsao_sintetica({"2026-12-02": perfil(picos={12: 35}), "2026-12-03": perfil(), "2026-12-04": perfil()})
    arquivos = mensagem.gravar_tudo(mensagem.montar_resumo(prev, date(2026, 12, 2)), tmp_path)
    assert {p.name for p in arquivos.values()} == {"mensagem_calor_2026-12-02.pdf", "whatsapp.txt", "mensagem.md",
                                                  "mensagem.json", "index.html", "mensagem.png"}
    assert all(p.stat().st_size > 0 for p in arquivos.values())
    assert arquivos["pdf"].read_bytes().startswith(b"%PDF")


def test_pdf_com_senha_sai_criptografado(tmp_path):
    prev = previsao_sintetica({"2026-12-02": perfil(picos={12: 35}), "2026-12-03": perfil(), "2026-12-04": perfil()})
    resumo = mensagem.montar_resumo(prev, date(2026, 12, 2))
    aberto = mensagem.gravar_tudo(resumo, tmp_path / "a", formatos=("pdf",))["pdf"].read_bytes()
    fechado = mensagem.gravar_tudo(resumo, tmp_path / "b", formatos=("pdf",), senha="teste")["pdf"].read_bytes()
    assert b"/Encrypt" not in aberto
    assert b"/Encrypt" in fechado and b"/V 5" in fechado          # AES-256


def test_formato_desconhecido_e_recusado(tmp_path):
    prev = previsao_sintetica({"2026-12-02": perfil(), "2026-12-03": perfil(), "2026-12-04": perfil()})
    with pytest.raises(ValueError):
        mensagem.gravar_tudo(mensagem.montar_resumo(prev, date(2026, 12, 2)), tmp_path, formatos=("docx",))
