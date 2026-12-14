# Painel de Sensação Térmica de Porto Alegre

Painel público com a previsão diária do PoaClima/Catavento e os alertas de calor para os próximos
5 dias, pelos gatilhos do Protocolo de Calor de Porto Alegre (Temporada 2026/2027). A página fica
em `docs/` e é publicada pelo GitHub Pages. Uma automação (GitHub Actions) refaz a previsão a cada
3 horas e as estações a cada 10 minutos.

## O que o painel mostra

- **Calor Nível 1 a 5**, com o motivo centralizado em negrito, o horário mais crítico e o que fazer.
  A mesma nomenclatura aparece no alerta principal, nos cartões, na explicação e nos detalhes técnicos.
- **Imagem compartilhável:** selo ampliado e, em um único quadro branco, horário crítico, sensação
  térmica, UV e máxima do dia em quatro linhas com marcadores circulares.
- **Próximos 5 dias:** nível, condição do tempo, máxima e mínima, sensação térmica, chuva e vento.
- **Condições do dia:** tempo, temperaturas, chuva, umidade e vento do PoaClima, centralizados e
  empilhados. A madrugada não aparece nesse card, mas continua no Open-Meteo e nas regras do protocolo.
- **Hora a hora:** sensação térmica (UTCI) e temperatura, com as faixas do protocolo e a diferença
  entre os modelos; chuva por hora.
- **Detalhes técnicos:** valores diários do PoaClima e comparação ECMWF × GFS, UTCI, IBUTG, chuva,
  probabilidade de chuva forte na vizinhança (NMEP), vento e gatilho.

## Fontes e separação dos cálculos

- **PoaClima / Catavento Meteorologia:** condição do tempo e respectivo ícone, temperaturas máxima
  e mínima, chuva diária, umidade máxima/mínima, velocidade e direção do vento. São os dados dos
  cartões públicos e dos totais diários sobre o gráfico de chuva.
- **Open-Meteo (ECMWF/IFS e NOAA/GFS):** Coleta das variáveis necessárias para o cálculo da sensação térmica (UTCI), IBUTG, madrugada, séries horárias,
  índice UV e todos os gatilhos dos alertas. A previsão do PoaClima não entra no cálculo de sensação térmica e dos níveis.

A coleta do PoaClima está em `calor/poaclima.py`. Ela reproduz no GitHub Actions a chamada JSON
pública usada pela aba “Previsão do tempo” do aplicativo, com o cabeçalho `x-timezone`, três
tentativas e validação de esquema, datas e valores. Não exige Selenium nem uma requisição do
navegador de quem abre o painel. Se a fonte falhar ou não cobrir os cinco dias, a geração é
interrompida e a publicação anterior permanece no ar, em vez de misturar fontes sem aviso.

## Página

- Layout fluido (CSS grid e `clamp()`), testado de 320 px (celular) a 2560 px (monitor): 1, 2 ou 3 colunas. Tema claro e escuro.
- A sensação térmica (UTCI), que aciona os gatilhos: quadro próprio com régua das faixas
  do protocolo e horas acima de 28, 34 e 38 °C; destaque nos cartões dos dias e no gráfico hora a hora.
- Gráfico hora a hora com seletor de modelo (Média, ECMWF, GFS) e legenda clicável para mostrar ou
  esconder linhas; fundo com as faixas: < 10 °C (azul), 10–28 °C (verde) e os limites do protocolo.
- Chuva por hora dos dois modelos lado a lado e a estimativa diária do Poaclima.
- Na publicação (GitHub Actions), `gerar_painel.py` carimba a versão nos endereços dos scripts
  (`app.js?v=AAAAMMDDHHMM`), para o navegador não usar arquivos antigos guardados na memória.
- Botão "Compartilhar este alerta" (WhatsApp ou menu de compartilhamento do celular) e imagem de prévia
  (`docs/img/compartilhar.png`) para links enviados em aplicativos.
- Logos em `docs/img/`: barra institucional (DVS/SMS, SUS, Prefeitura de Porto Alegre) e marca do CISC.
- Sem frameworks de CSS: HTML, CSS próprio e D3 (gráficos), sem dependências externas na hora de abrir.

## Versão anterior (cópia de segurança)

A primeira versão do painel (09/11/2026) está guardada de três formas:
- marca de versão `v1` e ramo `painel-v1` no repositório;
- cópia navegável, com dados congelados, em `docs/versao-anterior/`
  (https://ciscpoa.github.io/protocolo_de_calor_Porto_Alegre/versao-anterior/).

Para voltar à versão anterior: `git checkout v1 -- docs/index.html docs/app.js` e enviar (push).

## Como o nível é calculado

Sensação térmica (UTCI) no centro de Porto Alegre (−30,08; −51,21), com o modelo escolhido para cada
dia no arquivo `modelo_gatilhos.txt`: `ensemble` (média do ECMWF IFS e do NOAA GFS, o padrão), `gfs` ou
`ecmwf`. O modelo do dia define a sensação térmica, a temperatura da madrugada e da noite seguinte e o
IBUTG avaliados pelo protocolo, e também a sensação térmica mostrada no painel (sensação atual, cartões,
recomendações, linha "Previsão adotada" do gráfico), nas imagens de compartilhamento e na mensagem
interna. As instruções estão no próprio arquivo; ao salvar na `main`, o painel é recalculado.

| Nível | Gatilho diário |
|---|---|
| 5 Emergência | UTCI ≥ 48 °C por mais de 1 h |
| 4 Perigo | UTCI ≥ 38 °C por mais de 2 h |
| 3 Alerta | UTCI ≥ 34 °C por mais de 2 h |
| 2 Atenção | UTCI ≥ 32 °C por 4 h ou ≥ 28 °C por 7 h: no 1º dia se a madrugada (0h–6h) for ≥ 22 °C; com madrugada de 20–22 °C, a partir do 2º dia seguido |
| 1 Normalidade | abaixo disso, ou calor com madrugada < 20 °C |

Regras entre dias: **persistência** (N2 com madrugada amena só a partir do 2º dia), **rampa** (N1 com UTCI
máx. ≥ 30 °C vira N2 se o dia seguinte for N3+), **acúmulo** (N2 > 3 dias → N3; N3 > 2 dias → N4; N4 ≥ 2 dias
→ N5) e **rescaldo** (depois de N3+, um dia que cairia para N1 fica em N2). Essas regras olham também os
3 dias anteriores à previsão. O horário crítico é o do nível final do dia. Os testes em `tests/` cobrem cada regra.

## Rodar localmente

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q tests     # testes dos gatilhos
.venv/bin/python gerar_painel.py        # baixa a previsão e grava docs/dados/
```

Depois, abra `docs/index.html` no navegador.

| Arquivo | Conteúdo |
|---|---|
| `calor/indices.py` | Geometria solar, Tmrt (ERA5-HEAT), UTCI e IBUTG |
| `calor/protocolo.py` | Gatilhos diários, rampa, acúmulo, rescaldo, estabilidade do tempo e textos para o público |
| `calor/previsao.py` | Download (Open-Meteo), vizinhança de 55 km e probabilidade de chuva (NMEP) |
| `calor/poaclima.py` | Coleta, rótulos e validação da previsão diária do PoaClima/Catavento |
| `gerar_painel.py` | Junta as duas fontes, preserva os alertas e grava `docs/dados/previsao.js` e `previsao.json` |
| `calor/estacoes.py` + `atualizar_estacoes.py` | Estações Helper, Tmrt/UTCI observada e subprefeituras (`docs/dados/estacoes.json`) |
| `calor/mensagem.py` + `gerar_mensagem.py` | Mensagem interna "Calor e trabalho na rua" (hoje + 2 dias) em PDF, fora do site |
| `docs/` | Página do painel (HTML + D3, sem servidor) |
| `.github/workflows/atualizar_painel.yml` | Previsão a cada 3 horas; estações a cada 10 minutos (disparo externo) |
| `.github/workflows/mensagem_interna.yml` | Gera sob demanda o PDF interno da mensagem |

## Mensagem interna "Calor e trabalho na rua" (hoje + 2 dias)

Envio interno para as equipes de saúde que trabalham na rua (ACS, ACE, vigilância, Consultório na
Rua). A mensagem não é publicada no site. Ela traz, para hoje e os dois dias seguintes, o nível de
calor do protocolo, a sensação térmica (UTCI) mínima e máxima com os horários e as horas de estresse
por calor (UTCI ≥ 28 °C) com os períodos de cada faixa, e depois as orientações agrupadas pelo nível
de calor do protocolo, com a ação do nível e o horário crítico de cada dia. A hidratação de um copo a
cada 15 a 20 minutos segue o NIOSH. Os textos ficam em `ORIENTACOES_NIVEL` e `SINAIS_ALERTA` de
`calor/mensagem.py`.

**Pelo GitHub.** Em Actions, escolha "Mensagem interna de calor (PDF)" e clique em Run workflow.
O PDF sai como artefato `mensagem-calor-pdf` no fim da página da execução e fica disponível por
1 dia. Em repositório público, qualquer conta do GitHub logada consegue baixar artefatos enquanto
eles existem, por isso o prazo é curto. Se um dia quiserem senha, o `gerar_mensagem.py` aceita
`--senha-env NOME_DA_VARIAVEL` (AES-256).

**No computador.** Os arquivos vão para `saida/mensagem/`, pasta ignorada pelo git.

```bash
python gerar_mensagem.py                          # PDF e texto do WhatsApp
python gerar_mensagem.py --hoje 2026-12-03        # outra data de referência
python gerar_mensagem.py --formatos pdf,png,html  # outros formatos
```

## Estações Helper

Desde 03/12/2026 a coleta usa a rota documentada pela Helper (revisão 1.5.0):
`api.helpertecnologia.com.br/dashboard/weather-monitor/public/sensors/{hash}`, em que o hash
identifica o contrato de Porto Alegre (pode ser trocado pela variável de ambiente `HELPER_HASH`).
Ela traz as coordenadas e as leituras de temperatura, umidade, pressão, radiação, UV, direção e
velocidade do vento e rajada (em m/s). A Helper renova a resposta a cada 10 minutos, nos minutos
:00, :10, :20, :30, :40 e :50.

A Tmrt usa a mesma metodologia da previsão: a radiação global horizontal é separada em difusa e
direta pelo modelo de Razo, Müller e Witwer, o mesmo que o Open-Meteo usa, e entra no esquema
ERA5-HEAT com a cobertura de nuvens do ECMWF IFS. A radiação vem da estação quando é medida. Em
03/12/2026 o campo `solar_radiation` da Helper era o índice UV multiplicado por 24,2 em todas as
estações (19 a 225 W/m² ao meio-dia de céu limpo, contra 780 a 1036 W/m² do satélite). Enquanto for
assim, o código recusa esse valor e usa a radiação do satélite GOES-19; a fonte de cada estação fica
no campo `fonte_radiacao`. A umidade vem do sensor; se faltar, é estimada pelo ponto de orvalho do
ECMWF IFS (campo `ur_fonte`).

## Disparo externo a cada 10 minutos

A agenda do GitHub Actions (`schedule`) é de melhor esforço e, neste repositório, disparou só 2 a
3 vezes por dia. Para as estações atualizarem 5 minutos depois de cada renovação da Helper, um
agendador externo deve chamar a API do GitHub.

1. Crie um token *fine-grained* no GitHub com acesso só a este repositório e a permissão
   **Actions: Read and write**.
2. Em um agendador (por exemplo cron-job.org ou o servidor local do CISC), crie duas tarefas
   `POST https://api.github.com/repos/ciscpoa/Painel_Sensacao_Termica_POA/actions/workflows/atualizar_painel.yml/dispatches`
   com os cabeçalhos `Authorization: Bearer TOKEN`, `Accept: application/vnd.github+json`,
   `X-GitHub-Api-Version: 2022-11-28` e `Content-Type: application/json`.
   - nos minutos 5, 15, 25, 35, 45 e 55 de cada hora, corpo `{"ref":"main","inputs":{"tarefa":"estacoes"}}`;
   - a cada 3 horas, corpo `{"ref":"main","inputs":{"tarefa":"previsao"}}`.

No servidor do CISC, o mesmo pode ser feito com o GitHub CLI no cron
(`5,15,25,35,45,55 * * * *`):
`gh workflow run atualizar_painel.yml -R ciscpoa/Painel_Sensacao_Termica_POA -f tarefa=estacoes`.
Os `schedule` do workflow continuam como reserva.

## Observações sobre o código de origem

- **UTCI:** usa a implementação de referência da biblioteca pythermalcomfort
- **Tmrt no esquema ERA5-HEAT completo** Di Napoli et al., 2020


## Dados

Previsão diária do [PoaClima](https://prefeitura.poa.br/poaclima/) / Catavento Meteorologia e
previsões ECMWF IFS 0,25° e NOAA GFS (determinísticas e ensembles), via
[Open-Meteo](https://open-meteo.com/) (CC BY 4.0). O painel é informativo e não substitui os avisos
oficiais da Defesa Civil e da Saúde.
