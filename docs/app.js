// Painel público do Protocolo de Calor de Porto Alegre. Lê window.PREVISAO (dados/previsao.js),
// gerado por gerar_painel.py, e desenha com D3. Todos os números vêm desse arquivo.
"use strict";
(() => {
  const P = window.PREVISAO;
  const $ = (id) => document.getElementById(id);
  if (!P) { $("alerta").textContent = "Não foi possível carregar a previsão. Recarregue a página."; return; }

  // ------------------------------------------------------------------ formatação
  const LOC = d3.formatLocale({ decimal: ",", thousands: ".", grouping: [3], currency: ["R$", ""], minus: "−" });
  const f0 = LOC.format(".0f"), f1 = LOC.format(".1f");
  const grau = (v) => (v == null ? "—" : `${f0(v)} °C`);
  const grauC = (v) => (v == null ? "—" : `${f1(v)} °C`);
  const pct = (v) => (v == null ? "—" : `${f0(v)}%`);
  const SEM = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"];
  // Horários são "hora de Porto Alegre" e ficam como UTC no navegador, para não depender do fuso de quem vê.
  const dataDe = (s) => new Date(Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10), +(s.slice(11, 13) || 0), +(s.slice(14, 16) || 0)));
  const ddmm = (s) => `${s.slice(8, 10)}/${s.slice(5, 7)}`;
  const ddmmaaaa = (s) => `${ddmm(s)}/${s.slice(0, 4)}`;
  function agoraPOA() {
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: "America/Sao_Paulo", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(new Date()).map((x) => [x.type, x.value]));
    return { data: `${p.year}-${p.month}-${p.day}`, quando: Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute) };
  }
  const AGORA = agoraPOA();
  const rotuloDia = (d) => {
    const amanha = new Date(Date.UTC(+AGORA.data.slice(0, 4), +AGORA.data.slice(5, 7) - 1, +AGORA.data.slice(8, 10) + 1)).toISOString().slice(0, 10);
    return d.data === AGORA.data ? "Hoje" : d.data === amanha ? "Amanhã" : d.dia_semana;
  };

  // Categorias de estresse térmico da UTCI adaptados para Porto Alegre (Bröde et al., 2012).
  // São distintas dos níveis do Protocolo de Calor, cujas regras permanecem inalteradas.
  const FAIXAS = [
    { de: -99, ate: -40, cor: "#08306b", texto: "#fff", nome: "Frio extremo", rotulo: "estresse extremo por frio" },
    { de: -40, ate: -27, cor: "#08519c", texto: "#fff", nome: "Frio muito forte", rotulo: "estresse muito forte por frio" },
    { de: -27, ate: 0, cor: "#0d80bf", texto: "#fff", nome: "Frio forte", rotulo: "estresse forte por frio" },
    { de: 0, ate: 6, cor: "#3182bd", texto: "#111", nome: "Frio moderado", rotulo: "estresse moderado por frio" },
    { de: 6, ate: 11, cor: "#6baed6", texto: "#fff", nome: "Frio leve", rotulo: "estresse leve por frio" },
    { de: 11, ate: 28, cor: "#74c476", texto: "#111", nome: "Sem estresse térmico", rotulo: "sem estresse térmico" },
    { de: 28, ate: 34, cor: "#facc15", texto: "#111", nome: "Estresse moderado por calor", rotulo: "estresse moderado por calor" },
    { de: 34, ate: 38, cor: "#ea580c", texto: "#fff", nome: "Estresse forte por calor", rotulo: "estresse forte por calor" },
    { de: 38, ate: 46, cor: "#dc2626", texto: "#fff", nome: "Estresse muito forte por calor", rotulo: "estresse muito forte por calor" },
    { de: 46, ate: 99, cor: "#6b21a8", texto: "#fff", nome: "Estresse extremo por calor", rotulo: "estresse extremo por calor" },
  ];
  const faixa = (u) => FAIXAS.find((f) => u >= f.de && u < f.ate) || FAIXAS.find((f) => f.nome === "Sem estresse térmico");
  const rotuloFaixa = (f) => (f.de < -50 ? `${f.nome} (<${f.ate} °C)` : f.ate > 90 ? `${f.nome} (≥${f.de} °C)` : `${f.nome} (${f.de}–${f.ate} °C)`);
  function contrasteCor(a, b) {
    const lum = (hex) => {
      const canais = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
        .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
      return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2];
    };
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }
  const textoFaixa = (f) => (contrasteCor(f.cor, "#0b0b0b") >= contrasteCor(f.cor, "#ffffff") ? "#0b0b0b" : "#ffffff");

  // ------------------------------------------------------------- DOM
  function el(tag, attrs = {}, ...filhos) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") e.className = v;
      else if (k === "style") e.style.cssText = v;
      else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    for (const f of filhos) if (f != null && f !== false) e.append(f);
    return e;
  }
  // replaceChildren escreveria "null" para um filho vazio; por isso o filtro
  const trocar = (alvo, ...filhos) => alvo.replaceChildren(...filhos.filter((f) => f != null && f !== false));
  const svgEl = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };

  // Ícones determinados pela condição diária do PoaClima. São SVGs locais:
  // o painel não depende da fonte de emojis do aparelho de quem o abre.
  function icone(tipo, tam = 40) {
    const nuvem = `<path d="M14 30h17a7 7 0 0 0 0-14 9 9 0 0 0-17 2 6 6 0 0 0 0 12z" fill="var(--nuvem2)" stroke="var(--nuvem)" stroke-width="1.2"/>`;
    const escura = nuvem.replace("var(--nuvem2)", "var(--nuvem)");
    const sol = (cx, cy, r) => `<circle cx="${cx}" cy="${cy}" r="${r}" fill="var(--sol)"/>` + Array.from({ length: 8 }, (_, i) => {
      const a = (i * Math.PI) / 4, r1 = r + 2.5, r2 = r + 5.5;
      return `<line x1="${cx + r1 * Math.cos(a)}" y1="${cy + r1 * Math.sin(a)}" x2="${cx + r2 * Math.cos(a)}" y2="${cy + r2 * Math.sin(a)}" stroke="var(--sol)" stroke-width="2" stroke-linecap="round"/>`;
    }).join("");
    const gotas = (n) => [12, 19, 26].slice(0, n).map((x) => `<line x1="${x}" y1="33" x2="${x - 2}" y2="38" stroke="var(--gota)" stroke-width="2" stroke-linecap="round"/>`).join("");
    const raio = `<path d="M21 29l-5 7h4l-2 6 7-9h-4l2-4z" fill="var(--raio)"/>`;
    const geada = `<g stroke="var(--gota)" stroke-width="1.5" stroke-linecap="round"><line x1="20" y1="31" x2="20" y2="41"/><line x1="15.7" y1="33.5" x2="24.3" y2="38.5"/><line x1="15.7" y1="38.5" x2="24.3" y2="33.5"/></g>`;
    const nevoeiro = `<g stroke="var(--nuvem)" stroke-width="2" stroke-linecap="round"><line x1="8" y1="34" x2="32" y2="34"/><line x1="12" y1="39" x2="28" y2="39"/></g>`;
    const corpos = {
      "sol": sol(20, 20, 8),
      "sol-poucas-nuvens": sol(27, 13, 6) + nuvem,
      "sol-nuvens": sol(28, 12, 6) + escura,
      "nublado": escura,
      "chuvisco": nuvem + gotas(2),
      "chuva": escura + gotas(3),
      "chuva-raios": escura + gotas(2) + raio,
      "sol-chuva": sol(27, 13, 6) + nuvem + gotas(3),
      "sol-chuva-raios": sol(28, 12, 6) + escura + gotas(2) + raio,
      "geada": nuvem + geada,
      "nevoeiro": nuvem + nevoeiro,
    };
    const corpo = corpos[tipo] || escura;
    return svgEl(`<svg width="${tam}" height="${tam}" viewBox="0 0 40 42" aria-hidden="true">${corpo}</svg>`);
  }

  // ------------------------------------------------------------------ tooltip e tabelas
  const tip = $("tooltip");
  function mostrarTip(x, y, titulo, linhas) {
    trocar(tip, el("div", { class: "t" }, titulo), ...linhas.map((l) => el("div", { class: "l" },
      l.cor ? el("i", { class: "k-linha", style: `background:${l.cor}` }) : null, el("strong", {}, l.valor), el("span", {}, l.rotulo || ""))));
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    let left = x + 14, top = y + 14;
    if (left + r.width > innerWidth - 8) left = x - r.width - 14;
    if (top + r.height > innerHeight - 8) top = y - r.height - 14;
    tip.style.left = `${Math.max(8, left)}px`; tip.style.top = `${Math.max(8, top)}px`;
  }
  const esconderTip = () => { tip.hidden = true; };
  const tabela = (colunas, linhas) => el("table", {}, el("thead", {}, el("tr", {}, ...colunas.map((c) => el("th", { scope: "col" }, c)))),
    el("tbody", {}, ...linhas.map((l) => el("tr", {}, ...l.map((v) => el("td", {}, v))))));
  const TABELAS = {};
  function vistaTabela(id) {
    const btn = document.querySelector(`[data-tabela="${id}"]`), graf = $(id);
    let vt = $(`${id}-tabela`);
    if (btn.getAttribute("aria-pressed") !== "true") { if (vt) vt.hidden = true; graf.hidden = false; return; }
    if (!vt) { vt = el("div", { id: `${id}-tabela`, class: "vista-tabela" }); graf.after(vt); }
    trocar(vt, tabela(TABELAS[id].colunas, TABELAS[id].linhas));
    vt.hidden = false; graf.hidden = true;
  }
  document.querySelectorAll(".btn-tabela").forEach((b) => b.addEventListener("click", () => {
    const ativo = b.getAttribute("aria-pressed") !== "true";
    b.setAttribute("aria-pressed", String(ativo)); b.textContent = ativo ? "Gráfico" : "Tabela";
    if (!ativo) { $(b.dataset.tabela).hidden = false; desenharGraficos(); } else vistaTabela(b.dataset.tabela);
  }));

  // ------------------------------ estado
  const DIAS = P.dias;
  const diaQuery = new URLSearchParams(location.search).get("dia");
  const idxQuery = diaQuery ? DIAS.findIndex((d) => d.data === diaQuery) : -1;
  let selecionado = idxQuery >= 0 ? idxQuery : Math.max(0, DIAS.findIndex((d) => d.data === AGORA.data));
  let estacaoSelecionada = null;
  const H = P.horario;
  const T = H.tempo.map(dataDe);
  const UMA_HORA = 3600000;
  const niveisUV = P.niveis_uv || [];
  const apresentarUV = (v) => (v == null || v === "" || !Number.isFinite(Number(v)) ? null : Math.max(0, Math.floor(Number(v) + 0.5)));
  const nivelUV = (v) => {
    const n = apresentarUV(v);
    return n == null ? null : niveisUV.find((f) => n >= f.min && (f.max == null || n <= f.max)) || null;
  };
  function indiceHoraAtual(data) {
    if (data !== AGORA.data) return -1;
    let encontrado = -1;
    for (let i = 0; i < T.length; i += 1) {
      if (+T[i] > AGORA.quando) break;
      if (H.tempo[i].startsWith(data)) encontrado = i;
    }
    return encontrado;
  }
  function sensacaoAgora(d) {
    const i = indiceHoraAtual(d.data);
    return i < 0 ? null : { valor: H.sensacao[i], hora: H.tempo[i].slice(11, 16) };
  }
  const MODELOS = { consenso: "Média (ensemble)", ecmwf: "ECMWF/IFS", gfs: "NOAA/GFS" };
  const CORES_MODELOS = { consenso: "var(--modelo-consenso)", ecmwf: "var(--modelo-ecmwf)", gfs: "var(--modelo-gfs)" };
  const CORES_TEMP = { consenso: "var(--modelo-consenso-temp)", ecmwf: "var(--modelo-ecmwf-temp)", gfs: "var(--modelo-gfs-temp)" };
  const SERIE = {
    sensacao: { consenso: H.sensacao, ecmwf: H.sensacao_ecmwf, gfs: H.sensacao_gfs },
    temp: { consenso: H.temp, ecmwf: H.temp_ecmwf, gfs: H.temp_gfs },
  };
  const estadoCalor = { modelos: { consenso: true, ecmwf: false, gfs: false }, sensacao: true, temp: true, diferenca: true, picos: true };
  const estadoChuva = { ecmwf: true, gfs: true };
  const CHUVA = [{ id: "ecmwf", nome: "ECMWF/IFS", cor: "var(--s1)", dados: H.chuva_ecmwf }, { id: "gfs", nome: "NOAA/GFS", cor: "var(--s2)", dados: H.chuva_gfs }];
  const chuvaDia = (d) => d.poaclima ? d.poaclima.chuva_mm : null;

  // ------------------------------------------------------------------ cabeçalho e aviso
  const gerado = P.gerado_em;
  // A previsão é refeita a cada 3 horas e as estações a cada 10 minutos: o cabeçalho mostra as duas horas.
  function atualizarCabecalho(estacoesEm) {
    const prev = `previsão às ${gerado.slice(11, 16)}`;
    if (typeof estacoesEm !== "string" || estacoesEm.length < 16) {
      $("atualizado").textContent = `Atualizado às ${gerado.slice(11, 16)} de ${ddmm(gerado)}`;
      return;
    }
    const est = `Estações às ${estacoesEm.slice(11, 16)}`;
    $("atualizado").textContent = ddmm(estacoesEm) === ddmm(gerado)
      ? `${est} · ${prev} de ${ddmm(gerado)}`
      : `${est} de ${ddmm(estacoesEm)} · ${prev} de ${ddmm(gerado)}`;
  }
  atualizarCabecalho(null);
  const horasDesde = (AGORA.quando - dataDe(gerado)) / UMA_HORA;
  if (horasDesde > 12) {
    const aviso = $("aviso-dados");
    aviso.hidden = false;
    aviso.textContent = `Atenção: esta previsão foi gerada há ${Math.round(horasDesde)} horas. A atualização automática pode ter falhado; confira também os avisos da Defesa Civil.`;
  }

  // -------------------- compartilhamento no zap ------------------------------
  const VERSAO_LINK = (P.gerado_em || "").slice(0, 16).replace(/[-:T]/g, "");
  const urlDia = (d) => `https://ciscpoa.github.io/Painel_Sensacao_Termica_POA/alerta/${d.data}.html?v=${VERSAO_LINK}`;
  const textoCompartilhamento = (d) => {
    const atual = sensacaoAgora(d);
    const partes = [`${rotuloDia(d)}, ${ddmmaaaa(d.data)}: Calor Nível ${d.nivel}.`];
    if (atual) partes.push(`Sensação térmica atual: ${grau(atual.valor)} (${atual.hora}).`);
    partes.push(`Sensação térmica máxima: ${grau(d.sensacao.max)} às ${d.sensacao.h_max}.`);
    partes.push(d.motivo);
    partes.push(`Acesse o painel: ${urlDia(d)}`);
    return partes.join(" ");
  };

  function desenharTexto(ctx, texto, x, y, largura, alturaLinha, maxLinhas = 3, centralizar = false) {
    const posX = centralizar ? x + largura / 2 : x;
    ctx.textAlign = centralizar ? "center" : "left";
    let linha = "", linhas = 0;
    for (const palavra of texto.split(" ")) {
      const teste = linha ? `${linha} ${palavra}` : palavra;
      if (ctx.measureText(teste).width > largura && linha) {
        linhas += 1;
        if (linhas >= maxLinhas) { ctx.fillText(`${linha}…`, posX, y); return y + alturaLinha; }
        ctx.fillText(linha, posX, y); y += alturaLinha; linha = palavra;
      } else { linha = teste; }
    }
    if (linha) { ctx.fillText(linha, posX, y); y += alturaLinha; }
    return y;
  }

  function caixa(ctx, x, y, w, h, r = 16) {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r); else ctx.rect(x, y, w, h);
    ctx.fill();
  }

  function criarImagemAlerta(d) {
    const canvas = document.createElement("canvas");
    canvas.width = 1200; canvas.height = 746;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = d.cor_bg; ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = d.cor_fg;
    ctx.font = '700 24px "Public Sans", sans-serif';
    ctx.fillText("PAINEL DE CALOR DE PORTO ALEGRE", 60, 58);
    ctx.textAlign = "right";
    ctx.font = '500 24px "Public Sans", sans-serif';
    ctx.fillText(`${rotuloDia(d)}, ${ddmmaaaa(d.data)}`, 1140, 58);


    const nivel = `CALOR NÍVEL ${d.nivel}`;
    ctx.font = '800 54.6px "Public Sans", sans-serif';
    const larguraNivel = ctx.measureText(nivel).width + 100;
    ctx.fillStyle = d.cor_fg;
    caixa(ctx, (1200 - larguraNivel) / 2, 60, larguraNivel, 108, 54);
    ctx.fillStyle = d.cor_bg; ctx.textAlign = "center"; ctx.fillText(nivel, 600, 138);

    // Régua com os 5 níveis logo abaixo do selo; o nível do dia fica maior e contornado.
    const RX = 300, RW = 600, VAO = 6, SEG = (RW - VAO * 4) / 5, RY = 202, RH = 30;
    for (let n = 1; n <= 5; n++) {
      const [bg, fg] = COR_REGUA_NIVEL[n], x = RX + (n - 1) * (SEG + VAO), ehDia = n === d.nivel;
      const yy = ehDia ? RY - 6 : RY, hh = ehDia ? RH + 12 : RH;
      ctx.fillStyle = bg; caixa(ctx, x, yy, SEG, hh, 8);
      if (ehDia) {
        ctx.lineWidth = 4; ctx.strokeStyle = d.cor_fg; ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(x - 5, yy - 5, SEG + 10, hh + 10, 12); else ctx.rect(x - 5, yy - 5, SEG + 10, hh + 10);
        ctx.stroke();
      }
      ctx.textAlign = "center"; ctx.fillStyle = fg; ctx.font = `800 ${ehDia ? 26 : 20}px "Public Sans", sans-serif`;
      ctx.fillText(String(n), x + SEG / 2, yy + hh / 2 + (ehDia ? 9 : 7));
      ctx.fillStyle = d.cor_fg; ctx.font = `${ehDia ? 800 : 500} 17px "Public Sans", sans-serif`;
      ctx.fillText(nomeNivel(n), x + SEG / 2, RY + RH + 34);
    }

    // Motivo centralizado e em negrito, abaixo da régua.
    ctx.fillStyle = d.cor_fg; ctx.font = '700 29px "Public Sans", sans-serif';
    let y = desenharTexto(ctx, d.motivo, 60, 314, 1080, 34, 2, true);
    ctx.textAlign = "left";

    const atual = sensacaoAgora(d), temUV = d.uv && apresentarUV(d.uv.max) != null;
    const janela = d.janela_ini != null ? `${d.janela_ini}h às ${d.janela_fim}h` : "sem janela crítica ativa";
    const sensacao = atual ? `Sensação térmica atual: ${grau(atual.valor)} (${atual.hora})`
      : `Sensação térmica: previsão para ${rotuloDia(d).toLowerCase()}`;
    const uv = temUV ? `UV máx.: ${apresentarUV(d.uv.max)} · ${nivelUV(d.uv.max).nome}` : "UV máx.: indisponível nesta atualização";
    const linhasInfo = [
      `Horário mais crítico: ${janela}`,
      sensacao,
      uv,
      `Máxima do dia: ${grau(d.sensacao.max)} às ${d.sensacao.h_max}`,
    ];

    // Um único quadro branco, quatro linhas e um círculo preenchido por linha.
    const compacto = y > 356, quadroTopo = y + 8, alturaQuadro = 180;
    ctx.fillStyle = "rgba(255,255,255,.45)"; caixa(ctx, 50, quadroTopo, 1100, alturaQuadro, 16);
    ctx.fillStyle = d.cor_fg; ctx.font = `650 ${compacto ? 23 : 25}px "Public Sans", sans-serif`;
    linhasInfo.forEach((texto, i) => {
      const baseline = quadroTopo + 34 + i * 39;
      ctx.beginPath(); ctx.arc(78, baseline - 8, 6, 0, Math.PI * 2); ctx.fill();
      ctx.fillText(texto, 98, baseline);
    });
    y = quadroTopo + alturaQuadro;

    ctx.font = '700 24px "Public Sans", sans-serif';
    ctx.fillText(d.nivel > 1 ? "O que fazer" : "Recomendações", 60, y + (compacto ? 24 : 32));
    ctx.font = `400 ${compacto ? 20 : 23}px "Public Sans", sans-serif`;
    y += compacto ? 50 : 64;
    d.publico.slice(0, 2).forEach((texto) => {
      y = desenharTexto(ctx, `• ${texto}`, 60, y, 1080, compacto ? 22 : 29, 2) + (compacto ? 4 : 7);
    });
    ctx.fillStyle = d.cor_fg; ctx.font = '500 19px "Public Sans", sans-serif';
    ctx.textAlign = "right"; ctx.fillText("ciscpoa.github.io/Painel_Sensacao_Termica_POA/", 1140, canvas.height - 24);
    return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  }

  async function compartilhar(d) {
    const botao = document.querySelector(".compartilhar");
    botao.disabled = true; botao.textContent = "Gerando imagem…";
    try {
      const blob = await criarImagemAlerta(d);
      const arquivo = new File([blob], `alerta-calor-${d.data}.png`, { type: "image/png" });
      const texto = textoCompartilhamento(d);
      if (navigator.canShare && navigator.canShare({ files: [arquivo] })) {
        await navigator.share({ title: "Painel de Calor de Porto Alegre", text: texto, files: [arquivo] });
      } else if (navigator.share) {
        await navigator.share({ title: "Painel de Calor de Porto Alegre", text: texto });
      } else {
        window.open(`https://wa.me/?text=${encodeURIComponent(texto)}`, "_blank", "noopener");
      }
    } catch (erro) {
      if (erro.name !== "AbortError") window.open(`https://wa.me/?text=${encodeURIComponent(textoCompartilhamento(d))}`, "_blank", "noopener");
    } finally {
      botao.disabled = false; botao.textContent = "Compartilhar alerta";
    }
  }

  async function baixarImagemAlerta(d) {
    const botao = document.querySelector(".baixar-png");
    botao.disabled = true; botao.textContent = "Gerando…";
    try {
      const blob = await criarImagemAlerta(d), url = window.URL.createObjectURL(blob);
      const a = el("a", { href: url, download: `alerta-calor-${d.data}.png` });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } finally {
      botao.disabled = false; botao.textContent = "Baixar PNG";
    }
  }

  // ------------------------------------------------------------------ régua dos 5 níveis do protocolo
  // Mesmas cores da mensagem interna (calor/mensagem.py); o nível do dia fica maior e contornado.
  const COR_REGUA_NIVEL = { 1: ["#16a34a", "#ffffff"], 2: ["#eab308", "#422006"], 3: ["#ea580c", "#ffffff"], 4: ["#dc2626", "#ffffff"], 5: ["#7e22ce", "#ffffff"] };
  const nomeNivel = (n) => (P.niveis && P.niveis[n] && P.niveis[n].nome) || `Nível ${n}`;
  function reguaNiveis(d) {
    return el("div", { class: "regua-niveis", role: "img", "aria-label": `Escala do Calor Nível 1 a 5. Nível do dia: ${d.nivel}, ${nomeNivel(d.nivel)}.` },
      el("div", { class: "rn-barra" }, ...[1, 2, 3, 4, 5].map((n) => {
        const [bg, fg] = COR_REGUA_NIVEL[n];
        return el("span", { class: n === d.nivel ? "atual" : null, style: `background:${bg};color:${fg}${n === d.nivel ? `;outline-color:${d.cor_fg}` : ""}` }, String(n));
      })),
      el("div", { class: "rn-nomes", "aria-hidden": "true" }, ...[1, 2, 3, 4, 5].map((n) => el("span", { class: n === d.nivel ? "atual" : null }, nomeNivel(n)))));
  }

  // ------------------------------------------------------------------ dia escolhido: alerta, sensação e tempo
  function renderAlerta() {
    const d = DIAS[selecionado], a = $("alerta");
    a.style.background = d.cor_bg; a.style.color = d.cor_fg;
    trocar(a,
      el("div", { class: "nivel-nome" },
        el("div", { class: "nivel" }, el("span", { class: "num", style: `background:${d.cor_fg};color:${d.cor_bg}` }, `Calor Nível ${d.nivel}`)),
        reguaNiveis(d)),
      el("p", { class: "motivo" }, d.motivo),
      d.janela_ini != null ? el("div", { class: "janela" }, `Horário mais crítico: ${d.janela_ini}h às ${d.janela_fim}h`) : null,
      el("h3", {}, d.nivel > 1 ? "O que fazer" : "Recomendações"),
      el("ul", {}, ...d.publico.map((t) => el("li", {}, t))),
      el("div", { class: "rodape-alerta" },
        el("div", { class: "compartilhar-grupo" },
          el("button", { class: "compartilhar", type: "button", style: `background:${d.cor_fg};color:${d.cor_bg};border:1px solid ${d.cor_fg}`, onclick: () => compartilhar(d) }, "Compartilhar alerta"),
          el("button", { class: "baixar-png", type: "button", onclick: () => baixarImagemAlerta(d) }, "Baixar PNG")),
        el("span", { class: "quando" }, `${rotuloDia(d)}, ${ddmmaaaa(d.data)}`)),
    );
  }

  function regua(valor, atual = false) {
    const MIN = -10, MAX = 50, pos = (v) => ((Math.max(MIN, Math.min(MAX, v)) - MIN) / (MAX - MIN)) * 100;
    const segs = FAIXAS.map((f) => ({ ...f, a: Math.max(f.de, MIN), b: Math.min(f.ate, MAX) })).filter((s) => s.b > s.a);
    const barra = el("div", { class: "barra" }, ...segs.map((s) => el("span", { title: rotuloFaixa(s), style: `flex:${s.b - s.a};background:${s.cor}` })),
      el("i", { class: "marcador", style: `left:${pos(valor)}%` }));
    const marcas = FAIXAS.map((f) => f.de).filter((v) => v > MIN && v < MAX);
    const ticks = el("div", { class: "ticks" }, ...marcas.map((t) => el("span", {
      style: `left:${pos(t)}%;top:3px` }, `${t}°C`)));
    return el("div", { class: "regua", role: "img", "aria-label": `${atual ? "Sensação térmica atual" : "Sensação térmica máxima"} de ${f0(valor)} °C, faixa ${faixa(valor).nome}` }, barra, ticks);
  }

  function segmentosFaixa(d, f) {
    const grupos = [];
    let inicio = -1, fim = -1;
    const fechar = () => { if (inicio >= 0) grupos.push({ inicio, fim }); inicio = fim = -1; };
    H.sensacao.forEach((v, i) => {
      if (!H.tempo[i].startsWith(d.data)) { fechar(); return; }
      const dentro = v >= f.de && v < f.ate;
      if (dentro && inicio < 0) { inicio = fim = i; }
      else if (dentro && i === fim + 1) { fim = i; }
      else if (dentro) { fechar(); inicio = fim = i; }
      else { fechar(); }
    });
    fechar();
    return grupos;
  }

  const textoPeriodo = (g) => {
    const a = H.tempo[g.inicio].slice(11, 13), b = H.tempo[g.fim].slice(11, 13);
    return g.inicio === g.fim ? `${a}h` : `${a}h às ${b}h`;
  };
  const textoPeriodos = (grupos) => grupos.map(textoPeriodo).join(" · ");
  // A rota nova da Helper (02/12/2026) não publica umidade; ela é estimada pelo ECMWF IFS.
  const urEstimada = (p) => Boolean(p && p.ur_fonte && !String(p.ur_fonte).startsWith("Helper"));
  const listaPeriodos = (grupos) => el("ul", { class: "lista-periodos" }, ...grupos.map((g) => el("li", {}, textoPeriodo(g))));

  // Radiação solar da estação: o cálculo usa a da Helper quando ela é medida; senão, a do satélite GOES-19.
  function notaRadiacao(p) {
    const helper = Number(p.ghi_helper_wm2), usada = Number(p.ghi_wm2);
    if (p.ghi_wm2 == null || !Number.isFinite(usada)) return null;
    if (usada <= 0 && !(helper > 0)) return null;  // noite
    const satelite = String(p.fonte_radiacao || "").includes("GOES");
    if (satelite && p.ghi_helper_wm2 != null && Number.isFinite(helper)) {
      const motivo = p.radiacao_helper_derivada_uv === true ? ", porque o valor da estação acompanha o índice UV e fica abaixo do real" : "";
      return el("p", { class: "nota-radiacao" },
        `Radiação solar informada pela estação: ${f0(helper)} W/m². O cálculo usa a do satélite GOES-19 (${f0(usada)} W/m²)${motivo}.`);
    }
    return el("p", { class: "nota-radiacao" }, satelite
      ? `Radiação solar do satélite GOES-19: ${f0(usada)} W/m².`
      : `Radiação solar medida na estação: ${f0(usada)} W/m².`);
  }

  function renderSensacao() {
  const d = DIAS[selecionado], est = estacaoSelecionada;
  const atual = sensacaoAgora(d), ehAtual = atual !== null;
  const modoEst = est != null;

  const valor = modoEst ? est.utci_c : (ehAtual ? atual.valor : d.sensacao.max);
  const hora = modoEst ? (est.observed_at_local || "leitura atual") : (ehAtual ? `às ${atual.hora}` : `às ${d.sensacao.h_max}`);
  const grupos = FAIXAS.map((f) => ({ f, periodos: segmentosFaixa(d, f) })).filter((g) => g.periodos.length)
    .sort((a, b) => a.f.de - b.f.de);

  const ventoKmh = est?.vento_ms == null ? null : Number(est.vento_ms) * 3.6;
  const rajadaKmh = est?.vento_rajada_ms == null ? null : Number(est.vento_rajada_ms) * 3.6;
  const uvHelper = est?.uv_helper_diagnostico ?? est?.uv ?? null;

  trocar($("sensacao"),
    el("h2", { class: "rotulo" },
      modoEst ? `Sensação térmica · ${est.estacao}` : (ehAtual ? "Sensação térmica atual" : "Sensação térmica máxima"),
      el("small", {}, modoEst ? "leitura da estação selecionada no mapa" : (ehAtual ? "" : "pico previsto para o dia selecionado"))),
    modoEst ? el("div", { class: "banner-estacao" },
      el("span", {}, "Estação: ", el("strong", {}, est.estacao), ` (${est.faixa || "—"})`),
      el("button", { class: "btn-voltar", type: "button", onclick: () => { estacaoSelecionada = null; renderSensacao(); } }, "Voltar")) : null,
    el("div", { class: "valor" },
      el("strong", {}, grau(valor)),
      el("span", { class: "hora" }, hora)),
        modoEst ? el("div", { class: "grade-estacao" },

      // Primeira linha
      el("div", {},
        el("span", {}, "Temperatura do ar"),
        el("strong", {}, est.ta_c == null ? "—" : `${f1(est.ta_c)} °C`)
      ),

      el("div", {},
        el("span", {}, "Chuva"),
        el("strong", {}, est.chuva_mm == null ? "—" : `${f1(est.chuva_mm)} mm`)
      ),

      el("div", {},
        el("span", {}, urEstimada(est) ? "Umidade (estimada)" : "Umidade"),
        el("strong", {}, est.ur_pct == null ? "—" : `${f0(est.ur_pct)}%`)
      ),

      // Segunda linha
      el("div", {},
        el("span", {}, "Índice UV"),
        el("strong", {}, uvHelper == null ? "—" : f1(uvHelper))
      ),

      el("div", {},
        el("span", {}, "Vento"),
        el("strong", {}, ventoKmh == null ? "—" : `${f1(ventoKmh)} km/h`)
      ),

      el("div", {},
        el("span", {}, "Rajada de vento"),
        el("strong", {}, rajadaKmh == null || !Number.isFinite(rajadaKmh)
          ? "—"
          : `${f1(rajadaKmh)} km/h`)
      ),
    ) : (ehAtual ? el("p", { class: "maximo" }, `Máxima prevista hoje: ${grau(d.sensacao.max)} às ${d.sensacao.h_max}`) : null),
    modoEst ? notaRadiacao(est) : null,
    valor != null ? regua(valor, modoEst || ehAtual) : null,
    el("div", { class: "rotulo-grupo" }, "Quantas horas do dia ficam em cada faixa de estresse térmico"),
    el("div", { class: "horas", "aria-label": "Quantidade de horas do dia em cada faixa de estresse térmico" }, ...grupos.map(({ f, periodos }) => {
      const total = periodos.reduce((n, g) => n + g.fim - g.inicio + 1, 0), periodo = textoPeriodos(periodos);
      const rotulo = f.nome === "Sem estresse térmico" ? "Sem estresse térmico" : `Estresse térmico ${f.rotulo.replace(/^estresse\s+/, "")}`;
      const horas = `${total} ${total === 1 ? "hora" : "horas"}`;
      return el("div", { class: "faixa-horas", style: `background:${f.cor};color:${textoFaixa(f)}`, title: `${horas} no dia · ${f.rotulo} · ${periodo}` },
        el("div", { class: "resumo-faixa" }, el("b", {}, horas), el("span", { class: "texto-resumo" }, " no dia")),
        listaPeriodos(periodos),
        el("span", { class: "rotulo-estresse" }, rotulo));
    })),
    el("p", { class: "explica" }, "A sensação térmica é calculada a partir da temperatura do ar, radiação solar, umidade e vento. Os alertas consideram também a duração do calor e o acúmulo entre dias."),
  );
}

  const INMET_CORES = {
    Amarelo: { bg: "#fef08a", fg: "#713f12", borda: "#eab308", rotulo: "Perigo potencial" },
    Laranja: { bg: "#fed7aa", fg: "#7c2d12", borda: "#ea580c", rotulo: "Perigo" },
    Vermelho: { bg: "#fecaca", fg: "#7f1d1d", borda: "#dc2626", rotulo: "Grande perigo" },
  };

  function avisosInmetDoDia(d) {
    const info = P.inmet;
    if (!info || !info.consultado) return { consultado: false, lista: [] };
    const todos = [...(info.alertas || []), ...(info.alertas_futuros || [])];
    const vistos = new Set();
    const lista = [];
    for (const a of todos) {
      const chave = `${a.severidade}|${a.tipo}|${a.inicio}|${a.fim}`;
      if (vistos.has(chave)) continue;
      vistos.add(chave);
      const ini = a.inicio ? a.inicio.slice(0, 10) : null;
      const fim = a.fim ? a.fim.slice(0, 10) : null;
      const cabeNoDia = (!ini && !fim)
        ? d.data === AGORA.data
        : ((!ini || ini <= d.data) && (!fim || fim >= d.data));
      if (cabeNoDia) lista.push(a);
    }
    return { consultado: true, lista };
  }

  function formatarJanelaInmet(ini, fim) {
    const fmt = (s) => (!s ? null : (s.length >= 16 ? `${ddmm(s)} ${s.slice(11, 16)}` : ddmm(s)));
    const a = fmt(ini), b = fmt(fim);
    if (a && b) return `${a} → ${b}`;
    if (a) return `a partir de ${a}`;
    if (b) return `até ${b}`;
    return "vigência não informada";
  }

  function renderAvisosINMET(d) {
    const { consultado, lista } = avisosInmetDoDia(d);
    let corpo;
    if (!consultado) {
      corpo = el("p", { class: "inmet-vazio" }, "Avisos do INMET indisponíveis nesta atualização.");
    } else if (!lista.length) {
      corpo = el("p", { class: "inmet-vazio inmet-ok" }, "Nenhum aviso meteorológico vigente do INMET para Porto Alegre neste dia.");
    } else {
      corpo = el("div", { class: "inmet-lista" }, ...lista.map((a) => {
        const cor = INMET_CORES[a.severidade] || INMET_CORES.Amarelo;
        return el("div", {
          class: "inmet-item",
          style: `background:${cor.bg};color:${cor.fg};border-left:5px solid ${cor.borda}`,
        },
          el("div", { class: "inmet-topo" },
            el("strong", {}, a.tipo || a.descricao || "Aviso meteorológico"),
            el("span", { class: "inmet-sev", style: `background:${cor.fg};color:${cor.bg}` }, `${a.severidade} · ${cor.rotulo}`)),
          el("div", { class: "inmet-vigencia" }, `Vigência: ${formatarJanelaInmet(a.inicio, a.fim)}`),
        );
      }));
    }
    return el("div", { class: "inmet-bloco" },
      el("div", { class: "inmet-cab" },
        el("h3", {}, "Avisos meteorológicos (INMET)"),
        el("a", { href: "https://avisos.inmet.gov.br/", target: "_blank", rel: "noopener noreferrer" }, "INMET ↗")),
      corpo);
  }

  function renderUV() {
    const d = DIAS[selecionado], info = d.uv, alvo = $("uv");
    const blocoInmet = renderAvisosINMET(d);
    if (!info || apresentarUV(info.max) == null) {
      trocar(alvo,
        el("h2", { class: "rotulo" }, "Índice ultravioleta (UV)", el("small", {}, "radiação solar e proteção")),
        el("p", { class: "indisponivel" }, "Índice UV indisponível nesta atualização. Consulte novamente na próxima atualização da previsão."),
        blocoInmet);
      return;
    }
    const maximo = apresentarUV(info.max), iAtual = indiceHoraAtual(d.data);
    const uvAtual = iAtual >= 0 && H.uv ? apresentarUV(H.uv[iAtual]) : null;
    const ehAtual = uvAtual != null, valor = ehAtual ? uvAtual : maximo;
    const fx = ehAtual ? nivelUV(H.uv[iAtual]) : nivelUV(info.max);
    const hora = ehAtual ? H.tempo[iAtual].slice(11, 16) : info.h_max;
    trocar(alvo,
      el("h2", { class: "rotulo" }, "Índice ultravioleta (UV)", el("small", {}, ehAtual ? "valor da hora mais recente" : "máximo previsto no dia")),
      el("div", { class: "valor-uv" }, el("strong", { "aria-label": `${ehAtual ? "Índice UV atual" : "Índice UV máximo"} ${valor}`, style: `color:${fx.cor_fg}` }, String(valor)),
        el("span", { class: "pilula-faixa", style: `background:${fx.cor_bg};color:${fx.cor_fg}` }, fx.nome),
        el("span", { class: "hora" }, `às ${hora}`)),
      ehAtual ? el("p", { class: "maximo-uv" }, `Máxima prevista hoje: UV ${maximo} · ${nivelUV(info.max).nome} às ${info.h_max}`) : null,
      el("div", { class: "escala-uv", role: "img", "aria-label": `Escala UV: ${fx.nome}, valor ${valor}` }, ...niveisUV.map((f) =>
        el("span", { style: `--cor-uv:${f.cor_fg}`, title: f.nome, "aria-current": f.nome === fx.nome ? "true" : null }, `${f.min}${f.max == null ? "+" : `–${f.max}`}`))),
      !ehAtual && info.max_ceu_limpo != null ? el("p", { class: "agora-uv" }, `Céu limpo: UV máx. ${apresentarUV(info.max_ceu_limpo)}`) : null,
      el("p", { class: "cuidado-uv" }, fx.cuidado),
      el("p", { class: "explica" }, "Referência: ", el("a", { href: "https://www.who.int/publications/i/item/9241590076", target: "_blank", rel: "noopener" }, "Global Solar UV Index — OMS")),
      blocoInmet,
    );
  }

  // ------------------------------------------------------------------ cartões dos dias
  function renderDias() {
    trocar($("dias"), ...DIAS.map((d, i) => {
      const fx = faixa(d.sensacao.max), chuva = chuvaDia(d), p = d.poaclima;
      const uvMax = d.uv ? apresentarUV(d.uv.max) : null, uvNivel = d.uv ? nivelUV(d.uv.max) : null;
      return el("button", {
        class: "dia", type: "button", "aria-pressed": String(i === selecionado),
        "aria-label": `${rotuloDia(d)} ${ddmm(d.data)}: Calor Nível ${d.nivel}; sensação térmica até ${f0(d.sensacao.max)} °C`,
        onclick: () => { estacaoSelecionada = null; selecionado = i; renderTudo(); },
      },
        el("div", { class: "cab" }, el("b", {}, rotuloDia(d)), el("span", {}, ddmm(d.data))),
        el("span", { class: "chip", style: `background:${d.cor_bg};color:${d.cor_fg}` }, `Calor Nível ${d.nivel}`),
        el("div", { class: "sens", title: "Sensação térmica calculada pelo CISC" }, el("span", {}, "Sensação térmica máxima"),
          el("div", {}, el("i", { class: "pt", style: `background:${fx.cor}` }), el("strong", {}, grau(d.sensacao.max)))),
        el("div", { class: "cond" }, icone(d.icone, 28), d.condicao),
        el("div", { class: "info", title: "Previsão diária do PoaClima / Catavento" }, `Temp. ${grau(d.temp.max)} / ${grau(d.temp.min)}`, el("br"),
          `Chuva ${chuva == null ? "—" : `${f1(chuva)} mm`}`, el("br"), `Vento ${f0(p.vento_kmh)} km/h · ${p.vento_dir}`),
        uvMax != null && uvNivel ? el("div", { class: "uv-dia", style: `background:${uvNivel.cor_bg};color:${uvNivel.cor_fg}` }, `UV máx. ${uvMax} · ${uvNivel.nome}`) : null,
        d.noite_quente ? el("span", { class: "marca-noite" }, "Madrugada quente") : null,
      );
    }));
  }

  // ------------------------------------------------------------------ peças dos gráficos
  const largura = (div) => Math.max(280, Math.floor(div.clientWidth || 600));
  const linhaH = (g, x1, x2, y, cor) => g.append("line").attr("x1", x1).attr("x2", x2).attr("y1", y).attr("y2", y).style("stroke", cor).style("stroke-width", 1).attr("shape-rendering", "crispEdges");
  const linhaV = (g, x, y1, y2, cor) => g.append("line").attr("x1", x).attr("x2", x).attr("y1", y1).attr("y2", y2).style("stroke", cor).style("stroke-width", 1).attr("shape-rendering", "crispEdges");
  const texto = (g, x, y, t, { ancora = "start", cor = "var(--muda)", tam = 11.5, peso = 400 } = {}) =>
    g.append("text").attr("x", x).attr("y", y).attr("dy", "0.32em").attr("text-anchor", ancora).style("fill", cor).style("font-size", `${tam}px`).style("font-weight", peso).text(t);
  const dominioX = [T[0], new Date(+T[T.length - 1] + UMA_HORA)];
  const meio = (i) => new Date(+T[i] + UMA_HORA / 2);
  const rotuloHora = (i) => `${SEM[T[i].getUTCDay()]} ${String(T[i].getUTCDate()).padStart(2, "0")}/${String(T[i].getUTCMonth() + 1).padStart(2, "0")}, ${T[i].getUTCHours()}h`;

  function eixoDias(svg, x, m, h, comChuva = false) {
    const fundo = svg.append("g").attr("class", "eixo");
    DIAS.forEach((d, i) => {
      const x0 = x(dataDe(`${d.data}T00:00`)), x1 = x(new Date(+dataDe(`${d.data}T00:00`) + 24 * UMA_HORA));
      if (i === selecionado) fundo.append("rect").attr("x", x0).attr("y", m.t).attr("width", x1 - x0).attr("height", h - m.t - m.b)
        .style("fill", "var(--tinta)").style("fill-opacity", 0.05);
      if (i > 0) linhaV(fundo, x0, m.t - 6, h - m.b, "var(--eixo)");
      const cx = (x0 + x1) / 2, larguraDia = x1 - x0;
      const rotulo = larguraDia > 70 ? `${SEM[dataDe(d.data).getUTCDay()]} ${ddmm(d.data)}` : ddmm(d.data);
      const estilo = { ancora: "middle", cor: i === selecionado ? "var(--tinta)" : "var(--muda)", peso: i === selecionado ? 650 : 400 };
      if (!comChuva) {
        texto(fundo, cx, m.t - 14, rotulo, estilo);
        return;
      }
      const quadro = (centroX, centroY) => {
        const w = 58, h = 18, q = fundo.append("g").attr("class", "mini-quadro");
        q.append("rect").attr("x", centroX - w / 2).attr("y", centroY - h / 2).attr("width", w).attr("height", h).attr("rx", 5)
          .style("fill", "var(--superficie)").style("stroke", "var(--borda)");
        const chuvaPoa = d.poaclima?.chuva_mm;
        texto(q, centroX, centroY, chuvaPoa == null ? "—" : `${f1(chuvaPoa)} mm`,
          { ancora: "middle", cor: "var(--tinta2)", tam: 10, peso: 650 });
      };
      if (larguraDia < 115) {
        texto(fundo, cx, m.t - 28, rotulo, estilo);
        quadro(cx, m.t - 10);
      } else {
        texto(fundo, cx - 4, m.t - 14, rotulo, { ...estilo, ancora: "end" });
        quadro(cx + 33, m.t - 14);
      }
    });
  }
  // Horas no eixo X: 6h, 12h e 18h em telas largas; só 12h nas estreitas
  function eixoHoras(svg, x, h, m, w) {
    const g = svg.append("g").attr("class", "eixo"), marcas = w > 720 ? [6, 12, 18] : [12];
    T.forEach((t, i) => { if (marcas.includes(t.getUTCHours())) texto(g, x(meio(i)), h - m.b + 14, `${t.getUTCHours()}h`, { ancora: "middle" }); });
  }
  function linhaAgora(svg, x, m, h, noTopo = false) {
    if (AGORA.quando < +dominioX[0] || AGORA.quando > +dominioX[1]) return;
    const xa = x(new Date(AGORA.quando));
    const g = svg.append("g").attr("class", "linha-agora");
    g.append("line")
      .attr("x1", xa).attr("x2", xa)
      .attr("y1", m.t).attr("y2", h - m.b)
      .style("stroke", "var(--tinta2)")
      .style("stroke-width", 1.4)
      .style("stroke-dasharray", "4 3")
      .attr("shape-rendering", "crispEdges");

    const ty = noTopo ? m.t + 11 : h - m.b - 11;
    const wTag = 38, hTag = 16;
    const xMax = x.range()[1];
    const tx = xa + 4 + wTag > xMax ? xa - wTag - 4 : xa + 4;

    g.append("rect")
      .attr("x", tx).attr("y", ty - hTag / 2)
      .attr("width", wTag).attr("height", hTag).attr("rx", 4)
      .style("fill", "var(--superficie)")
      .style("fill-opacity", 0.94)
      .style("stroke", "var(--borda)");

    texto(g, tx + wTag / 2, ty, "agora", { ancora: "middle", cor: "var(--tinta)", tam: 10.5, peso: 650 });
  }
  function cruz(svg, x, m, w, h, aoMostrar) {
    const linha = svg.append("line").style("stroke", "var(--tinta2)").style("stroke-width", 1).style("display", "none");
    const pontos = svg.append("g");
    let atual = 0;
    const mostrar = (i, cx, cy) => {
      atual = i;
      const px = x(meio(i));
      linha.attr("x1", px).attr("x2", px).attr("y1", m.t).attr("y2", h - m.b).style("display", null);
      pontos.selectAll("*").remove();
      const r = aoMostrar(i, pontos, px);
      if (cx == null) { const b = svg.node().getBoundingClientRect(); cx = b.left + px; cy = b.top + m.t; }
      mostrarTip(cx, cy, r.titulo, r.linhas);
    };
    const esconder = () => { linha.style("display", "none"); pontos.selectAll("*").remove(); esconderTip(); };
    const indice = (px) => Math.max(0, Math.min(T.length - 1, Math.floor((+x.invert(px) - +T[0]) / UMA_HORA)));
    const selecionarPorHora = (i) => {
      const j = DIAS.findIndex((d) => d.data === H.tempo[i].slice(0, 10));
      if (j >= 0 && j !== selecionado) { selecionado = j; renderTudo(); }
    };
    svg.append("rect").attr("x", m.l).attr("y", m.t).attr("width", w - m.l - m.r).attr("height", h - m.t - m.b).style("fill", "transparent").style("cursor", "crosshair")
      .on("pointermove", (ev) => mostrar(indice(d3.pointer(ev)[0]), ev.clientX, ev.clientY))
      .on("pointerleave", esconder)
      .on("click", (ev) => selecionarPorHora(indice(d3.pointer(ev)[0])));
    svg.attr("tabindex", 0).on("focus", () => mostrar(atual)).on("blur", esconder).on("keydown", (ev) => {
      if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") { ev.preventDefault(); mostrar(Math.max(0, Math.min(T.length - 1, atual + (ev.key === "ArrowLeft" ? -1 : 1)))); }
    });
  }
  // Botão de legenda que mostra/esconde uma série
  const botaoSerie = (rotulo, chave, ligado, aoClicar) => el("button", { type: "button", "aria-pressed": String(ligado), onclick: aoClicar }, chave, rotulo);

  // ------------------------------------------------------------------ gráfico de sensação térmica
  function controlesCalor() {
    const c = estadoCalor;
    trocar($("modelo-calor"), ...Object.entries(MODELOS).map(([k, r]) => el("button", {
      type: "button", "aria-pressed": String(c.modelos[k]), title: `${c.modelos[k] ? "Ocultar" : "Mostrar"} ${r}`,
      onclick: () => { c.modelos[k] = !c.modelos[k]; desenharGraficos(); } },
      el("i", { class: "k-linha", style: `background:${CORES_MODELOS[k]};height:3px` }), r)));
    const alternar = (k) => () => { c[k] = !c[k]; desenharGraficos(); };
    trocar($("legenda-calor"),
      botaoSerie("Sensação térmica", el("i", { class: "k-linha", style: "background:var(--tinta);height:3px" }), c.sensacao, alternar("sensacao")),
      botaoSerie("Temperatura do ar", el("i", { class: "k-linha k-tracejada", style: "color:var(--tinta2)" }), c.temp, alternar("temp")),
      c.sensacao && c.modelos.ecmwf && c.modelos.gfs ? botaoSerie("Diferença entre os modelos", el("i", { class: "k-caixa", style: "background:var(--tinta);opacity:.18" }), c.diferenca, alternar("diferenca")) : null,
      botaoSerie("Pico de cada dia", el("i", { class: "k-caixa", style: "background:var(--tinta);border-radius:50%;width:10px;height:10px" }), c.picos, alternar("picos")),
    );
  }

  function graficoCalor() {
    controlesCalor();
    const c = estadoCalor, ativos = Object.keys(c.modelos).filter((k) => c.modelos[k]);
    const div = $("graf-calor"), w = largura(div), h = Math.round(Math.max(300, Math.min(440, w * 0.36)));
    const m = { t: 34, r: w < 640 ? 12 : 28, b: 26, l: 48 };
    div.replaceChildren();
    const nomesAtivos = ativos.map((k) => MODELOS[k]).join(", ") || "nenhum modelo selecionado";
    const svg = d3.select(div).append("svg").attr("width", w).attr("height", h).attr("role", "img")
      .attr("aria-label", `Sensação térmica e temperatura do ar hora a hora: ${nomesAtivos}`);
    const x = d3.scaleUtc().domain(dominioX).range([m.l, w - m.r]);
    const minM = H.sensacao_ecmwf.map((v, i) => Math.min(v, H.sensacao_gfs[i])), maxM = H.sensacao_ecmwf.map((v, i) => Math.max(v, H.sensacao_gfs[i]));
    // Eixo estável: considera todas as séries, mesmo as escondidas.
    const lo = Math.floor(Math.min(d3.min(H.temp_ecmwf), d3.min(H.temp_gfs), d3.min(minM)) - 2);
    const hi = Math.ceil(Math.max(d3.max(maxM), d3.max(H.temp_ecmwf), d3.max(H.temp_gfs), 30) + 3);
    const y = d3.scaleLinear().domain([lo, hi]).nice(6).range([h - m.b, m.t]);
    const [y0, y1] = y.domain();
    trocar($("faixas-calor"), ...FAIXAS.filter((f) => f.ate > y0 && f.de < y1).map((f) =>
      el("span", {}, el("i", { style: `background:${f.cor}` }), f.nome)));
    const fundo = svg.append("g");
    FAIXAS.forEach((f) => {
      const a = Math.max(f.de, y0), b = Math.min(f.ate, y1);
      if (b <= a) return;
      fundo.append("rect").attr("x", m.l).attr("width", w - m.l - m.r).attr("y", y(b)).attr("height", y(a) - y(b)).style("fill", f.cor).style("fill-opacity", "var(--faixa-op)");
    });
    eixoDias(svg, x, m, h);
    const eixo = svg.append("g").attr("class", "eixo");
    y.ticks(6).forEach((t) => { linhaH(eixo, m.l, w - m.r, y(t), "var(--grade)"); texto(eixo, m.l - 6, y(t), `${f0(t)} °C`, { ancora: "end" }); });
    eixoHoras(svg, x, h, m, w);
    const plot = svg.append("g").attr("class", "series"), idx = T.map((_, i) => i);
    if (c.sensacao && c.modelos.ecmwf && c.modelos.gfs && c.diferenca) {
      plot.append("path").datum(idx).attr("d", d3.area().x((i) => x(meio(i))).y0((i) => y(minM[i])).y1((i) => y(maxM[i])))
        .style("fill", "var(--tinta)").style("fill-opacity", 0.08);
    }
    const linha = (arr, cor, larg, tracejada = false, classe = "") => plot.append("path").datum(idx)
      .attr("class", classe)
      .attr("d", d3.line().x((i) => x(meio(i))).y((i) => y(arr[i])))
      .style("fill", "none").style("stroke", cor).style("stroke-width", larg)
      .style("stroke-dasharray", tracejada ? "7 5" : null).style("stroke-linejoin", "round").style("stroke-linecap", "round");
    // Temperatura: tracejada e fina. UTCI: contínua e mais espessa, sempre por cima.
    ativos.forEach((mod) => { if (c.temp) linha(SERIE.temp[mod], CORES_TEMP[mod], mod === "consenso" ? 2.1 : 1.9, true, `serie-temp serie-${mod}`); });
    ativos.forEach((mod) => { if (c.sensacao) linha(SERIE.sensacao[mod], CORES_MODELOS[mod], mod === "consenso" ? 3.3 : 2.7, false, `serie-utci serie-${mod}`); });
    if (!ativos.length || (!c.sensacao && !c.temp)) {
      texto(plot, (m.l + w - m.r) / 2, (m.t + h - m.b) / 2,
        !ativos.length ? "Escolha pelo menos um modelo acima" : "Ative sensação térmica ou temperatura do ar", { ancora: "middle", cor: "var(--tinta2)", tam: 14, peso: 600 });
    }
    if (c.sensacao && c.picos) ativos.forEach((mod, imodelo) => {
      const U = SERIE.sensacao[mod];
      DIAS.forEach((d) => {
        let im = -1;
        H.tempo.forEach((t, i) => { if (t.startsWith(d.data) && (im < 0 || U[i] > U[im])) im = i; });
        if (im < 0) return;
        const px = x(meio(im)), py = y(U[im]);
        plot.append("circle").attr("class", "pico-utci").attr("cx", px).attr("cy", py).attr("r", 4.5).style("fill", CORES_MODELOS[mod]).style("stroke", "var(--superficie)").style("stroke-width", 2);
        texto(plot, px, py - 12 - imodelo * 12, `${f0(U[im])} °C`, { ancora: "middle", cor: CORES_MODELOS[mod], tam: ativos.length > 1 ? 10.5 : 11.5, peso: 700 });
      });
    });
    if (c.temp && c.picos) ativos.forEach((mod, imodelo) => {
      const TA = SERIE.temp[mod];
      DIAS.forEach((d) => {
        let im = -1;
        H.tempo.forEach((t, i) => { if (t.startsWith(d.data) && (im < 0 || TA[i] > TA[im])) im = i; });
        if (im < 0) return;
        const px = x(meio(im)), py = y(TA[im]);
        plot.append("path").attr("class", "pico-temp").attr("d", `M${px},${py - 5}L${px + 5},${py}L${px},${py + 5}L${px - 5},${py}Z`)
          .style("fill", CORES_TEMP[mod]).style("stroke", "var(--superficie)").style("stroke-width", 1.5);
        texto(plot, px, py + 17 + imodelo * 10, `${f0(TA[im])} °C`, { ancora: "middle", cor: CORES_TEMP[mod], tam: ativos.length > 1 ? 10 : 11, peso: 650 });
      });
    });
    linhaAgora(svg, x, m, h, true);
    cruz(svg, x, m, w, h, (i, g, px) => {
      const linhas = [];
      ativos.forEach((mod) => {
        const cor = CORES_MODELOS[mod];
        if (c.sensacao) {
          const v = SERIE.sensacao[mod][i];
          g.append("circle").attr("cx", px).attr("cy", y(v)).attr("r", 4).style("fill", cor).style("stroke", "var(--superficie)").style("stroke-width", 2);
          linhas.push({ valor: grauC(v), rotulo: `Sensação térmica · ${MODELOS[mod]} · ${faixa(v).nome}`, cor });
        }
        if (c.temp) {
          const v = SERIE.temp[mod][i], corTemp = CORES_TEMP[mod];
          g.append("circle").attr("cx", px).attr("cy", y(v)).attr("r", 3.5).style("fill", corTemp).style("stroke", "var(--superficie)").style("stroke-width", 2);
          linhas.push({ valor: grauC(v), rotulo: `temperatura · ${MODELOS[mod]}`, cor: corTemp });
        }
      });
      linhas.push({ valor: `${f0(H.umidade[i])}%`, rotulo: `umidade · vento ${f0(H.vento[i])} km/h${H.rajadas ? ` · rajadas ${f0(H.rajadas[i])} km/h` : ""}` });
      return { titulo: rotuloHora(i), linhas };
    });
    TABELAS["graf-calor"] = { colunas: ["Hora", "Sensação, média (ensemble) (°C)", "Faixa de estresse", "Sensação ECMWF/IFS", "Sensação NOAA/GFS", "Temp., média (ensemble) (°C)", "Temp. ECMWF/IFS", "Temp. NOAA/GFS", "Umidade (%)", "Vento (km/h)", "Rajadas (km/h)", "UV (NOAA/GFS)"],
      linhas: T.map((_, i) => [rotuloHora(i), f1(H.sensacao[i]), faixa(H.sensacao[i]).nome, f1(H.sensacao_ecmwf[i]), f1(H.sensacao_gfs[i]),
        f1(H.temp[i]), f1(H.temp_ecmwf[i]), f1(H.temp_gfs[i]), f0(H.umidade[i]), f0(H.vento[i]), H.rajadas ? f0(H.rajadas[i]) : "—", H.uv ? apresentarUV(H.uv[i]) ?? "—" : "—"]) };
  }

  // ------------------------------------------------------------------ gráfico de chuva (os dois modelos, sem média)
  function graficoChuva() {
    trocar($("legenda-chuva"), ...CHUVA.map((s) => botaoSerie(s.nome, el("i", { class: "k-caixa", style: `background:${s.cor}` }), estadoChuva[s.id],
      () => { estadoChuva[s.id] = !estadoChuva[s.id]; desenharGraficos(); })));
    const div = $("graf-chuva"), w = largura(div), h = 190;
    const m = { t: w < 640 ? 50 : 38, r: w < 640 ? 12 : 88, b: 26, l: 38 };
    div.replaceChildren();
    const svg = d3.select(div).append("svg").attr("width", w).attr("height", h).attr("role", "img").attr("aria-label", "Chuva prevista por hora, ECMWF/IFS e NOAA/GFS");
    const x = d3.scaleUtc().domain(dominioX).range([m.l, w - m.r]);
    const max = Math.max(d3.max(H.chuva_ecmwf) || 0, d3.max(H.chuva_gfs) || 0);
    const y = d3.scaleLinear().domain([0, Math.max(1, max * 1.1)]).nice(3).range([h - m.b, m.t]);
    eixoDias(svg, x, m, h, true);
    const eixo = svg.append("g").attr("class", "eixo");
    y.ticks(3).forEach((t) => { linhaH(eixo, m.l, w - m.r, y(t), t === 0 ? "var(--eixo)" : "var(--grade)"); texto(eixo, m.l - 6, y(t), f1(t), { ancora: "end" }); });
    eixoHoras(svg, x, h, m, w);
    const visiveis = CHUVA.filter((s) => estadoChuva[s.id]);
    const passo = x(new Date(+T[0] + UMA_HORA)) - x(T[0]);
    const larg = Math.max(1, Math.min(12, (passo - 2) / Math.max(1, visiveis.length)));
    visiveis.forEach((s, j) => s.dados.forEach((v, i) => {
      if (!(v > 0.05)) return;
      const x0 = x(T[i]) + (passo - larg * visiveis.length) / 2 + j * larg, topo = y(v), base = y(0), r = Math.min(2, larg / 2, base - topo);
      svg.append("path").attr("d", `M${x0},${base}V${topo + r}Q${x0},${topo} ${x0 + r},${topo}H${x0 + larg - r}Q${x0 + larg},${topo} ${x0 + larg},${topo + r}V${base}Z`).style("fill", s.cor);
    }));
    const semChuva = visiveis.every((s) => !(d3.max(s.dados) > 0.05));
    if (semChuva) texto(svg, (m.l + w - m.r) / 2, (m.t + h - m.b) / 2, visiveis.length ? "Sem chuva prevista no período" : "Escolha um modelo acima", { ancora: "middle", cor: "var(--tinta2)", tam: 13 });
    linhaAgora(svg, x, m, h, true);
    cruz(svg, x, m, w, h, (i) => ({ titulo: rotuloHora(i), linhas: CHUVA.map((s) => ({ valor: `${f1(s.dados[i])} mm`, rotulo: s.nome, cor: s.cor })) }));
    TABELAS["graf-chuva"] = { colunas: ["Hora", "ECMWF/IFS (mm)", "NOAA/GFS (mm)"], linhas: T.map((_, i) => [rotuloHora(i), f1(H.chuva_ecmwf[i]), f1(H.chuva_gfs[i])]) };
  }
  const abaHoras = $("hora-a-hora");
  function desenharGraficos() {
    esconderTip();
    if (abaHoras && abaHoras.tagName === "DETAILS" && !abaHoras.open) return;
    graficoCalor();
    graficoChuva();
    ["graf-calor", "graf-chuva"].forEach(vistaTabela);
  }
  if (abaHoras && abaHoras.tagName === "DETAILS") {
    abaHoras.addEventListener("toggle", () => {
      if (abaHoras.open) desenharGraficos();
    });
    document.querySelector('a[href="#hora-a-hora"]')?.addEventListener("click", () => {
      abaHoras.open = true;
    });
  }

  // ------------------------------------------------------------------ níveis
  function renderNiveis() {
    trocar($("niveis"), ...[1, 2, 3, 4, 5].map((n) => {
      const c = P.niveis[n];
      return el("div", { class: "nivel-linha" },
        el("span", { class: "chip", style: `background:${c.cor_bg};color:${c.cor_fg}` }, `Calor Nível ${n}`),
        el("p", {}, el("strong", {}, "Quando: "), c.quando),
        el("ul", {}, ...c.publico.map((t) => el("li", {}, t))));
    }));
  }

  // ------------------------------------------------------------------ detalhes técnicos (sem PET e sem índice de calor)
  // Escala do protocolo para as tabelas técnicas (frio detalhado abaixo de 12 °C)
  const corBio = (v) => (v >= 48 ? ["#6b21a8", "#fff"] : v >= 38 ? ["#dc2626", "#fff"] : v >= 34 ? ["#ea580c", "#fff"] : v >= 28 ? ["#facc15", "#111"]
    : v >= 12 ? ["#74c476", "#111"] : v >= 6 ? ["#6baed6", "#111"] : v >= 0 ? ["#3182bd", "#fff"] : ["#08519c", "#fff"]);
  const pilula = (v, hora, cor) => { const [bg, fg] = cor(v); return el("span", { class: "pilula", style: `background:${bg};color:${fg}` }, `${f1(v)} °C (${hora})`); };
  const minMax = (x, cor) => el("span", {}, pilula(x.min, x.h_min, cor), " – ", pilula(x.max, x.h_max, cor));
  let modeloTec = "gfs";
  function renderTecnico() {
    trocar($("modelo-tec"), ...[["ecmwf", "ECMWF/IFS"], ["gfs", "NOAA/GFS"]].map(([k, r]) =>
      el("button", { type: "button", "aria-pressed": String(k === modeloTec), onclick: () => { modeloTec = k; renderTecnico(); } }, r)));
    const linhas = [
      ["PoaClima · condição", (d) => d.condicao],
      ["PoaClima · temperatura máx. / mín.", (d) => `${grau(d.temp.max)} / ${grau(d.temp.min)}`],
      ["PoaClima · chuva", (d) => `${f1(d.poaclima.chuva_mm)} mm`],
      ["PoaClima · umidade máx. / mín.", (d) => `${f0(d.poaclima.umidade_max_pct)}% / ${f0(d.poaclima.umidade_min_pct)}%`],
      ["PoaClima · vento / direção", (d) => `${f0(d.poaclima.vento_kmh)} km/h · ${d.poaclima.vento_dir}`],
      ["Condição do modelo selecionado", (d, x) => x.condicao],
      ["Estabilidade do modelo selecionado", (d, x) => el("span", { class: "pilula", style: `background:${x.estabilidade.bg};color:${x.estabilidade.fg}` }, x.estabilidade.texto)],
      ["Sensação térmica (UTCI)", (d, x) => minMax(x.utci, corBio)],
      ["Temperatura do ar", (d, x) => minMax(x.t2m, corBio)],
      ["Chuva NOAA/GFS, centro / máx. vizinhança", (d) => `${f1(d.modelos.gfs.chuva_mm)} / ${f1(d.modelos.gfs.chuva_max_grade_mm)} mm`],
      ["NMEP NOAA/GFS ≥10 / ≥25 / ≥50 mm", (d) => `${pct(d.modelos.gfs.nmep_10)} / ${pct(d.modelos.gfs.nmep_25)} / ${pct(d.modelos.gfs.nmep_50)}`],
      ["Umidade relativa", (d, x) => `${f0(x.ur_min)}–${f0(x.ur_max)}%`],
      ["Vento / rajada", (d, x) => `${f0(x.vento_min)}–${f0(x.vento_max)} km/h ${x.vento_dir} ${x.vento_seta} · ${f0(x.rajada_max)}`],
      ["Índice UV máximo (NOAA/GFS)", (d) => d.uv && apresentarUV(d.uv.max) != null ? `UV ${apresentarUV(d.uv.max)} · ${nivelUV(d.uv.max).nome} (${d.uv.h_max})` : "—"],
      ["Índice UV, céu limpo (NOAA/GFS)", (d) => d.uv && apresentarUV(d.uv.max_ceu_limpo) != null ? `UV ${apresentarUV(d.uv.max_ceu_limpo)} (${d.uv.h_max_ceu_limpo})` : "—"],
      ["Nível do protocolo · média (ensemble)", (d) => el("span", { class: "pilula", style: `background:${d.cor_bg};color:${d.cor_fg}` }, `Calor Nível ${d.nivel}`)],
      ["Gatilho", (d) => d.gatilho],
      ["Janela crítica", (d) => d.janela],
      ["Mínima da madrugada (0h–6h)", (d) => `${f1(d.tmin_noite)} °C`],
      ["Horas com UTCI ≥28 / ≥32 / ≥34 / ≥38", (d) => `${d.horas_utci_28} / ${d.horas_utci_32} / ${d.horas_utci_34} / ${d.horas_utci_38} h`],
    ];
    trocar($("tabela-tec"), el("table", {}, el("thead", {}, el("tr", {}, el("th", { scope: "col" }, ""), ...DIAS.map((d) => el("th", { scope: "col" }, `${d.dia_semana} ${ddmm(d.data)}`)))),
      el("tbody", {}, ...linhas.map(([rot, f]) => el("tr", {}, el("td", {}, rot), ...DIAS.map((d) => el("td", {}, f(d, d.modelos[modeloTec]))))))));
  }

  // ------------------------------------------------------------------ tema, redimensionamento e início
  const raiz = document.documentElement;
  const escuro = () => (raiz.dataset.theme ? raiz.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
  const rotularTema = () => { $("tema").textContent = escuro() ? "Tema claro" : "Tema escuro"; };
  try { const t = localStorage.getItem("calor-tema"); if (t === "dark" || t === "light") raiz.dataset.theme = t; } catch (e) { /* sem armazenamento */ }
  rotularTema();
  $("tema").addEventListener("click", () => {
    raiz.dataset.theme = escuro() ? "light" : "dark";
    try { localStorage.setItem("calor-tema", raiz.dataset.theme); } catch (e) { /* sem armazenamento */ }
    rotularTema();
  });

  function renderTudo() { renderAlerta(); renderSensacao(); renderUV(); renderDias(); desenharGraficos(); }

  // O atalho "Hoje" também encerra a seleção pontual de uma estação.
  // Assim, o cartão volta a mostrar a sensação térmica atual da cidade.
  document.querySelectorAll('a[href="#hoje"]').forEach((link) => {
    link.addEventListener("click", () => {
      estacaoSelecionada = null;
      const indiceHoje = DIAS.findIndex((dia) => dia.data === AGORA.data);
      if (indiceHoje >= 0) selecionado = indiceHoje;
      renderTudo();
    });
  });
  let espera, larguraAnterior = document.querySelector("main").clientWidth;
  new ResizeObserver(() => {
    const w = document.querySelector("main").clientWidth;
    if (w === larguraAnterior) return;
    larguraAnterior = w; clearTimeout(espera); espera = setTimeout(desenharGraficos, 150);
  }).observe(document.querySelector("main"));
  function iniciarMapa() {
  if (typeof maplibregl === "undefined" || !$("mapa-utci")) return;

  const geojsonVazio = { type: "FeatureCollection", features: [] };
  let estacoesFC = geojsonVazio;
  let territoriosFC = geojsonVazio;
  let alertasSubprefeiturasFC = geojsonVazio;
  let avisosDefesaCivil = null;
  let dadosEstacoesCarregados = false;
  let mapaCarregado = false;
  let mapaEnquadrado = false;
  let enquadramentoAgendado = false;
  let atualizacaoEmAndamento = false;
  let eventosEstacoesRegistrados = false;
  let eventosDefesaCivilRegistrados = false;

  const RMPA = [[-52.22, -30.69], [-50.31, -29.42]];
  const ESTILO_RUAS = "https://tiles.openfreemap.org/styles/liberty";

  // Corrige explicitamente o contraste dos popups em tema escuro e claro.
  if (!document.getElementById("popup-legivel-estilo")) {
    const estiloPopup = document.createElement("style");
    estiloPopup.id = "popup-legivel-estilo";
    estiloPopup.textContent = `
      .maplibregl-popup.popup-legivel {
        z-index: 10000 !important;
      }
      .maplibregl-ctrl-bottom-left {
        z-index: 2 !important;
      }
      .maplibregl-popup.popup-legivel .maplibregl-popup-content {
        color: #111827 !important; background: #ffffff !important;
        font: 14px/1.5 Arial, sans-serif !important;
      }
      .maplibregl-popup.popup-legivel .maplibregl-popup-content * {
        color: #111827 !important;
      }
      .maplibregl-popup.popup-legivel .maplibregl-popup-content a {
        color: #006d77 !important; text-decoration: underline;
      }
    `;
    document.head.append(estiloPopup);
  }

  const map = new maplibregl.Map({
    container: "mapa-utci",
    style: ESTILO_RUAS,
    // Centro inicial provisório. Assim que o GeoJSON chega, o enquadramento
    // definitivo é calculado a partir do bbox real das 17 subprefeituras.
    center: [-51.1556, -30.1000],
    zoom: 9.5,
    maxBounds: RMPA,
    maxPitch: 0,
    attributionControl: true,
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: false }), "top-right");
  map.addControl(controleLegendaDefesaCivil(), "bottom-left");

  function atualizarIndicador(texto, erro = false) {
    const indicador = $("mapa-atualizado");
    if (!indicador) return;
    indicador.textContent = texto;
    indicador.dataset.estado = erro ? "erro" : "normal";
  }

  function ehFeatureCollection(obj) {
    return obj && obj.type === "FeatureCollection" && Array.isArray(obj.features);
  }

  function extrairColecoes(payload) {
    const estacoes = payload?.estacoes || payload?.stations || payload?.pontos_estacoes;
    const territorios = payload?.territorios || payload?.subprefeituras || payload?.territories;
    return {
      estacoes: ehFeatureCollection(estacoes) ? estacoes : null,
      territorios: ehFeatureCollection(territorios) ? territorios : null,
    };
  }

  function horarioLocal(valor) {
    if (!valor) return null;
    const data = new Date(valor);
    if (Number.isNaN(data.getTime())) return null;
    return new Intl.DateTimeFormat("pt-BR", {
      timeZone: "America/Sao_Paulo",
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(data);
  }

  // Níveis publicados pela API regional do POA Clima.
  const CORES_DEFESA_CIVIL = {
    sem_aviso: { cor: "#22c55e", texto: "#ffffff", formato: "circulo", rotulo: "Sem risco (monitoramento)" },
    amarelo: { cor: "#facc15", texto: "#172033", formato: "triangulo", rotulo: "Aviso de atenção" },
    laranja: { cor: "#f97316", texto: "#ffffff", formato: "triangulo", rotulo: "Alerta de risco alto" },
    vermelho: { cor: "#e11d48", texto: "#ffffff", formato: "triangulo", rotulo: "Alerta de risco muito alto" },
    roxo: { cor: "#a855f7", texto: "#ffffff", formato: "triangulo", rotulo: "Alerta de risco extremo" },
    indefinido: { cor: "#64748b", texto: "#ffffff", formato: "triangulo", rotulo: "Consulta não validada" },
  };
  const ESTADO_POR_CRITICALITY = {
    noRisk: "sem_aviso",
    attention_notice: "amarelo",
    high_risk: "laranja",
    very_high_risk: "vermelho",
    extreme_risk: "roxo",
  };

  // ------------------------------------------------------------------
  // Posicionamento dos alertas da Defesa Civil dentro das subprefeituras
  // ------------------------------------------------------------------
  function metricasAnel(ring) {
    if (!Array.isArray(ring) || ring.length < 3) return null;
    let somaCross = 0;
    let somaX = 0;
    let somaY = 0;
    let somaXSimples = 0;
    let somaYSimples = 0;
    let n = 0;

    for (let i = 0; i < ring.length - 1; i++) {
      const a = ring[i];
      const b = ring[i + 1];
      if (!Array.isArray(a) || !Array.isArray(b)) continue;
      const x1 = Number(a[0]), y1 = Number(a[1]);
      const x2 = Number(b[0]), y2 = Number(b[1]);
      if (![x1, y1, x2, y2].every(Number.isFinite)) continue;
      const cross = x1 * y2 - x2 * y1;
      somaCross += cross;
      somaX += (x1 + x2) * cross;
      somaY += (y1 + y2) * cross;
      somaXSimples += x1;
      somaYSimples += y1;
      n += 1;
    }

    if (n === 0) return null;
    if (Math.abs(somaCross) < 1e-14) {
      return { area: 0, centro: [somaXSimples / n, somaYSimples / n] };
    }
    return {
      area: Math.abs(somaCross) / 2,
      centro: [somaX / (3 * somaCross), somaY / (3 * somaCross)],
    };
  }

  function metricasPoligono(anéis) {
    if (!Array.isArray(anéis) || !anéis.length) return null;
    let areaLiquida = 0;
    let somaX = 0;
    let somaY = 0;
    anéis.forEach((anel, indice) => {
      const m = metricasAnel(anel);
      if (!m || !m.area) return;
      const sinal = indice === 0 ? 1 : -1; // desconta os vazios internos
      areaLiquida += sinal * m.area;
      somaX += sinal * m.area * m.centro[0];
      somaY += sinal * m.area * m.centro[1];
    });
    if (areaLiquida <= 1e-14) return null;
    return { area: areaLiquida, centro: [somaX / areaLiquida, somaY / areaLiquida] };
  }

  function centroideGeometria(geometria) {
    if (!geometria) return null;
    const poligonos = geometria.type === "Polygon"
      ? [geometria.coordinates]
      : geometria.type === "MultiPolygon" ? geometria.coordinates : [];
    let areaTotal = 0;
    let somaX = 0;
    let somaY = 0;
    for (const poligono of poligonos) {
      const m = metricasPoligono(poligono);
      if (!m || !m.area) continue;
      areaTotal += m.area;
      somaX += m.area * m.centro[0];
      somaY += m.area * m.centro[1];
    }
    return areaTotal > 0 ? [somaX / areaTotal, somaY / areaTotal] : null;
  }

  function pontoDentroAnel(ponto, ring) {
    if (!Array.isArray(ring) || ring.length < 4) return false;
    const x = Number(ponto[0]), y = Number(ponto[1]);
    let dentro = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const xi = Number(ring[i][0]), yi = Number(ring[i][1]);
      const xj = Number(ring[j][0]), yj = Number(ring[j][1]);
      const cruza = ((yi > y) !== (yj > y)) &&
        (x < ((xj - xi) * (y - yi)) / ((yj - yi) || 1e-15) + xi);
      if (cruza) dentro = !dentro;
    }
    return dentro;
  }

  function pontoDentroGeometria(ponto, geometria) {
    if (!Array.isArray(ponto) || !geometria) return false;
    const poligonos = geometria.type === "Polygon"
      ? [geometria.coordinates]
      : geometria.type === "MultiPolygon" ? geometria.coordinates : [];
    return poligonos.some((poligono) => {
      if (!Array.isArray(poligono) || !poligono.length || !pontoDentroAnel(ponto, poligono[0])) return false;
      return !poligono.slice(1).some((buraco) => pontoDentroAnel(ponto, buraco));
    });
  }

  function boundsGeometria(geometria) {
    let minLon = Infinity, minLat = Infinity, maxLon = -Infinity, maxLat = -Infinity;
    function visitar(valor) {
      if (!Array.isArray(valor)) return;
      if (valor.length >= 2 && typeof valor[0] === "number" && typeof valor[1] === "number") {
        minLon = Math.min(minLon, valor[0]);
        minLat = Math.min(minLat, valor[1]);
        maxLon = Math.max(maxLon, valor[0]);
        maxLat = Math.max(maxLat, valor[1]);
        return;
      }
      valor.forEach(visitar);
    }
    visitar(geometria?.coordinates);
    if (![minLon, minLat, maxLon, maxLat].every(Number.isFinite)) return null;
    return { minLon, minLat, maxLon, maxLat };
  }

  function distanciaMetros(a, b) {
    const latMedia = ((a[1] + b[1]) / 2) * Math.PI / 180;
    const dx = (a[0] - b[0]) * 111320 * Math.cos(latMedia);
    const dy = (a[1] - b[1]) * 110574;
    return Math.hypot(dx, dy);
  }

  // Se o centroide cair fora de um polígono côncavo ou de uma ilha,
  // procura o ponto interno mais próximo dele. ponto_mapa é o fallback
  // representativo calculado no processamento Python.
  function centroInternoSubprefeitura(territorio) {
    const geometria = territorio?.geometry;
    const props = territorio?.properties || {};
    const centroide = centroideGeometria(geometria);
    if (centroide && pontoDentroGeometria(centroide, geometria)) return centroide;

    let melhor = null;
    let melhorDistancia = Infinity;
    const representante = Array.isArray(props.ponto_mapa) ? props.ponto_mapa.map(Number) : null;
    if (representante && pontoDentroGeometria(representante, geometria)) {
      melhor = representante;
      melhorDistancia = centroide ? distanciaMetros(representante, centroide) : 0;
    }

    if (!centroide) return melhor;
    const bounds = boundsGeometria(geometria);
    if (!bounds) return melhor;

    const n = 25;
    for (let ix = 0; ix < n; ix++) {
      const lon = bounds.minLon + ((ix + 0.5) / n) * (bounds.maxLon - bounds.minLon);
      for (let iy = 0; iy < n; iy++) {
        const lat = bounds.minLat + ((iy + 0.5) / n) * (bounds.maxLat - bounds.minLat);
        const candidato = [lon, lat];
        if (!pontoDentroGeometria(candidato, geometria)) continue;
        const distancia = distanciaMetros(candidato, centroide);
        if (distancia < melhorDistancia) {
          melhor = candidato;
          melhorDistancia = distancia;
        }
      }
    }
    return melhor;
  }

  function distanciaTela(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }

  function distanciaPontoSegmentoTela(p, a, b) {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const comprimento2 = dx * dx + dy * dy;
    if (comprimento2 <= 1e-9) return distanciaTela(p, a);
    const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / comprimento2));
    return distanciaTela(p, { x: a.x + t * dx, y: a.y + t * dy });
  }

  // Projeta todos os limites do polígono para pixels. Inclui os anéis internos
  // (vazios) para que nenhum alerta seja colocado junto a uma margem ou lago.
  function obterSegmentosBordaTela(geometria) {
    const poligonos = geometria?.type === "Polygon"
      ? [geometria.coordinates]
      : geometria?.type === "MultiPolygon" ? geometria.coordinates : [];
    const segmentos = [];
    for (const poligono of poligonos) {
      for (const anel of (poligono || [])) {
        for (let i = 0; i < anel.length - 1; i++) {
          const a = anel[i], b = anel[i + 1];
          if (!Array.isArray(a) || !Array.isArray(b)) continue;
          const pa = map.project([Number(a[0]), Number(a[1])]);
          const pb = map.project([Number(b[0]), Number(b[1])]);
          if (![pa.x, pa.y, pb.x, pb.y].every(Number.isFinite)) continue;
          segmentos.push({ a: pa, b: pb });
        }
      }
    }
    return segmentos;
  }

  function distanciaMinimaBordaTela(ponto, segmentos) {
    let menor = Infinity;
    for (const segmento of segmentos) {
      menor = Math.min(menor, distanciaPontoSegmentoTela(ponto, segmento.a, segmento.b));
      if (menor <= 0.5) return 0;
    }
    return menor;
  }

  function limitesSegmentosTela(segmentos) {
    if (!segmentos.length) return null;
    const xs = [], ys = [];
    for (const s of segmentos) {
      xs.push(s.a.x, s.b.x);
      ys.push(s.a.y, s.b.y);
    }
    return {
      minX: Math.min(...xs), maxX: Math.max(...xs),
      minY: Math.min(...ys), maxY: Math.max(...ys),
    };
  }

  function escolherCentroComMargem(territorio, centro, segmentos, margemMinima) {
    const geometria = territorio?.geometry;
    const telaCentro = map.project(centro);
    const margemCentro = distanciaMinimaBordaTela(telaCentro, segmentos);
    if (pontoDentroGeometria(centro, geometria) && margemCentro >= margemMinima) return centro;

    // Primeiro tenta pequenas correções em torno do centroide. A primeira
    // coroa com espaço interno suficiente mantém o marcador visualmente central.
    for (let raio = 4; raio <= 100; raio += 4) {
      let melhor = null;
      let melhorMargem = -Infinity;
      for (let angulo = 0; angulo < 360; angulo += 15) {
        const rad = angulo * Math.PI / 180;
        const tela = {
          x: telaCentro.x + raio * Math.cos(rad),
          y: telaCentro.y + raio * Math.sin(rad),
        };
        const ll = map.unproject([tela.x, tela.y]);
        const candidato = [ll.lng, ll.lat];
        if (!pontoDentroGeometria(candidato, geometria)) continue;
        const margem = distanciaMinimaBordaTela(tela, segmentos);
        if (margem >= margemMinima && margem > melhorMargem) {
          melhor = candidato;
          melhorMargem = margem;
        }
      }
      if (melhor) return melhor;
    }

    // Se o centro estiver numa área muito estreita, procura no território todo
    // um ponto que respeite a margem e seja o mais próximo possível do centro.
    const bounds = limitesSegmentosTela(segmentos);
    if (!bounds) return centro;
    let melhorSeguro = null;
    let melhorDistancia = Infinity;
    let melhorInterior = centro;
    let maiorMargem = margemCentro;
    const colunas = 30, linhas = 30;
    for (let ix = 0; ix < colunas; ix++) {
      const x = bounds.minX + ((ix + 0.5) / colunas) * (bounds.maxX - bounds.minX);
      for (let iy = 0; iy < linhas; iy++) {
        const y = bounds.minY + ((iy + 0.5) / linhas) * (bounds.maxY - bounds.minY);
        const ll = map.unproject([x, y]);
        const candidato = [ll.lng, ll.lat];
        if (!pontoDentroGeometria(candidato, geometria)) continue;
        const margem = distanciaMinimaBordaTela({ x, y }, segmentos);
        const deslocamento = distanciaTela({ x, y }, telaCentro);
        if (margem > maiorMargem) {
          maiorMargem = margem;
          melhorInterior = candidato;
        }
        if (margem >= margemMinima && deslocamento < melhorDistancia) {
          melhorSeguro = candidato;
          melhorDistancia = deslocamento;
        }
      }
    }
    return melhorSeguro || melhorInterior;
  }

  function escolherPontoAlerta(territorio, pontosEstacoes, pontosAlertasAlocados) {
    const geometria = territorio?.geometry;
    const centroide = centroInternoSubprefeitura(territorio);
    if (!centroide || !mapaCarregado) return centroide;

    const segmentos = obterSegmentosBordaTela(geometria);
    if (!segmentos.length) return centroide;

    // A margem é maior que a metade do ícone, mantendo um espaço visível
    // entre o triângulo/círculo e o contorno da subprefeitura.
    const MARGEM_BORDA_PX = 20;
    const DISTANCIA_ESTACAO_PX = 42;
    const DISTANCIA_ALERTA_PX = 38;
    const centro = escolherCentroComMargem(territorio, centroide, segmentos, MARGEM_BORDA_PX);
    const telaCentro = map.project(centro);
    const estacoesTela = pontosEstacoes.map((p) => map.project(p));
    const alertasTela = pontosAlertasAlocados.map((p) => map.project(p));

    function avaliar(tela) {
      const margemBorda = distanciaMinimaBordaTela(tela, segmentos);
      const distanciaEstacao = estacoesTela.length
        ? Math.min(...estacoesTela.map((p) => distanciaTela(tela, p))) : Infinity;
      const distanciaAlerta = alertasTela.length
        ? Math.min(...alertasTela.map((p) => distanciaTela(tela, p))) : Infinity;
      return {
        livre: margemBorda >= MARGEM_BORDA_PX &&
          distanciaEstacao >= DISTANCIA_ESTACAO_PX &&
          distanciaAlerta >= DISTANCIA_ALERTA_PX,
        margemBorda,
        distanciaEstacao,
        distanciaAlerta,
      };
    }

    // Se o centro já estiver protegido das bordas e dos outros símbolos,
    // não desloca: o marcador permanece no centro da subprefeitura.
    if (avaliar(telaCentro).livre) return centro;

    // Havendo colisão, tenta apenas deslocamentos para a direita. Para cada
    // deslocamento horizontal testa primeiro o alinhamento e depois pequenos
    // ajustes verticais. O primeiro ponto livre é o menor deslocamento possível.
    const ajustesVerticais = [0, -4, 4, -8, 8, -12, 12, -16, 16, -20, 20, -24, 24, -28, 28, -32, 32, -40, 40, -48, 48];
    for (let dx = 4; dx <= 180; dx += 4) {
      for (const dy of ajustesVerticais) {
        const ll = map.unproject([telaCentro.x + dx, telaCentro.y + dy]);
        const candidato = [ll.lng, ll.lat];
        if (!pontoDentroGeometria(candidato, geometria)) continue;
        if (avaliar(map.project(candidato)).livre) return candidato;
      }
    }

    // Polígonos estreitos/irregulares: busca somente à direita do centro,
    // mantendo a margem interna e escolhendo a menor distância combinada.
    const bounds = limitesSegmentosTela(segmentos);
    if (!bounds) return centro;
    const inicioX = Math.max(bounds.minX + 2, telaCentro.x + 4);
    if (bounds.maxX <= inicioX) return centro;

    let melhorLivre = null;
    let menorCusto = Infinity;
    let melhorCompromisso = centro;
    let melhorPontuacao = -Infinity;
    const colunas = 42, linhas = 44;
    for (let ix = 0; ix < colunas; ix++) {
      const x = inicioX + ((ix + 0.5) / colunas) * (bounds.maxX - inicioX);
      for (let iy = 0; iy < linhas; iy++) {
        const y = bounds.minY + ((iy + 0.5) / linhas) * (bounds.maxY - bounds.minY);
        const tela = { x, y };
        const ll = map.unproject([x, y]);
        const candidato = [ll.lng, ll.lat];
        if (!pontoDentroGeometria(candidato, geometria)) continue;
        const av = avaliar(tela);
        const dx = x - telaCentro.x;
        if (dx <= 0) continue;
        const custo = dx + Math.abs(y - telaCentro.y) * 0.45;
        if (av.livre && custo < menorCusto) {
          melhorLivre = candidato;
          menorCusto = custo;
        }
        // Fallback para polígonos que não comportam toda a separação ideal:
        // prioriza interior (margem), depois distância dos símbolos existentes.
        const pontuacao = Math.min(av.margemBorda - MARGEM_BORDA_PX,
          av.distanciaEstacao - DISTANCIA_ESTACAO_PX,
          av.distanciaAlerta - DISTANCIA_ALERTA_PX) - custo * 0.015;
        if (pontuacao > melhorPontuacao) {
          melhorPontuacao = pontuacao;
          melhorCompromisso = candidato;
        }
      }
    }
    return melhorLivre || melhorCompromisso;
  }

  function construirAlertasSubprefeituras(fcTerritorios, dadosDC) {
    if (!ehFeatureCollection(fcTerritorios)) return geojsonVazio;

    // O aplicativo oficial publica 17 registros. order corresponde ao NUM do shapefile.
    const regioes = Array.isArray(dadosDC?.regioes) ? dadosDC.regioes : [];
    const porNumero = new Map(regioes.map((regiao) => [Number(regiao.NUM), regiao]));
    const consultaValida = Boolean(
      dadosDC?.consultado && dadosDC?.estrutura_ok && regioes.length === 17 && porNumero.size === 17
    );

    const pontosEstacoes = (estacoesFC?.features || [])
      .map((feature) => feature.geometry?.coordinates)
      .filter((coordenada) => Array.isArray(coordenada) &&
        Number.isFinite(Number(coordenada[0])) && Number.isFinite(Number(coordenada[1])))
      .map((coordenada) => [Number(coordenada[0]), Number(coordenada[1])]);
    const pontosAlertasAlocados = [];
    const territoriosOrdenados = [...fcTerritorios.features].sort((a, b) =>
      Number(a.properties?.NUM ?? 0) - Number(b.properties?.NUM ?? 0)
    );

    const features = territoriosOrdenados.map((territorio) => {
      const props = territorio.properties || {};
      const coordenada = escolherPontoAlerta(territorio, pontosEstacoes, pontosAlertasAlocados);
      if (!Array.isArray(coordenada) || coordenada.length < 2 ||
          !Number.isFinite(Number(coordenada[0])) || !Number.isFinite(Number(coordenada[1]))) return null;
      pontosAlertasAlocados.push([Number(coordenada[0]), Number(coordenada[1])]);

      const numero = Number(props.NUM);
      const id = Number.isFinite(numero) ? numero : 0;
      const regiao = porNumero.get(id);
      const alerta = regiao?.alerta && typeof regiao.alerta === "object" ? regiao.alerta : null;
      let estado = "indefinido";
      if (consultaValida && regiao) {
        estado = ESTADO_POR_CRITICALITY[regiao.criticality] || "indefinido";
        if (!alerta && regiao.criticality === "noRisk") estado = "sem_aviso";
      }
      const estilo = CORES_DEFESA_CIVIL[estado] || CORES_DEFESA_CIVIL.indefinido;
      const icon = `dc-subpref-${id}-${estado}`;

      return {
        type: "Feature",
        geometry: { type: "Point", coordinates: [Number(coordenada[0]), Number(coordenada[1])] },
        properties: {
          NUM: id,
          NOME: String(props.NOME || regiao?.NOME_POACLIMA || "Subprefeitura"),
          NOME_POACLIMA: String(regiao?.NOME_POACLIMA || ""),
          estado,
          rotulo_estado: regiao?.rotulo || estilo.rotulo,
          icone: icon,
          cor: estilo.cor,
          texto_cor: estilo.texto,
          formato: estilo.formato,
          alerta_json: JSON.stringify(alerta),
          consultado: consultaValida,
          estado_publicacao: dadosDC?.estado_publicacao || "nao_validado",
          verificado_em: dadosDC?.verificado_em || "",
          erro_ultima_tentativa: dadosDC?.erro_ultima_tentativa || dadosDC?.erro || "",
          fonte: dadosDC?.fonte || "POA Clima / Defesa Civil de Porto Alegre",
          url_fonte: dadosDC?.url || "https://prefeitura.poa.br/poaclima/",
        },
      };
    }).filter(Boolean);
    return { type: "FeatureCollection", features };
  }

  let reposicionamentoAlertasPendente = false;
  function agendarReposicionamentoAlertas() {
    if (!mapaCarregado || !dadosEstacoesCarregados || reposicionamentoAlertasPendente) return;
    reposicionamentoAlertasPendente = true;
    requestAnimationFrame(() => {
      reposicionamentoAlertasPendente = false;
      if (!mapaCarregado || !dadosEstacoesCarregados) return;
      alertasSubprefeiturasFC = construirAlertasSubprefeituras(territoriosFC, avisosDefesaCivil);
      registrarIconesDefesaCivil(alertasSubprefeiturasFC);
      const fonte = map.getSource("defesa-civil-subprefeituras");
      if (fonte) fonte.setData(alertasSubprefeiturasFC);
    });
  }

  map.on("moveend", agendarReposicionamentoAlertas);
  map.on("zoomend", agendarReposicionamentoAlertas);
  map.on("resize", agendarReposicionamentoAlertas);

  function controleLegendaDefesaCivil() {
    return {
      onAdd() {
        const caixa = document.createElement("div");
        caixa.setAttribute("aria-label", "Legenda dos avisos da Defesa Civil");
        caixa.style.cssText = "margin:0 0 12px 12px;padding:10px 12px;max-width:210px;border-radius:8px;background:rgba(15,30,45,.88);color:#fff;font:12px/1.35 Arial,sans-serif;box-shadow:0 1px 5px rgba(0,0,0,.35)";
        const titulo = document.createElement("strong");
        titulo.textContent = "Nível de alertas da Defesa Civil";
        titulo.style.display = "block";
        titulo.style.marginBottom = "6px";
        caixa.append(titulo);
        // Mesmos símbolos dos marcadores no mapa: círculo para "sem risco" e triângulo para os avisos,
        // para não confundir com os círculos das estações.
        const itens = [
          ["#22c55e", "Normal · sem risco", "circulo"],
          ["#facc15", "Amarelo · aviso de atenção", "triangulo"],
          ["#f97316", "Laranja · risco alto", "triangulo"],
          ["#e11d48", "Vermelho · risco muito alto", "triangulo"],
          ["#a855f7", "Roxo · risco extremo", "triangulo"],
          ["#64748b", "Cinza · consulta não validada", "triangulo"],
        ];
        const SVG = "http://www.w3.org/2000/svg";
        itens.forEach(([cor, rotulo, formato]) => {
          const linha = document.createElement("div");
          linha.style.cssText = "display:flex;align-items:center;gap:7px;margin-top:3px";
          const amostra = document.createElementNS(SVG, "svg");
          amostra.setAttribute("viewBox", "0 0 14 14");
          amostra.setAttribute("width", "14");
          amostra.setAttribute("height", "14");
          amostra.setAttribute("aria-hidden", "true");
          amostra.style.flex = "0 0 14px";
          const forma = document.createElementNS(SVG, formato === "circulo" ? "circle" : "polygon");
          if (formato === "circulo") {
            forma.setAttribute("cx", "7"); forma.setAttribute("cy", "7"); forma.setAttribute("r", "5.6");
          } else {
            forma.setAttribute("points", "7,1.4 12.9,12.4 1.1,12.4");
          }
          forma.setAttribute("fill", cor);
          forma.setAttribute("stroke", "#ffffff");
          forma.setAttribute("stroke-width", "1.2");
          forma.setAttribute("stroke-linejoin", "round");
          amostra.append(forma);
          const texto = document.createElement("span");
          texto.textContent = rotulo;
          linha.append(amostra, texto);
          caixa.append(linha);
        });
        return caixa;
      },
      onRemove() {},
    };
  }

  function registrarIconesDefesaCivil(fc) {
    if (!ehFeatureCollection(fc)) return;
    for (const feature of fc.features) {
      const p = feature.properties || {};
      const id = p.icone;
      if (!id || map.hasImage(id)) continue;
      const canvas = document.createElement("canvas");
      canvas.width = 72;
      canvas.height = 80;
      const ctx = canvas.getContext("2d");
      if (!ctx) continue;
      ctx.save();
      ctx.lineJoin = "round";
      if (p.formato === "circulo") {
        ctx.beginPath();
        ctx.arc(36, 37, 25, 0, Math.PI * 2);
        ctx.fillStyle = p.cor || CORES_DEFESA_CIVIL.sem_aviso.cor;
        ctx.fill();
        ctx.lineWidth = 5;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
      } else {
        ctx.beginPath();
        ctx.moveTo(36, 5);
        ctx.lineTo(69, 69);
        ctx.lineTo(3, 69);
        ctx.closePath();
        ctx.fillStyle = p.cor || CORES_DEFESA_CIVIL.indefinido.cor;
        ctx.fill();
        ctx.lineWidth = 5;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
      }
      ctx.fillStyle = p.texto_cor || "#ffffff";
      ctx.font = "700 25px Arial, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(String(p.NUM ?? ""), 36, p.formato === "circulo" ? 38 : 49);
      ctx.restore();
      map.addImage(id, ctx.getImageData(0, 0, canvas.width, canvas.height), { pixelRatio: 2 });
    }
  }

  function formatarVigenciaDC(valor) {
    if (!valor) return "não informada";
    const data = new Date(valor);
    if (Number.isNaN(data.getTime())) return String(valor);
    return new Intl.DateTimeFormat("pt-BR", {
      timeZone: "America/Sao_Paulo", day: "2-digit", month: "2-digit",
      year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).format(data);
  }

  function popupDefesaCivil(feature) {
    const p = feature.properties || {};
    const caixa = document.createElement("div");
    caixa.className = "popup-conteudo-legivel";
    caixa.style.cssText = "color:#111827 !important;background:#fff;font:14px/1.5 Arial,sans-serif;min-width:220px;max-width:300px";

    const titulo = document.createElement("strong");
    titulo.style.cssText = "display:block;color:#111827 !important;font-size:15px;margin-bottom:7px";
    titulo.textContent = `${p.NUM ? `${p.NUM}. ` : ""}${p.NOME || "Subprefeitura"}`;
    caixa.append(titulo);

    let alerta = null;
    try { alerta = JSON.parse(p.alerta_json || "null"); } catch (_) { alerta = null; }

    if (p.estado === "indefinido") {
      const texto = document.createElement("p");
      texto.style.color = "#111827";
      texto.textContent = "Não foi possível validar os alertas regionais neste ciclo. A ausência de cor não deve ser interpretada como ausência de risco.";
      caixa.append(texto);
      if (alerta) {
        const detalhe = document.createElement("p");
        detalhe.style.color = "#111827";
        detalhe.textContent = `Última leitura conhecida: ${p.rotulo_estado || "alerta regional"}. Vigência até ${formatarVigenciaDC(alerta.fim)}.`;
        caixa.append(detalhe);
      }
      if (p.erro_ultima_tentativa) {
        const erro = document.createElement("small");
        erro.style.color = "#374151";
        erro.textContent = `Falha na última consulta: ${p.erro_ultima_tentativa}`;
        caixa.append(erro);
      }
    } else if (p.estado === "sem_aviso" || !alerta) {
      const texto = document.createElement("p");
      texto.style.color = "#111827";
      texto.textContent = "Sem alerta ativo ou futuro publicado para esta subprefeitura no POA Clima.";
      caixa.append(texto);
    } else {
      const nivel = document.createElement("p");
      nivel.style.cssText = "color:#111827;font-weight:700;margin:5px 0";
      nivel.textContent = p.rotulo_estado || "Alerta da Defesa Civil";
      caixa.append(nivel);

      if (Array.isArray(alerta.tipos) && alerta.tipos.length) {
        const tipos = document.createElement("p");
        tipos.style.color = "#111827";
        tipos.textContent = `Tipo(s): ${alerta.tipos.join(", ")}`;
        caixa.append(tipos);
      }
      const vigencia = document.createElement("p");
      vigencia.style.color = "#111827";
      vigencia.textContent = `Vigência: ${formatarVigenciaDC(alerta.inicio)} → ${formatarVigenciaDC(alerta.fim)}`;
      caixa.append(vigencia);

      if (alerta.ativo_agora === true) {
        const ativo = document.createElement("p");
        ativo.style.cssText = "color:#111827;font-weight:700";
        ativo.textContent = "Alerta vigente neste momento.";
        caixa.append(ativo);
      } else if (alerta.futuro === true) {
        const futuro = document.createElement("p");
        futuro.style.cssText = "color:#111827;font-weight:700";
        futuro.textContent = "Alerta programado para iniciar na vigência informada.";
        caixa.append(futuro);
      }

      if (alerta.descricao) {
        const descricao = document.createElement("p");
        descricao.style.cssText = "color:#111827;white-space:normal";
        descricao.textContent = alerta.descricao;
        caixa.append(descricao);
      }
      if (alerta.fuso_assumido) {
        const notaFuso = document.createElement("small");
        notaFuso.style.color = "#374151";
        notaFuso.textContent = "A fonte não informou fuso horário; foi adotado America/Sao_Paulo.";
        caixa.append(notaFuso);
      }
    }

    const fonte = document.createElement("p");
    fonte.style.cssText = "margin:9px 0 0;color:#111827";
    const linkFonte = document.createElement("a");
    linkFonte.href = p.url_fonte || "https://prefeitura.poa.br/poaclima/";
    linkFonte.target = "_blank";
    linkFonte.rel = "noopener noreferrer";
    linkFonte.textContent = "Abrir POA Clima / Defesa Civil";
    linkFonte.style.cssText = "color:#006d77 !important;text-decoration:underline";
    fonte.append(linkFonte);
    caixa.append(fonte);
    return caixa;
  }

  function calcularBoundsGeoJSON(fc) {
    if (!ehFeatureCollection(fc) || !fc.features.length) return null;

    // O arquivo atual já traz bbox no formato GeoJSON:
    // [longitude mínima, latitude mínima, longitude máxima, latitude máxima].
    if (Array.isArray(fc.bbox) && fc.bbox.length >= 4) {
      const b = fc.bbox.slice(0, 4).map(Number);
      if (b.every(Number.isFinite) && b[0] < b[2] && b[1] < b[3]) {
        return [[b[0], b[1]], [b[2], b[3]]];
      }
    }

    // Fallback para GeoJSON sem bbox na raiz.
    let minLon = Infinity, minLat = Infinity, maxLon = -Infinity, maxLat = -Infinity;
    function percorrerCoordenadas(valor) {
      if (!Array.isArray(valor)) return;
      if (valor.length >= 2 && typeof valor[0] === "number" && typeof valor[1] === "number") {
        const lon = valor[0], lat = valor[1];
        if (Number.isFinite(lon) && Number.isFinite(lat)) {
          minLon = Math.min(minLon, lon);
          minLat = Math.min(minLat, lat);
          maxLon = Math.max(maxLon, lon);
          maxLat = Math.max(maxLat, lat);
        }
        return;
      }
      valor.forEach(percorrerCoordenadas);
    }
    function percorrerGeometria(geometria) {
      if (!geometria) return;
      if (geometria.type === "GeometryCollection") {
        (geometria.geometries || []).forEach(percorrerGeometria);
      } else {
        percorrerCoordenadas(geometria.coordinates);
      }
    }
    fc.features.forEach((feature) => percorrerGeometria(feature.geometry));
    if (![minLon, minLat, maxLon, maxLat].every(Number.isFinite)) return null;
    if (minLon >= maxLon || minLat >= maxLat) return null;
    return [[minLon, minLat], [maxLon, maxLat]];
  }

  function ajustarEnquadramentoInicial() {
    if (mapaEnquadrado || enquadramentoAgendado || !mapaCarregado || !dadosEstacoesCarregados) return;
    const bounds = calcularBoundsGeoJSON(territoriosFC);
    if (!bounds) {
      console.error("Não foi possível calcular o enquadramento: GeoJSON sem extensão válida.");
      return;
    }

    enquadramentoAgendado = true;
    // Espera o navegador concluir o layout do cartão do mapa. Isso evita que
    // fitBounds seja calculado usando dimensões provisórias do contêiner.
    requestAnimationFrame(() => {
      enquadramentoAgendado = false;
      if (mapaEnquadrado || !mapaCarregado || !dadosEstacoesCarregados) return;
      const caixaMapa = map.getContainer().getBoundingClientRect();
      if (caixaMapa.width < 100 || caixaMapa.height < 100) return;

      map.resize();
      map.fitBounds(bounds, {
        padding: { top: 38, right: 38, bottom: 38, left: 38 },
        maxZoom: 11,
        duration: 0,
      });
      mapaEnquadrado = true;
    });
  }

  function atualizarVisibilidadeTerritorios() {
    // Os polígonos das subprefeituras são parte permanente da leitura espacial.
    ["territories-fill", "territories-line"].forEach((id) => {
      if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "visible");
    });
  }

  function instalarCamadasUTCI() {
    if (!mapaCarregado) return;

    if (!map.getSource("territories")) {
      map.addSource("territories", { type: "geojson", data: territoriosFC });
    } else {
      map.getSource("territories").setData(territoriosFC);
    }
    if (!map.getSource("stations")) {
      map.addSource("stations", { type: "geojson", data: estacoesFC });
    } else {
      map.getSource("stations").setData(estacoesFC);
    }

    const firstSymbol = (map.getStyle().layers || []).find((layer) => layer.type === "symbol");
    const before = firstSymbol ? firstSymbol.id : undefined;

    if (!map.getLayer("territories-fill")) {
      const layer = {
        id: "territories-fill",
        type: "fill",
        source: "territories",
        paint: {
          "fill-color": ["coalesce", ["get", "utci_cor"], "#94a3b8"],
          "fill-opacity": 0.34,
        },
      };
      if (before) map.addLayer(layer, before);
      else map.addLayer(layer);
    }
    if (!map.getLayer("territories-line")) {
      const layer = {
        id: "territories-line",
        type: "line",
        source: "territories",
        paint: { "line-color": "#00d9ff", "line-width": 1.6 },
      };
      if (before) map.addLayer(layer, before);
      else map.addLayer(layer);
    }
    if (!map.getLayer("stations-circles")) {
      map.addLayer({
        id: "stations-circles",
        type: "circle",
        source: "stations",
        paint: {
          "circle-radius": 15,
          "circle-color": ["coalesce", ["get", "cor"], "#94a3b8"],
          "circle-stroke-color": "#172033",
          "circle-stroke-width": 2,
          "circle-opacity": 0.96,
        },
      });
    }
    if (!map.getLayer("stations-labels")) {
      map.addLayer({
        id: "stations-labels",
        type: "symbol",
        source: "stations",
        layout: {
          "text-field": [
            "case",
            ["==", ["get", "utci_c"], null],
            "—",
            ["concat", ["to-string", ["round", ["get", "utci_c"]]], "°C"],
          ],
          "text-size": 11.5,
          "text-allow-overlap": true,
        },
        paint: {
          "text-color": ["coalesce", ["get", "fg"], "#111"],
          "text-halo-color": "rgba(255,255,255,0.7)",
          "text-halo-width": 0.8,
        },
      });
    }

    registrarIconesDefesaCivil(alertasSubprefeiturasFC);
    if (!map.getSource("defesa-civil-subprefeituras")) {
      map.addSource("defesa-civil-subprefeituras", { type: "geojson", data: alertasSubprefeiturasFC });
    } else {
      map.getSource("defesa-civil-subprefeituras").setData(alertasSubprefeiturasFC);
    }
    if (!map.getLayer("defesa-civil-markers")) {
      map.addLayer({
        id: "defesa-civil-markers",
        type: "symbol",
        source: "defesa-civil-subprefeituras",
        layout: {
          "icon-image": ["get", "icone"],
          "icon-size": 0.60,
          "icon-anchor": "center",
          "icon-allow-overlap": true,
          "icon-ignore-placement": true,
        },
      });
    }

    if (!eventosDefesaCivilRegistrados) {
      map.on("click", "defesa-civil-markers", (evento) => {
        const feature = evento.features?.[0];
        if (!feature) return;
        new maplibregl.Popup({ maxWidth: "330px", className: "popup-legivel" })
          .setLngLat(feature.geometry.coordinates)
          .setDOMContent(popupDefesaCivil(feature))
          .addTo(map);
      });
      map.on("mouseenter", "defesa-civil-markers", () => { map.getCanvas().style.cursor = "pointer"; });
      map.on("mouseleave", "defesa-civil-markers", () => { map.getCanvas().style.cursor = ""; });
      eventosDefesaCivilRegistrados = true;
    }

    atualizarVisibilidadeTerritorios();

    if (!eventosEstacoesRegistrados) {
      map.on("click", "stations-circles", (ev) => {
        const feature = ev.features?.[0];
        const p = feature?.properties;
        if (!p) return;
        estacaoSelecionada = p;
        renderSensacao();
        const conteudo = document.createElement("div");
        conteudo.style.cssText = "color:#111827 !important;background:#fff;font:14px/1.5 Arial,sans-serif";
        const titulo = document.createElement("strong");
        titulo.style.color = "#111827";
        titulo.textContent = p.estacao || "Estação Helper";
        const linha1 = document.createElement("div");
        linha1.style.color = "#111827";
        linha1.textContent = `UTCI: ${p.utci_c ?? "—"} °C (${p.faixa ?? "faixa não informada"})`;
        const linha2 = document.createElement("div");
        linha2.style.color = "#111827";
        linha2.textContent = `Ta: ${p.ta_c ?? "—"} °C · UR: ${p.ur_pct ?? "—"}%${urEstimada(p) ? " (estimada)" : ""}`;
        conteudo.append(titulo, linha1, linha2);
        new maplibregl.Popup({ maxWidth: "260px", className: "popup-legivel" })
          .setLngLat(feature.geometry.coordinates)
          .setDOMContent(conteudo)
          .addTo(map);
      });
      map.on("mouseenter", "stations-circles", () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", "stations-circles", () => {
        map.getCanvas().style.cursor = "";
      });
      eventosEstacoesRegistrados = true;
    }
  }

  function atualizarSelecao() {
    if (!estacaoSelecionada) return;
    const nome = estacaoSelecionada.estacao;
    const atual = estacoesFC.features.find((feature) => feature.properties?.estacao === nome);
    estacaoSelecionada = atual ? atual.properties : null;
    renderSensacao();
  }

  async function atualizarDadosEstacoes() {
    if (atualizacaoEmAndamento) return;
    atualizacaoEmAndamento = true;
    atualizarIndicador("Atualizando estações e subprefeituras…");

    try {
      const resposta = await fetch(`dados/estacoes.json?t=${Date.now()}`, {
        cache: "no-store",
        headers: { Accept: "application/json" },
      });
      if (!resposta.ok) throw new Error(`Servidor respondeu HTTP ${resposta.status}`);

      const payload = await resposta.json();
      const colecoes = extrairColecoes(payload);
      if (!colecoes.estacoes || !colecoes.territorios) {
        throw new Error("O arquivo não contém os GeoJSON de estações e subprefeituras esperados.");
      }

      // Só troca os dados depois que ambas as coleções foram validadas.
      estacoesFC = colecoes.estacoes;
      territoriosFC = colecoes.territorios;
      avisosDefesaCivil = payload.alertas_defesa_civil || null;
      alertasSubprefeiturasFC = construirAlertasSubprefeituras(territoriosFC, avisosDefesaCivil);
      dadosEstacoesCarregados = true;
      atualizarCabecalho(payload.atualizado_em);

      if (mapaCarregado) instalarCamadasUTCI();
      atualizarSelecao();
      ajustarEnquadramentoInicial();

      const horario = horarioLocal(
        payload.atualizado_em || payload.gerado_em || payload.timestamp || payload.created_at
      );
      const horarioDC = horarioLocal(avisosDefesaCivil?.verificado_em);
      const consultaDCValida = Boolean(avisosDefesaCivil?.consultado && avisosDefesaCivil?.estrutura_ok);
      const textoDC = consultaDCValida
        ? `Alertas da Defesa Civil de Porto Alegre: ${horarioDC ? ` às ${horarioDC}` : " nesta atualização"}.`
        : "Alertas da Defesa Civil de Porto Alegre: ";
      atualizarIndicador(
        horario
          ? `Estações Meteorológicas atualizadas em ${horario}. ${textoDC}`
          : `Estações Meteorológicas: ${estacoesFC.features.length} pontos atualizados. ${textoDC}`
      );
    } catch (erro) {
      console.error("Falha ao atualizar dados das estações:", erro);
      const jaTemDados = estacoesFC.features.length > 0;
      atualizarIndicador(
        jaTemDados
          ? "Não foi possível atualizar agora. Exibindo a última leitura disponível."
          : "Não foi possível carregar as estações. Nova tentativa em 10 minutos.",
        true
      );
    } finally {
      atualizacaoEmAndamento = false;
    }
  }

  map.on("load", () => {
    mapaCarregado = true;
    if (dadosEstacoesCarregados) {
      alertasSubprefeiturasFC = construirAlertasSubprefeituras(territoriosFC, avisosDefesaCivil);
    }
    instalarCamadasUTCI();
    ajustarEnquadramentoInicial();
    agendarReposicionamentoAlertas();
  });


  // Primeira leitura ao abrir a página e novas leituras a cada 10 minutos (ritmo das estações).
  atualizarDadosEstacoes();
  window.setInterval(atualizarDadosEstacoes, 10 * 60 * 1000);
}
  renderNiveis(); renderTecnico(); renderTudo(); iniciarMapa();
})();
