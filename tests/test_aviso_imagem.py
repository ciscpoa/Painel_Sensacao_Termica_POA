"""Testes sem navegador do conteúdo e da estrutura do aviso em imagem."""
from datetime import date

from calor import mensagem
from calor.aviso_imagem import dividir_sinais_alerta, montar_html
from tests.test_mensagem import perfil, previsao_sintetica


def resumo_tres_niveis():
    prev = previsao_sintetica(
        {
            "2026-12-09": perfil(picos={10: 29, 11: 31, 12: 35, 13: 35, 14: 34}),
            "2026-12-10": perfil(picos={10: 29, 11: 30, 12: 32, 13: 33}),
            "2026-12-11": perfil(),
        },
        niveis={"2026-12-09": 3, "2026-12-10": 2, "2026-12-11": 1},
    )
    return mensagem.montar_resumo(prev, date(2026, 12, 9))


def test_html_tem_cabecalho_tres_dias_orientacoes_e_emergencia():
    pagina = montar_html(resumo_tres_niveis())
    assert "Aviso de Sensação Térmica" in pagina
    assert "09/12/2026 até 11/12/2026" in pagina
    assert '<div class="date-range">09/12/2026 até 11/12/2026</div>' in pagina
    assert "Porto Alegre" in pagina
    assert pagina.count('class="day-row"') == 3
    assert "CALOR NÍVEL 3" in pagina
    assert "CALOR NÍVEL 2" in pagina
    assert "CALOR NÍVEL 1" in pagina
    assert "NÍVEL 3 · ALERTA" not in pagina
    assert "NÍVEL 2 · ATENÇÃO" not in pagina
    assert "NÍVEL 1 · NORMALIDADE" not in pagina
    assert 'class="level-name"' not in pagina
    assert "Evite atividades ao sol das 10h às 16h" in pagina
    assert "Beba um copo de água a cada 15 a 20 minutos" in pagina
    assert "Atividades externas na rotina normal." in pagina
    assert "SINAIS DE ALERTA NO CALOR" in pagina
    assert "SAMU" in pagina and "192" in pagina


def test_html_e_autonomo_e_usa_recursos_incorporados():
    pagina = montar_html(resumo_tres_niveis())
    assert "data:font/woff2;base64," in pagina
    assert "data:image/png;base64," in pagina
    assert "<script" not in pagina
    assert "https://fonts." not in pagina


def test_rodape_e_sol_foram_removidos():
    pagina = montar_html(resumo_tres_niveis())
    assert "<footer" not in pagina
    assert "Dados atualizados em" not in pagina
    assert "Painel:" not in pagina
    assert 'class="sun"' not in pagina
    assert 'class="hero-symbol"' in pagina
    assert "CALOR E TRABALHO NA RUA" not in pagina
    assert 'class="eyebrow"' not in pagina


def test_horas_usam_formato_compacto_de_estresse_por_calor():
    resumo = resumo_tres_niveis()
    resumo["dias"][0]["horas_calor"] = 1
    pagina = montar_html(resumo)
    assert '<div class="heat-hours">0h de estresse por calor</div>' in pagina
    assert '<div class="heat-hours">1h de estresse por calor</div>' in pagina
    assert '<div class="heat-hours">0 hora</div>' not in pagina
    assert '<div class="heat-hours">1 hora</div>' not in pagina


def test_tabela_usa_dias_da_semana_em_vez_de_hoje_e_amanha():
    pagina = montar_html(resumo_tres_niveis())
    assert '<div class="day-label"><span>Quarta</span><span class="day-label-date">- 09/12</span></div>' in pagina
    assert '<div class="day-label"><span>Quinta</span><span class="day-label-date">- 10/12</span></div>' in pagina
    assert '<div class="day-label"><span>Sexta</span><span class="day-label-date">- 11/12</span></div>' in pagina
    assert '<div class="day-label">Hoje</div>' not in pagina
    assert '<div class="day-label">Amanhã</div>' not in pagina
    assert 'class="day-date"' not in pagina
    assert "grid-template-columns:230px 140px 150px" in pagina
    assert "gap:7px;flex-wrap:nowrap" in pagina
    assert ".day-label-date{font-family:PublicSans,Arial,sans-serif;font-size:22px" in pagina
    assert '<div class="guidance-days">Quarta</div>' in pagina
    assert '<div class="guidance-days">Quinta</div>' in pagina
    assert '<div class="guidance-days">Sexta</div>' in pagina
    assert "Quarta: 12h às 15h" in pagina
    assert "Hoje:" not in pagina
    assert '<div class="guidance-days">Hoje</div>' not in pagina
    assert '<div class="guidance-days">Amanhã</div>' not in pagina


def test_indice_uv_max_aparece_nos_tres_dias():
    resumo = resumo_tres_niveis()
    pagina = montar_html(resumo)
    assert pagina.count('class="uv-index"') == 3
    assert pagina.count("Índice UV Máx: 9") == 3
    resumo["dias"][0]["uv_max"] = None
    pagina_sem_uv = montar_html(resumo)
    assert "Índice UV Máx: n/d" in pagina_sem_uv


def test_sensacao_sem_sigla_limites_por_extenso_e_maximas_sem_destaque():
    pagina = montar_html(resumo_tres_niveis())
    assert "UTCI" not in pagina
    assert "≥" not in pagina and "≤" not in pagina
    assert "com sensação maior ou igual a 28°C" not in pagina
    assert 'class="legend"' not in pagina
    assert "<strong>Estresse por calor:</strong>" not in pagina
    assert ".maximum .temp-value{color:#153845}" in pagina
    assert ".maximum .temp-value{color:#C95120}" not in pagina


def test_divisao_dos_sinais_preserva_as_tres_orientacoes():
    sintomas, acao, emergencia = dividir_sinais_alerta(mensagem.SINAIS_ALERTA)
    assert sintomas.startswith("Tontura, dor de cabeça")
    assert acao.startswith("Pare a atividade, vá para a sombra")
    assert emergencia == "Desmaio, confusão ou convulsão"


def test_imagem_exige_exatamente_tres_dias():
    resumo = resumo_tres_niveis()
    resumo["dias"] = resumo["dias"][:2]
    try:
        montar_html(resumo)
    except ValueError as erro:
        assert "exatamente 3 dias" in str(erro)
    else:
        raise AssertionError("Era esperada uma falha com apenas dois dias.")


def test_janela_inativa_nao_aparece_como_horario_critico():
    resumo = resumo_tres_niveis()
    resumo["orientacoes"][1]["horarios"] = [
        {"data": "2026-12-10", "rotulo": "Amanhã", "texto": "Sem janela crítica ativa"}
    ]
    pagina = montar_html(resumo)
    assert "Sem janela crítica ativa" not in pagina
    assert "Quarta: 12h às 15h" in pagina
    assert "Hoje:" not in pagina
