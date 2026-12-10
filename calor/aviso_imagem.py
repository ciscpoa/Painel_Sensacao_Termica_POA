"""Imagem vertical do aviso de sensação térmica, otimizada para leitura no celular.

O conteúdo vem de calor.mensagem.montar_resumo: são os mesmos números, níveis e
orientações do PDF. A composição usa HTML/CSS local e o Chromium via Playwright;
fontes, marca e ícones ficam incorporados no HTML, sem requisições externas.
"""
from __future__ import annotations

import base64
import html
import json
from datetime import datetime
from pathlib import Path
from string import Template
from typing import Any
from zoneinfo import ZoneInfo

RAIZ = Path(__file__).resolve().parents[1]
LARGURA = 1080
NOMES_NIVEL = {
    1: "Normalidade",
    2: "Atenção",
    3: "Alerta",
    4: "Perigo",
    5: "Emergência",
}
CORES_NIVEL = {
    1: ("#147D55", "#E5F6ED"),
    2: ("#8A5A00", "#FFF3C4"),
    3: ("#C24A12", "#FFEBDD"),
    4: ("#B42332", "#FDE7E9"),
    5: ("#6D28A8", "#F1E6FA"),
}


def _e(valor: Any) -> str:
    return html.escape(str(valor), quote=True)


def _data_uri(caminho: Path, mime: str) -> str:
    if not caminho.exists():
        return ""
    conteudo = base64.b64encode(caminho.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{conteudo}"


def _fontes_e_marca() -> dict[str, str]:
    public = _data_uri(RAIZ / "docs/fonts/public-sans-variable.woff2", "font/woff2")
    plex = _data_uri(RAIZ / "docs/fonts/ibm-plex-sans-variable.woff2", "font/woff2")
    marca = _data_uri(RAIZ / "docs/img/cisc-marca.png", "image/png")
    return {
        "fonte_public": public,
        "fonte_plex": plex,
        "marca_cisc": marca,
    }


def _hora(valor: str | None) -> str:
    if not valor:
        return "n/d"
    hh, _, mm = str(valor).partition(":")
    return f"{hh}h" if mm in ("", "00") else f"{hh}h{mm}"


def _gerado_em(resumo: dict) -> str:
    try:
        data = datetime.fromisoformat(resumo["gerado_em"])
        return data.strftime("%d/%m/%Y às %H:%M")
    except (KeyError, TypeError, ValueError):
        return datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y às %H:%M")


def _juntar(itens: list[str]) -> str:
    if len(itens) <= 1:
        return "".join(itens)
    return ", ".join(itens[:-1]) + " e " + itens[-1]


def _temp(valor: int | None, hora: str | None, classe: str = "") -> str:
    if valor is None:
        numero = '<div class="temp-value missing">n/d</div>'
    else:
        numero = f'<div class="temp-value">{valor}<span>°C</span></div>'
    return (
        f'<div class="temp {classe}">{numero}'
        f'<div class="temp-time">às {_e(_hora(hora))}</div></div>'
    )


def _periodos(dia: dict) -> str:
    if not dia["faixas"]:
        return '<div class="sem-estresse">Sem períodos de estresse por calor previstos.</div>'
    saida = []
    for faixa in dia["faixas"]:
        nome = faixa["nome"].replace("Estresse ", "")
        saida.append(
            '<div class="period">'
            f'<span class="period-dot" style="background:{_e(faixa["cor"])}"></span>'
            f'<span class="period-name">{_e(nome)}</span>'
            f'<strong>{_e(faixa["texto"])}</strong>'
            '</div>'
        )
    return "".join(saida)


def _linha_dia(dia: dict) -> str:
    nivel = int(dia["nivel"])
    cor, fundo = CORES_NIVEL[nivel]
    horas = int(dia["horas_calor"])
    rotulo_horas = "1 hora" if horas == 1 else f"{horas} horas"
    return f"""
    <article class="day-row">
      <div class="day-meta">
        <div class="day-label">{_e(dia['rotulo'])}</div>
        <div class="day-date">{_e(dia['dia_curto'])} · {_e(dia['ddmm'])}</div>
        <div class="level-pill" style="color:{cor};background:{fundo};border-color:{cor}33">
          NÍVEL {nivel}
        </div>
        <div class="level-name" style="color:{cor}">{_e(NOMES_NIVEL[nivel])}</div>
      </div>
      {_temp(dia['sensacao_min'], dia['h_min'], 'minimum')}
      {_temp(dia['sensacao_max'], dia['h_max'], 'maximum')}
      <div class="heat">
        <div class="heat-hours">{rotulo_horas}</div>
        <div class="heat-caption">com sensação ≥ 28°C</div>
        <div class="periods">{_periodos(dia)}</div>
      </div>
    </article>"""


def _bloco_orientacao(grupo: dict) -> str:
    nivel = int(grupo["nivel"])
    cor, fundo = CORES_NIVEL[nivel]
    dias = _juntar(grupo["rotulos"])
    itens = "".join(
        '<li><span class="check" aria-hidden="true">✓</span>'
        f'<span>{_e(texto)}</span></li>'
        for texto in grupo["orientacoes"]
    )
    horarios = ""
    janelas_ativas = [
        h for h in grupo.get("horarios", [])
        if "sem janela" not in str(h.get("texto", "")).lower()
    ]
    if janelas_ativas:
        texto = "; ".join(f"{h['rotulo']}: {h['texto']}" for h in janelas_ativas)
        horarios = (
            '<div class="critical"><span class="clock" aria-hidden="true">◷</span>'
            f'<div><strong>Horário crítico</strong><br>{_e(texto)}</div></div>'
        )
    return f"""
    <article class="guidance-card" style="border-left-color:{cor};background:linear-gradient(110deg,{fundo} 0%,#FFFFFF 38%)">
      <div class="guidance-head">
        <div>
          <div class="guidance-level" style="color:{cor}">NÍVEL {nivel} · {_e(NOMES_NIVEL[nivel]).upper()}</div>
          <div class="guidance-days">{_e(dias)}</div>
        </div>
        <div class="guidance-number" style="color:{cor};background:{fundo}">{nivel}</div>
      </div>
      {horarios}
      <ul class="guidance-list">{itens}</ul>
    </article>"""


def dividir_sinais_alerta(texto: str) -> tuple[str, str, str]:
    """Separa o texto oficial em sintomas, conduta e emergência, sem alterar o conteúdo."""
    partes = [p.strip() for p in texto.split(". ") if p.strip()]
    if len(partes) != 3:
        raise ValueError("O texto de sinais de alerta deve ter três orientações.")
    sintomas, acao = partes[0] + ".", partes[1] + "."
    emergencia = partes[2] if partes[2].endswith(".") else partes[2] + "."
    emergencia = emergencia.replace("SAMU 192.", "").strip().rstrip(":")
    return sintomas, acao, emergencia


def _bloco_alerta(resumo: dict) -> str:
    sintomas, acao, _ = dividir_sinais_alerta(resumo["sinais_alerta"])
    return f"""
    <section class="alert-card">
      <div class="alert-title-row">
        <div class="alert-icon" aria-hidden="true">!</div>
        <div>
          <div class="alert-kicker">ATENÇÃO AOS SINAIS DO CORPO</div>
          <h2>SINAIS DE ALERTA NO CALOR</h2>
        </div>
      </div>
      <p class="symptoms">{_e(sintomas)}</p>
      <div class="first-aid">
        <div class="first-aid-label">O QUE FAZER</div>
        <p>{_e(acao)}</p>
      </div>
      <div class="emergency">
        <div class="emergency-text">
          <span>DESMAIO, CONFUSÃO OU CONVULSÃO?</span>
          <strong>Ligue imediatamente</strong>
        </div>
        <div class="samu"><span>SAMU</span><strong>192</strong></div>
      </div>
    </section>"""


_TEMPLATE = Template(r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=1080, initial-scale=1">
<title>Aviso de Sensação Térmica · $periodo</title>
<style>
@font-face{font-family:PublicSans;src:url('$fonte_public') format('woff2');font-weight:100 900;font-style:normal;font-display:block}
@font-face{font-family:IBMPlex;src:url('$fonte_plex') format('woff2');font-weight:100 900;font-style:normal;font-display:block}
:root{font-family:PublicSans,Arial,sans-serif;color:#142D38;background:#F3F0E8;font-synthesis:none}
*{box-sizing:border-box}
html,body{margin:0;padding:0;width:1080px;min-width:1080px;background:#F3F0E8}
body{-webkit-font-smoothing:antialiased;text-rendering:geometricPrecision}
#aviso{width:1080px;overflow:hidden;background:
  radial-gradient(circle at 100% 32%,rgba(237,125,49,.08),transparent 25%),
  #F3F0E8}
.hero{position:relative;padding:38px 52px 44px;color:#FFF;overflow:hidden;background:
  radial-gradient(circle at 95% 0%,rgba(255,190,90,.25),transparent 33%),
  linear-gradient(128deg,#082F3E 0%,#0D4B5D 67%,#116173 100%)}
.hero:before{content:"";position:absolute;left:0;right:0;top:0;height:12px;background:linear-gradient(90deg,#FFCC65,#F58A3C,#E95B38)}
.hero:after{content:"";position:absolute;width:340px;height:340px;border:2px solid #FFFFFF16;border-radius:50%;right:-120px;top:112px;box-shadow:0 0 0 46px #FFFFFF08,0 0 0 92px #FFFFFF06}
.brand-row{position:relative;z-index:2;display:flex;align-items:center;justify-content:space-between;margin-bottom:42px}
.brand{display:flex;align-items:center;gap:14px}
.brand-mark{display:grid;place-items:center;width:62px;height:62px;padding:8px;background:#FFF;border-radius:17px;box-shadow:0 6px 18px #001A2540}
.brand-mark img{width:100%;height:100%;object-fit:contain}
.brand-name{font-family:IBMPlex,PublicSans,sans-serif;font-size:25px;font-weight:750;line-height:1.05;letter-spacing:.5px}
.brand-sub{display:block;margin-top:5px;font-size:17px;font-weight:450;color:#D4E6EB;letter-spacing:.1px}
.hero-tag{align-self:flex-start;margin-top:4px;padding:10px 15px;border:1px solid #FFFFFF35;border-radius:999px;color:#E9F5F7;background:#FFFFFF0C;font-size:17px;font-weight:700;letter-spacing:1.4px}
.hero-copy{position:relative;z-index:2;max-width:850px}
.eyebrow{margin-bottom:10px;color:#FFD889;font-size:22px;font-weight:750;letter-spacing:3px}
h1{margin:0;max-width:850px;font-family:IBMPlex,PublicSans,sans-serif;font-size:68px;font-weight:780;line-height:1.01;letter-spacing:-2.4px;text-transform:uppercase}
.date-range{margin-top:24px;font-size:39px;font-weight:650;letter-spacing:-.8px;color:#FFF}
.location{display:flex;align-items:center;gap:10px;margin-top:12px;color:#D8E9ED;font-size:29px;font-weight:500}
.pin{display:inline-grid;place-items:center;width:31px;height:31px;border:2px solid #FFD889;border-radius:50% 50% 50% 8%;transform:rotate(-45deg)}
.pin:after{content:"";width:8px;height:8px;border-radius:50%;background:#FFD889}
.location span:last-child{transform:translateY(1px)}
.sun{position:absolute;z-index:1;right:48px;bottom:30px;width:160px;height:160px;opacity:.94;filter:drop-shadow(0 0 16px #FFD17120)}
.sun svg{display:block;width:100%;height:100%}
main{padding:34px 44px 44px}
.card{background:#FFF;border:1px solid #DDE3E1;border-radius:28px;box-shadow:0 12px 34px #193D4B0D}
.forecast{padding:28px 30px 10px}
.section-kicker{display:flex;align-items:center;gap:12px;margin-bottom:24px;color:#52666E;font-size:21px;font-weight:800;letter-spacing:2px}
.section-kicker:before{content:"";width:34px;height:6px;border-radius:4px;background:#ED7D31}
.forecast-head,.day-row{display:grid;grid-template-columns:220px 140px 150px minmax(0,1fr);column-gap:12px}
.forecast-head{align-items:end;padding:0 0 14px;border-bottom:3px solid #153E4C;color:#52666E;font-size:18px;font-weight:800;line-height:1.12;letter-spacing:.8px;text-transform:uppercase}
.forecast-head span:nth-child(2),.forecast-head span:nth-child(3){text-align:center}
.day-row{align-items:start;padding:27px 0 28px;border-bottom:1px solid #DFE6E5}
.day-row:last-child{border-bottom:0}
.day-label{font-family:IBMPlex,PublicSans,sans-serif;font-size:38px;font-weight:750;line-height:1.03;letter-spacing:-.8px;color:#102F3B}
.day-date{margin-top:7px;font-size:25px;font-weight:500;color:#62767E;text-transform:capitalize}
.level-pill{display:inline-block;margin-top:16px;padding:7px 12px 6px;border:1px solid;border-radius:999px;font-size:19px;font-weight:850;line-height:1;letter-spacing:1px}
.level-name{margin-top:7px;font-size:20px;font-weight:700;line-height:1.1}
.temp{text-align:center;padding-top:4px}
.temp-value{white-space:nowrap;font-family:IBMPlex,PublicSans,sans-serif;font-size:51px;font-weight:760;line-height:1;letter-spacing:-2px;color:#153845}
.temp-value span{display:inline-block;margin-left:2px;font-family:PublicSans,Arial,sans-serif;font-size:25px;font-weight:700;letter-spacing:-.8px;vertical-align:top;transform:translateY(4px)}
.temp-value.missing{font-size:35px;letter-spacing:-1px}
.temp-time{margin-top:10px;font-size:22px;font-weight:550;color:#62767E;white-space:nowrap}
.maximum .temp-value{color:#C95120}
.heat{padding-left:8px}
.heat-hours{font-family:IBMPlex,PublicSans,sans-serif;font-size:34px;font-weight:750;line-height:1;letter-spacing:-.6px;color:#153845}
.heat-caption{margin-top:7px;font-size:19px;font-weight:500;color:#62767E}
.periods{display:grid;gap:8px;margin-top:15px}
.period{display:grid;grid-template-columns:15px minmax(0,1fr);column-gap:9px;align-items:start;font-size:21px;line-height:1.2;color:#344D56}
.period-dot{width:13px;height:13px;margin-top:4px;border-radius:50%;grid-row:1 / span 2}
.period-name{font-weight:500}
.period strong{grid-column:2;font-size:21px;font-weight:800;color:#142F3A}
.sem-estresse{margin-top:14px;font-size:21px;line-height:1.25;color:#3D6957;font-weight:600}
.legend{margin:12px 2px 8px;color:#5C7078;font-size:19px;line-height:1.35}
.section-title{display:flex;align-items:center;gap:14px;margin:34px 3px 18px;color:#123A49}
.section-number{display:grid;place-items:center;flex:0 0 auto;width:42px;height:42px;border-radius:13px;background:#123A49;color:#FFF;font-size:22px;font-weight:800}
.section-title h2{margin:0;font-family:IBMPlex,PublicSans,sans-serif;font-size:36px;font-weight:760;line-height:1.08;letter-spacing:-1px;text-transform:uppercase}
.guidance-stack{display:grid;gap:16px}
.guidance-card{padding:24px 26px 22px;border:1px solid #DCE4E1;border-left:10px solid;border-radius:24px;box-shadow:0 8px 25px #173B4908}
.guidance-head{display:flex;align-items:center;justify-content:space-between;gap:20px}
.guidance-level{font-size:25px;font-weight:850;line-height:1.1;letter-spacing:.5px}
.guidance-days{margin-top:7px;font-size:22px;font-weight:550;color:#536B74}
.guidance-number{display:grid;place-items:center;flex:0 0 auto;width:57px;height:57px;border-radius:18px;font-family:IBMPlex,PublicSans,sans-serif;font-size:37px;font-weight:800}
.critical{display:flex;align-items:center;gap:12px;margin-top:18px;padding:12px 16px;border-radius:14px;background:#FFFFFFCC;border:1px solid #15384514;font-size:21px;line-height:1.25;color:#4C5E65}
.critical strong{color:#243F49}
.clock{font-size:35px;line-height:1;color:#C45122}
.guidance-list{display:grid;gap:12px;margin:19px 0 0;padding:0;list-style:none}
.guidance-list li{display:grid;grid-template-columns:29px minmax(0,1fr);gap:10px;align-items:start;font-size:27px;font-weight:500;line-height:1.28;letter-spacing:-.15px;color:#183640}
.check{display:grid;place-items:center;width:26px;height:26px;margin-top:3px;border-radius:50%;background:#153E4C;color:#FFF;font-size:17px;font-weight:900}
.alert-card{margin-top:32px;padding:30px;border:1px solid #8A293B;border-radius:28px;background:linear-gradient(135deg,#6F1F31,#922C3D);color:#FFF;box-shadow:0 14px 32px #6F1F3125}
.alert-title-row{display:flex;align-items:center;gap:18px}
.alert-icon{display:grid;place-items:center;flex:0 0 auto;width:64px;height:64px;border:4px solid #FFD5B0;border-radius:50%;color:#FFD5B0;font-family:IBMPlex,sans-serif;font-size:46px;font-weight:800;line-height:1}
.alert-kicker{color:#FFD5B0;font-size:18px;font-weight:800;letter-spacing:1.6px}
.alert-card h2{margin:5px 0 0;font-family:IBMPlex,PublicSans,sans-serif;font-size:38px;font-weight:780;line-height:1;letter-spacing:-.7px}
.symptoms{margin:23px 0 0;font-size:28px;font-weight:500;line-height:1.3;color:#FFF5F4}
.first-aid{margin-top:22px;padding:18px 20px;border-radius:18px;background:#FFF7EA;color:#402B25}
.first-aid-label{color:#9C3825;font-size:19px;font-weight:850;letter-spacing:1.5px}
.first-aid p{margin:7px 0 0;font-size:27px;font-weight:600;line-height:1.3}
.emergency{display:flex;align-items:center;justify-content:space-between;gap:24px;margin-top:20px;padding:21px 22px;border:2px solid #FFB49E;border-radius:20px;background:#4D1020}
.emergency-text{display:flex;flex-direction:column;gap:7px}
.emergency-text span{color:#FFD4C8;font-size:20px;font-weight:800;letter-spacing:.7px}
.emergency-text strong{font-size:30px;line-height:1.05}
.emergency-text small{font-size:18px;color:#F5C9C2}
.samu{flex:0 0 auto;min-width:188px;padding-left:22px;border-left:1px solid #FFFFFF38;text-align:center}
.samu span{display:block;color:#FFD4C8;font-size:23px;font-weight:800;letter-spacing:2px}
.samu strong{display:block;font-family:IBMPlex,PublicSans,sans-serif;font-size:72px;font-weight:850;line-height:.95;letter-spacing:-2px}
.footer{padding:22px 7px 0;color:#5C6E74;font-size:19px;line-height:1.4}
.footer strong{color:#344E57}
.footer div+div{margin-top:6px}
</style>
</head>
<body>
<div id="aviso">
  <header class="hero">
    <div class="brand-row">
      <div class="brand">
        <div class="brand-mark"><img src="$marca_cisc" alt=""></div>
        <div class="brand-name">CISC PORTO ALEGRE<span class="brand-sub">Centro de Informação em Saúde e Clima</span></div>
      </div>
      <div class="hero-tag">PREVISÃO · 3 DIAS</div>
    </div>
    <div class="hero-copy">
      <div class="eyebrow">CALOR E TRABALHO NA RUA</div>
      <h1>Aviso de Sensação Térmica</h1>
      <div class="date-range">$periodo</div>
      <div class="location"><span class="pin"></span><span>$local</span></div>
    </div>
    <div class="sun" aria-hidden="true"><svg viewBox="0 0 160 160" xmlns="http://www.w3.org/2000/svg">
      <g fill="none" stroke="#FFD171" stroke-width="8" stroke-linecap="round">
        <circle cx="80" cy="80" r="39"></circle>
        <path d="M80 5v18M80 137v18M5 80h18M137 80h18M27 27l13 13M120 120l13 13M27 133l13-13M120 40l13-13"></path>
      </g>
    </svg></div>
  </header>
  <main>
    <section class="forecast card" aria-label="Previsão para três dias">
      <div class="section-kicker">SENSAÇÃO TÉRMICA PREVISTA · UTCI</div>
      <div class="forecast-head">
        <span>Dia / nível</span><span>Mínima</span><span>Máxima</span><span>Estresse por calor</span>
      </div>
      $dias
      <div class="legend"><strong>Estresse por calor</strong> = horas com sensação térmica de 28°C ou mais. Os horários indicam os períodos previstos em cada faixa.</div>
    </section>
    <div class="section-title"><span class="section-number">✓</span><h2>Orientações para as equipes de campo</h2></div>
    <section class="guidance-stack">$orientacoes</section>
    $alerta
    <footer class="footer">
      <div><strong>Orientações:</strong> Protocolo de Calor de Porto Alegre. <strong>Previsão:</strong> $fonte_previsao.</div>
      <div>Dados atualizados em $gerado_em · Elaboração: CISC Porto Alegre.</div>
      <div>Painel: $url_painel</div>
    </footer>
  </main>
</div>
</body>
</html>""")


def montar_html(resumo: dict) -> str:
    """Monta o aviso completo e autônomo; não executa JavaScript nem baixa recursos."""
    dias = resumo["dias"]
    if len(dias) != 3:
        raise ValueError(f"A imagem precisa de exatamente 3 dias; foram recebidos {len(dias)}.")
    periodo = f"{dias[0]['data_br']} até {dias[-1]['data_br']}"
    local = str(resumo.get("local") or "Porto Alegre").split(" (")[0]
    orientacoes = sorted(
        resumo["orientacoes"],
        key=lambda g: g["dias"][0] if g.get("dias") else "9999-12-31",
    )
    valores = _fontes_e_marca()
    valores.update({
        "periodo": _e(periodo),
        "local": _e(local),
        "dias": "".join(_linha_dia(d) for d in dias),
        "orientacoes": "".join(_bloco_orientacao(g) for g in orientacoes),
        "alerta": _bloco_alerta(resumo),
        "fonte_previsao": _e(resumo["fonte_previsao"]),
        "gerado_em": _e(_gerado_em(resumo)),
        "url_painel": _e(resumo["url_painel"]),
    })
    return _TEMPLATE.substitute(valores)


def gerar_aviso(
    resumo: dict,
    destino: Path,
    executavel_chromium: str | None = None,
) -> tuple[Path, Path]:
    """Renderiza o PNG em 1080 px e grava também o HTML usado na renderização."""
    from playwright.sync_api import sync_playwright

    destino = destino.resolve()
    destino.parent.mkdir(parents=True, exist_ok=True)
    caminho_html = destino.with_suffix(".html")
    caminho_html.write_text(montar_html(resumo), encoding="utf-8")

    with sync_playwright() as pw:
        opcoes: dict[str, Any] = {
            "headless": True,
            "args": ["--no-sandbox", "--disable-dev-shm-usage"],
        }
        if executavel_chromium:
            opcoes["executable_path"] = executavel_chromium
        navegador = pw.chromium.launch(**opcoes)
        try:
            pagina = navegador.new_page(
                viewport={"width": LARGURA, "height": 1800},
                device_scale_factor=1,
            )
            pagina.goto(caminho_html.as_uri(), wait_until="load")
            pagina.evaluate("document.fonts.ready")
            medidas = pagina.evaluate(
                """() => ({
                    largura: document.documentElement.scrollWidth,
                    altura: document.querySelector('#aviso').getBoundingClientRect().height,
                    dias: document.querySelectorAll('.day-row').length,
                    semImagem: [...document.images].filter(i => !i.complete || i.naturalWidth === 0).length
                })"""
            )
            if medidas["largura"] != LARGURA:
                raise RuntimeError(f"Layout com largura inesperada: {medidas['largura']} px.")
            if medidas["dias"] != 3 or medidas["semImagem"]:
                raise RuntimeError(f"Falha na composição do aviso: {medidas}")
            pagina.locator("#aviso").screenshot(path=str(destino), animations="disabled")
        finally:
            navegador.close()

    from PIL import Image
    with Image.open(destino) as imagem:
        if imagem.width != LARGURA or imagem.height < 1200:
            raise RuntimeError(f"Dimensões inválidas no PNG: {imagem.size}")
        imagem.verify()
    return destino, caminho_html


def resumo_para_json(resumo: dict) -> str:
    """Serialização auxiliar para diagnóstico, mantida fora da imagem."""
    return json.dumps(resumo, ensure_ascii=False, indent=2)
