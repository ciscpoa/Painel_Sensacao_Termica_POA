"""Coleta das 10 estações Helper de Porto Alegre e cálculo de Tmrt/UTCI.

A Helper fornece temperatura, umidade, vento médio, rajada, chuva e UV.
O campo solar_radiation é mantido apenas para auditoria: os testes realizados
em 03/12/2026 mostraram solar_radiation = uv_index * 24,2 nas dez estações,
com o mesmo sensor_id e o mesmo horário. Portanto, ele NÃO é usado como GHI.

A radiação de onda curta e a cobertura de nuvens usadas na Tmrt vêm do NOAA
GFS por meio da API GFS do Open-Meteo. São solicitadas as variáveis horárias
instantâneas shortwave_radiation_instant, direct_radiation_instant,
diffuse_radiation_instant e direct_normal_irradiance_instant, além de
cloud_cover e dew_point_2m.

As variáveis instantâneas são interpoladas linearmente para o timestamp real
da observação Helper. Isso evita o erro de associar uma leitura, por exemplo,
às 15:37, à média de radiação da hora anterior ou a um valor de outra hora.
A API também oferece shortwave_radiation sem o sufixo _instant, mas essa
variável é a média da hora precedente; por isso ela não é usada neste código.

A Tmrt continua sendo calculada por indices.tmrt_era5, com GFS para as
componentes de onda curta e cloud_cover do próprio GFS para a correção de onda
longa. Se a umidade da Helper estiver ausente, ela é estimada pelo ponto de
orvalho dew_point_2m do mesmo GFS e pela temperatura observada.

O vento médio medido a 6 m é convertido para 10 m pelo perfil logarítmico.
A UTCI utiliza o vento limitado ao domínio operacional [0,5; 17,0] m/s.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import os
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from . import indices


# ============================================================
# CONFIGURAÇÕES
# ============================================================

FUSO_POA = ZoneInfo("America/Sao_Paulo")

CONTRACT_ID_POA = "61898029-2a65-4789-93b3-d58be1898d93"

HASH_CONTRATO_POA = os.environ.get(
    "HELPER_HASH",
    "c3f68d707fe4be61a660dda49bcd3c9f4c1b09b7a7445ab1bee289f5a5bbbabd",
)

URL_API_HELPER = (
    "https://api.helpertecnologia.com.br/"
    "dashboard/weather-monitor/public/sensors/" + HASH_CONTRATO_POA
)

URL_API_HELPER_PUBLICA = (
    "https://api.helpertecnologia.com.br/"
    "dashboard/weather-monitor/public/sensors/{hash}"
)

PARAMS_API_HELPER: dict[str, str] = {}

CABECALHOS_API_HELPER = {
    "Accept": "application/json",
    "User-Agent": (
        "CISC-Painel-Calor/1.0 "
        "(+https://ciscpoa.github.io/Painel_Sensacao_Termica_POA/)"
    ),
}

# A API Helper publicou solar_radiation = uv_index * 24,2 no teste de
# 03/12/2026. O fator é mantido apenas para auditoria, nunca para calcular Tmrt.
FATOR_RADIACAO_DERIVADA_UV = 24.2
TOLERANCIA_FATOR_UV = 0.15
UV_MINIMO_TESTE_DERIVADA = 0.5

# Open-Meteo: endpoint global GFS. Em Porto Alegre, fora da área RRFS,
# a fonte meteorológica usada por este endpoint é o NOAA GFS global.
URL_OPEN_METEO_GFS = "https://api.open-meteo.com/v1/gfs"

# Recupera horas anteriores e futuras para sempre obter os dois pontos que
# enquadram o horário real da leitura Helper, mesmo em sensores com atraso.
GFS_PAST_HOURS = 48
GFS_FORECAST_HOURS = 24
GFS_INTERVALO_MAXIMO_INTERPOLACAO_MIN = 90.0

MODELO_RADIACAO = "NOAA GFS global via Open-Meteo GFS Forecast API"
MODELO_COBERTURA_NUVENS = (
    "NOAA GFS global via Open-Meteo GFS Forecast API (cloud_cover)"
)
MODELO_UMIDADE = (
    "Estimada: ponto de orvalho NOAA GFS + temperatura observada pela Helper"
)

RESOLUCAO_RADIACAO_MIN = 60

ALTURA_REFERENCIA_UTCI_M = 10.0
ALTURA_ANEMOMETRO_M = 6.0
RUGOSIDADE_Z0_M = 0.01

UTCI_V_MIN_MS = 0.5
UTCI_V_MAX_MS = 17.0
UTCI_TA_MIN_C = -50.0
UTCI_TA_MAX_C = 50.0

LIMITES_POA = (-30.30, -29.90, -51.35, -51.00)


# ============================================================
# ESTAÇÕES HELPER DE PORTO ALEGRE
# ============================================================

# Coordenadas estimadas a partir dos marcadores do mapa PoaClima. Desde a rota
# nova, a API publica latitude e longitude de cada estação, que têm preferência;
# estes valores ficam como reserva (ver _coordenadas_estacao).

HELPER_STATIONS: dict[str, tuple[str, float, float]] = {
    "b8aa5051-0375-48fb-8f77-0e7ee1a46b38":
        ("GUARUJÁ", -30.15648, -51.22308),
    "e79f7137-c615-451c-9313-9d8ae29a3eba":
        ("ILHA DA PINTADA", -30.02788, -51.26012),
    "2436681d-826e-4d58-9733-164451c0edae":
        ("LAMI", -30.22000, -51.10000),
    "1451fe90-a912-43b7-916d-fd0aeb7191ba":
        ("LOMBA DO SABÃO", -30.07747, -51.10469),
    "d822b307-00e9-46d2-b70b-3985bfd5795d":
        ("PASSO DAS PEDRAS", -30.01774, -51.12512),
    "55318570-510f-4b0d-84ba-14c5ee8443ce":
        ("RUA DA REPRESA", -30.06907, -51.18307),
    "5a7d5ec1-3222-44db-88b2-11fedc953050":
        ("SARANDÍ | ASSIS BRASIL", -29.97400, -51.13200),
    "b14fb6bb-7179-4d6b-8b91-0f971c9c87d3":
        ("SARANDÍ | NOVA BRASÍLIA", -29.98900, -51.12100),
    "8ea207c9-248d-43ca-b200-d330b43c3c48":
        ("VILA FARRAPOS", -29.98387, -51.19555),
    "592de9d3-b1e7-4cf3-9aed-39bb94068cc9":
        ("ILHA DOS MARINHEIROS", -29.96240, -51.23315),
}


# ============================================================
# CLASSIFICAÇÃO UTCI
# ============================================================

# Faixas operacionais adaptadas ao contexto subtropical de Porto Alegre
# (a escala universal de Błażejczyk et al., 2013 usa 9–26 / 26–32 / 32–38 °C).
ESCALA_FAIXAS_UTCI = (
    "Regional Porto Alegre (11–28 °C sem estresse; "
    "28–34 °C moderado; 34–38 °C forte)"
)

FAIXAS_UTCI = [
    (-99, 0, "#0d80bf", "#ffffff", "Frio forte"),
    (0, 6, "#3182bd", "#ffffff", "Frio moderado"),
    (6, 11, "#6baed6", "#111111", "Frio leve"),
    (11, 28, "#74c476", "#111111", "Sem estresse térmico"),
    (28, 34, "#facc15", "#111111", "Estresse moderado por calor"),
    (34, 38, "#ea580c", "#ffffff", "Estresse forte por calor"),
    (38, 46, "#dc2626", "#ffffff", "Estresse muito forte por calor"),
    (46, 99, "#6b21a8", "#ffffff", "Estresse extremo por calor"),
]


def _num(v: Any) -> float | None:
    """Converte valores numéricos e rejeita valores inválidos."""
    if v is None or isinstance(v, bool):
        return None
    try:
        n = float(str(v).strip().replace(",", "."))
        if not math.isfinite(n):
            return None
        if n in (9999.0, -9999.0, 999.0, -999.0):
            return None
        return n
    except (TypeError, ValueError):
        return None


def _classificar(valor: float | None) -> tuple[str, str, str]:
    if valor is None or not math.isfinite(valor):
        return "#94a3b8", "#111111", "Sem UTCI calculado"
    for de, ate, cor, fg, nome in FAIXAS_UTCI:
        if de <= valor < ate:
            return cor, fg, nome
    return "#74c476", "#111111", "Sem estresse térmico"


# ============================================================
# LEITURA DOS HORÁRIOS DA API HELPER
# ============================================================

def _as_utc_timestamp(valor: Any) -> pd.Timestamp:
    """Converte datetime/string/Timestamp para pd.Timestamp com fuso UTC."""
    t = pd.Timestamp(valor)
    if t.tzinfo is None:
        return t.tz_localize("UTC")
    return t.tz_convert("UTC")


def _parse_ts(
    est: dict[str, Any],
    agora_utc: datetime,
) -> datetime | None:
    """
    Obtém o horário real das observações meteorológicas.

    Utiliza a leitura essencial mais antiga entre temperatura,
    umidade e velocidade do vento como timestamp de referência para
    interpolar os campos instantâneos do GFS.
    """
    leituras_ts = _ts_leituras_essenciais(est)
    if leituras_ts is not None:
        return leituras_ts

    for k in (
        "updated_at",
        "last_update",
        "timestamp",
        "datetime",
        "reading_time",
        "created_at",
    ):
        raw = est.get(k)
        if raw:
            try:
                dt = datetime.fromisoformat(
                    str(raw).strip().replace("Z", "+00:00")
                )
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass

    return agora_utc if est else None


def _ts_leituras_essenciais(est: dict[str, Any]) -> datetime | None:
    """Horário mais antigo entre as leituras essenciais da estação."""
    leituras = (
        est.get("readings")
        or est.get("sensor_readings")
        or est.get("sensors")
        or []
    )

    timestamps: list[datetime] = []
    essenciais = {"temperature", "humidity", "wind_speed"}

    if isinstance(leituras, list):
        for leitura in leituras:
            if not isinstance(leitura, dict):
                continue
            if leitura.get("sensor_type") not in essenciais:
                continue
            raw = leitura.get("created_at") or leitura.get("timestamp")
            if not raw:
                continue
            try:
                dt = datetime.fromisoformat(
                    str(raw).strip().replace("Z", "+00:00")
                )
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                timestamps.append(dt.astimezone(timezone.utc))
            except (TypeError, ValueError):
                continue

    return min(timestamps) if timestamps else None


# ============================================================
# EXTRAÇÃO DOS SENSORES HELPER
# ============================================================

def _extrair_sensores(est: dict[str, Any]) -> dict[str, Any]:
    """Extrai leituras normalizadas de sensores da resposta da Helper."""
    leituras = est.get("readings")
    if leituras is None:
        leituras = est.get("sensor_readings")
    if leituras is None:
        leituras = est.get("sensors")

    sensores: dict[str, Any] = {}

    if isinstance(leituras, list):
        for leitura in leituras:
            if not isinstance(leitura, dict):
                continue
            tipo = (
                leitura.get("sensor_type")
                or leitura.get("type")
                or leitura.get("name")
            )
            valor = leitura.get("value", leitura.get("valor"))

            # A rota nova publica o vento em km/h; o cálculo usa m/s.
            unidade = str(
                leitura.get("unit") or ""
            ).strip().lower().replace(" ", "")

            if (
                tipo in ("wind_speed", "wind_burst")
                and unidade in ("km/h", "kmh", "km/hr")
            ):
                n_vento = _num(valor)
                valor = None if n_vento is None else n_vento / 3.6

            if tipo:
                sensores[str(tipo)] = valor

    elif isinstance(leituras, dict):
        for tipo, leitura in leituras.items():
            if isinstance(leitura, dict):
                valor = leitura.get("value", leitura.get("valor"))
            else:
                valor = leitura
            sensores[str(tipo)] = valor

    return sensores


# ============================================================
# FUNÇÕES AUXILIARES DE RADIAÇÃO GFS E INTERPOLAÇÃO TEMPORAL
# ============================================================

def _ur_por_ponto_de_orvalho(ta: float, td: float) -> float:
    """Estima umidade relativa pela fórmula de Magnus (Alduchov e Eskridge)."""
    def es(t: float) -> float:
        return 6.1094 * math.exp(17.625 * t / (t + 243.04))

    return float(np.clip(100.0 * es(td) / es(ta), 1.0, 100.0))


def _coordenadas_estacao(
    est: dict[str, Any],
    padrao: tuple[float, float],
) -> tuple[float, float]:
    """Usa coordenadas publicadas pela Helper quando estão na caixa de POA."""
    lat = _num(est.get("latitude")) if est else None
    lon = _num(est.get("longitude")) if est else None
    lat_min, lat_max, lon_min, lon_max = LIMITES_POA

    if (
        lat is not None
        and lon is not None
        and lat_min <= lat <= lat_max
        and lon_min <= lon <= lon_max
    ):
        return lat, lon

    return padrao

def _parse_tempo_utc(valor: Any) -> pd.Timestamp:
    return _as_utc_timestamp(valor)


def _normalizar_respostas(
    payload: Any,
    quantidade_esperada: int,
    fonte: str,
) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(
            payload.get("reason", f"Erro retornado por {fonte}")
        )

    locais = payload if isinstance(payload, list) else [payload]
    if len(locais) != quantidade_esperada:
        raise RuntimeError(
            f"{fonte} retornou {len(locais)} localizações; "
            f"eram esperadas {quantidade_esperada}."
        )

    if not all(isinstance(local, dict) for local in locais):
        raise RuntimeError(
            f"{fonte} retornou uma estrutura de localização inválida."
        )

    return locais


def _coletar_dados_gfs(
    timeout: int = 45,
    coordenadas: dict[str, tuple[float, float]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Obtém radiação instantânea, nebulosidade e ponto de orvalho do GFS."""
    ids = list(HELPER_STATIONS)
    coordenadas = coordenadas or {
        sid: (HELPER_STATIONS[sid][1], HELPER_STATIONS[sid][2])
        for sid in ids
    }

    latitudes = [coordenadas[sid][0] for sid in ids]
    longitudes = [coordenadas[sid][1] for sid in ids]

    params = {
        "latitude": ",".join(f"{v:.5f}" for v in latitudes),
        "longitude": ",".join(f"{v:.5f}" for v in longitudes),
        # No GFS, GHI e DHI são campos nativos. A radiação direta
        # horizontal e a DNI são derivadas abaixo por balanço radiativo
        # e geometria solar, evitando depender de campos derivados extras.
        "hourly": ",".join((
            "shortwave_radiation_instant",
            "diffuse_radiation_instant",
            "cloud_cover",
            "dew_point_2m",
        )),
        "timezone": "UTC",
        "past_hours": GFS_PAST_HOURS,
        "forecast_hours": GFS_FORECAST_HOURS,
        "timeformat": "iso8601",
    }

    resposta = requests.get(
        URL_OPEN_METEO_GFS,
        params=params,
        headers={"Accept": "application/json"},
        timeout=timeout,
    )
    resposta.raise_for_status()

    payload_gfs = resposta.json()
    locais = _normalizar_respostas(
        payload_gfs,
        len(ids),
        "NOAA GFS/Open-Meteo",
    )
    # Falha cedo e com mensagem explícita se a API retornar estrutura sem
    # a série horária necessária. Evita esconder o erro em todas as estações.
    for indice, local in enumerate(locais):
        hourly = local.get("hourly") or {}
        tempos = hourly.get("time") or []
        if not tempos:
            raise RuntimeError(
                f"Resposta GFS da localização {indice + 1} sem hourly.time. "
                f"Chaves recebidas: {sorted(hourly.keys())}"
            )
        faltantes = [
            nome for nome in (
                "shortwave_radiation_instant",
                "diffuse_radiation_instant",
                "cloud_cover",
            ) if nome not in hourly
        ]
        if faltantes:
            raise RuntimeError(
                f"Variáveis obrigatórias ausentes na localização {indice + 1}: "
                f"{faltantes}. Chaves recebidas: {sorted(hourly.keys())}"
            )
    return dict(zip(ids, locais))


def _interpolar_variavel_gfs(
    resposta: dict[str, Any],
    variavel: str,
    instante_alvo: datetime | pd.Timestamp,
) -> dict[str, Any]:
    """Interpola uma variável instantânea GFS para o instante Helper.

    Só interpola entre dois horários que contenham o instante solicitado.
    Não extrapola antes do primeiro nem depois do último ponto da API.
    """
    hourly = resposta.get("hourly") or {}
    tempos_raw = hourly.get("time") or []
    valores_raw = hourly.get(variavel)

    if not isinstance(tempos_raw, list) or not tempos_raw:
        raise ValueError("GFS não retornou a série horária de tempo.")
    if not isinstance(valores_raw, list) or len(valores_raw) != len(tempos_raw):
        raise ValueError(f"Variável GFS ausente ou incompleta: {variavel}.")

    tempos = pd.DatetimeIndex([_parse_tempo_utc(t) for t in tempos_raw])
    segundos = np.asarray([t.timestamp() for t in tempos], dtype=float)
    alvo = _as_utc_timestamp(instante_alvo).timestamp()

    if np.any(np.diff(segundos) <= 0):
        raise ValueError("Os horários retornados pelo GFS não estão ordenados.")

    pos = int(np.searchsorted(segundos, alvo, side="left"))
    tolerancia_seg = 1.0

    # Caso o timestamp Helper coincida com um horário GFS.
    if pos < len(segundos) and abs(segundos[pos] - alvo) <= tolerancia_seg:
        valor = _num(valores_raw[pos])
        if valor is None:
            raise ValueError(f"Valor GFS nulo em {variavel} no horário exato.")
        t = tempos[pos]
        return {
            "value": float(valor),
            "time_start": t,
            "time_end": t,
            "fraction": 0.0,
        }

    if pos == 0 or pos >= len(segundos):
        raise ValueError(
            f"O horário Helper {_as_utc_timestamp(instante_alvo).isoformat()} "
            f"não está enquadrado pela série GFS ({variavel})."
        )

    i0, i1 = pos - 1, pos
    intervalo_min = (segundos[i1] - segundos[i0]) / 60.0
    if intervalo_min > GFS_INTERVALO_MAXIMO_INTERPOLACAO_MIN:
        raise ValueError(
            f"Intervalo GFS de {intervalo_min:.0f} min em {variavel}; "
            "não será feita interpolação através de lacuna temporal."
        )

    v0 = _num(valores_raw[i0])
    v1 = _num(valores_raw[i1])
    if v0 is None or v1 is None:
        raise ValueError(
            f"Valores GFS ausentes nos extremos da interpolação: {variavel}."
        )

    fracao = (alvo - segundos[i0]) / (segundos[i1] - segundos[i0])
    valor = float(v0 + fracao * (v1 - v0))

    return {
        "value": valor,
        "time_start": tempos[i0],
        "time_end": tempos[i1],
        "fraction": float(fracao),
    }


def _selecionar_radiacao_gfs(
    resposta: dict[str, Any],
    instante_obs: datetime,
) -> dict[str, Any]:
    """Interpola GHI, DHI, nebulosidade e ponto de orvalho no horário Helper.

    GFS fornece GHI e DHI. A direta horizontal é GHI - DHI e a DNI é
    calculada depois, com o ângulo zenital do mesmo instante. Assim, não
    dependemos dos campos derivados direct_radiation_instant e
    direct_normal_irradiance_instant da API.
    """
    interp_ghi = _interpolar_variavel_gfs(
        resposta, "shortwave_radiation_instant", instante_obs
    )
    interp_dhi = _interpolar_variavel_gfs(
        resposta, "diffuse_radiation_instant", instante_obs
    )
    interp_cloud = _interpolar_variavel_gfs(
        resposta, "cloud_cover", instante_obs
    )

    # Ponto de orvalho só é indispensável quando falta umidade na Helper.
    try:
        dew_point = _interpolar_variavel_gfs(
            resposta, "dew_point_2m", instante_obs
        )
    except ValueError:
        dew_point = None

    ghi = float(interp_ghi["value"])
    dhi_bruto = float(interp_dhi["value"])
    cloud_cover = float(interp_cloud["value"])

    if not math.isfinite(ghi) or not 0.0 <= ghi <= 1600.0:
        raise ValueError(f"GHI GFS fora da faixa física: {ghi!r} W/m².")
    if not math.isfinite(dhi_bruto) or dhi_bruto < 0.0 or dhi_bruto > 1600.0:
        raise ValueError(f"DHI GFS fora da faixa física: {dhi_bruto!r} W/m².")
    if not 0.0 <= cloud_cover <= 100.0:
        raise ValueError("cloud_cover GFS fora da faixa física de 0 a 100%.")

    # Limita pequenas inconsistências numéricas: DHI nunca pode exceder GHI.
    ghi = max(0.0, ghi)
    dhi = min(max(0.0, dhi_bruto), ghi)
    dir_h = max(0.0, ghi - dhi)

    if ghi <= 1.0:
        ghi = 0.0
        dhi = 0.0
        dir_h = 0.0

    # Registra a janela temporal usada por cada variável efetivamente
    # necessária. O timestamp final é o instante real da observação Helper.
    itens = [interp_ghi, interp_dhi, interp_cloud]
    if dew_point is not None:
        itens.append(dew_point)
    tempos_ref = [item["time_start"] for item in itens]
    tempos_ref += [item["time_end"] for item in itens]

    obs = _as_utc_timestamp(instante_obs)
    return {
        "valid_time": obs,
        "time_start": min(tempos_ref),
        "time_end": max(tempos_ref),
        "interpolation_fraction": float(interp_ghi["fraction"]),
        "age_minutes": 0.0,
        "ghi_wm2": ghi,
        "direta_h_wm2": dir_h,
        "dhi_wm2": dhi,
        # DNI é calculada após conhecer o zênite solar do timestamp Helper.
        "dni_wm2": None,
        "cloud_cover_pct": cloud_cover,
        "dew_point_c": (
            float(dew_point["value"]) if dew_point is not None else None
        ),
        "temporal_resolution_minutes": RESOLUCAO_RADIACAO_MIN,
    }


def _leitura(est: dict[str, Any], tipo: str) -> dict[str, Any] | None:
    """Leitura bruta (sensor_id, valor, unidade e horário) da Helper."""
    for leitura in (
        est.get("readings")
        or est.get("sensor_readings")
        or est.get("sensors")
        or []
    ):
        if isinstance(leitura, dict) and leitura.get("sensor_type") == tipo:
            return leitura
    return None


def _radiacao_derivada_do_uv(
    radiacao: float | None,
    uv: float | None,
) -> bool | None:
    """True se solar_radiation/uv_index reproduz aproximadamente 24,2."""
    if radiacao is None or uv is None or uv < UV_MINIMO_TESTE_DERIVADA:
        return None
    return (
        abs(radiacao / uv - FATOR_RADIACAO_DERIVADA_UV)
        <= TOLERANCIA_FATOR_UV
    )


def _radiacao_derivada_do_uv_estacao(est: dict[str, Any]) -> bool | None:
    """Audita a leitura Helper usando sensor_id ou razão solar_radiation/UV."""
    leitura_rad = _leitura(est, "solar_radiation")
    leitura_uv = _leitura(est, "uv_index")
    if not leitura_rad or not leitura_uv:
        return None

    id_rad = leitura_rad.get("sensor_id")
    id_uv = leitura_uv.get("sensor_id")
    if id_rad and id_uv and str(id_rad) == str(id_uv):
        return True

    return _radiacao_derivada_do_uv(
        _num(leitura_rad.get("value")),
        _num(leitura_uv.get("value")),
    )


# Função de compatibilidade/auditoria. Não decide a fonte radiativa usada:
# a Tmrt desta versão utiliza sempre GFS, independentemente do campo Helper.
def _radiacao_helper_e_medida(estacoes: list[dict[str, Any]]) -> bool:
    testes = [_radiacao_derivada_do_uv_estacao(est) for est in estacoes]
    testes_validos = [teste for teste in testes if teste is not None]
    return bool(testes_validos) and not any(teste is True for teste in testes_validos)


def _separar_radiacao_razo_muller_witwer(
    ghi: float,
    zenite: float,
) -> tuple[float, float, float]:
    """Compatibilidade com análises antigas; não é usado na rotina GFS.

    Retorna (DHI, direta horizontal, DNI) a partir de GHI e zênite.
    """
    ghi = max(0.0, float(ghi))
    cos_zen = math.cos(math.radians(float(zenite)))
    if ghi <= 1.0 or cos_zen <= (5.0 / 1367.7):
        return ghi, 0.0, 0.0
    # A decomposição empírica antiga é mantida somente para testes/histórico.
    # O pipeline atual usa o DHI diretamente fornecido pelo GFS.
    constante_solar = 1367.7
    exrad = max(cos_zen * constante_solar, 1.0)
    kt = ghi / exrad
    aoi = math.acos(max(-1.0, min(1.0, cos_zen)))
    kd = (
        1.58 * kt + 0.991 * aoi - 5.084 * kt ** 2 - 2.11 * kt * aoi
        - 1.16 * aoi ** 2 + 2.918 * kt ** 3 + 1.307 * kt ** 2 * aoi
        + 0.762 * kt * aoi ** 2 + 0.432 * aoi ** 3 + 0.718
    )
    dhi = min(max(kd * ghi, 0.0), ghi)
    dir_h = ghi - dhi
    dni = dir_h / max(cos_zen, math.cos(math.radians(87.0)))
    return dhi, dir_h, dni


def _preparar_vento_utci(v_10: float) -> tuple[float, bool]:
    """Limita o vento ao domínio operacional do polinômio UTCI [0,5; 17] m/s."""
    v_lim = float(np.clip(v_10, UTCI_V_MIN_MS, UTCI_V_MAX_MS))
    foi_limitado = not math.isclose(v_lim, v_10, rel_tol=0.0, abs_tol=1e-9)
    return v_lim, foi_limitado


# ============================================================
# COLETA PRINCIPAL DAS ESTAÇÕES HELPER
# ============================================================

def coletar_estacoes_helper(timeout: int = 45) -> dict[str, Any]:
    """Coleta Helper e calcula Tmrt/UTCI com radiação GFS sincronizada no tempo."""
    agora_utc = datetime.now(timezone.utc)

    # --------------------------------------------------------
    # 1. CONSULTA À API HELPER
    # --------------------------------------------------------
    resposta = requests.get(
        URL_API_HELPER,
        params=PARAMS_API_HELPER,
        headers=CABECALHOS_API_HELPER,
        timeout=timeout,
    )
    resposta.raise_for_status()
    payload_helper = resposta.json()

    if isinstance(payload_helper, dict):
        status_api = payload_helper.get("statusCode")
        if status_api not in (None, 200):
            raise RuntimeError(f"API Helper informou statusCode={status_api}.")
        body = payload_helper.get("body")
        if body is None:
            body = payload_helper.get("data")
    elif isinstance(payload_helper, list):
        body = payload_helper
    else:
        body = None

    if not isinstance(body, list):
        raise RuntimeError(
            "A API Helper não retornou uma lista de estações em body ou data."
        )

    # --------------------------------------------------------
    # 2. FILTRO DO CONTRATO DE PORTO ALEGRE
    # --------------------------------------------------------
    por_id: dict[str, dict[str, Any]] = {}
    for est in body:
        if not isinstance(est, dict):
            continue
        contrato = str(est.get("contract_id", "")).strip()
        if contrato and contrato != CONTRACT_ID_POA:
            continue
        sid = est.get("station_id") or est.get("id")
        if sid in HELPER_STATIONS:
            por_id[sid] = est

    if not por_id:
        contratos = sorted({
            str(est.get("contract_id"))
            for est in body
            if isinstance(est, dict) and est.get("contract_id")
        })
        raise RuntimeError(
            "A API Helper respondeu, mas nenhuma das estações cadastradas em "
            f"HELPER_STATIONS veio na resposta ({len(body)} itens). "
            f"Contratos presentes na resposta: {contratos[:10]}"
        )

    print(
        f"[HELPER] {len(por_id)} das {len(HELPER_STATIONS)} estações "
        "cadastradas foram encontradas no contrato de Porto Alegre."
    )

    # Coordenadas publicadas pela API têm preferência sobre as coordenadas reserva.
    coordenadas = {
        sid: _coordenadas_estacao(
            por_id.get(sid) or {},
            (lat_padrao, lon_padrao),
        )
        for sid, (_, lat_padrao, lon_padrao) in HELPER_STATIONS.items()
    }

    # --------------------------------------------------------
    # 3. UMA CONSULTA GFS PARA RADIAÇÃO, NUVENS E PONTO DE ORVALHO
    # --------------------------------------------------------
    try:
        gfs_por_id = _coletar_dados_gfs(
            timeout=timeout,
            coordenadas=coordenadas,
        )
        erro_gfs = None
        print("[GFS] Dados horários instantâneos recebidos para as estações.")
    except Exception as erro:
        gfs_por_id = {}
        erro_gfs = str(erro)
        print(f"[GFS] Falha na consulta: {erro}")

    # --------------------------------------------------------
    # 4. PROCESSAMENTO DE CADA ESTAÇÃO
    # --------------------------------------------------------
    features = []

    for sid, (nome_padrao, _, _) in HELPER_STATIONS.items():
        lat, lon = coordenadas[sid]
        est = por_id.get(sid) or {}
        nome = str(est.get("name") or nome_padrao)
        sens = _extrair_sensores(est)

        ta = _num(sens.get("temperature"))
        ur = _num(sens.get("humidity"))
        vento = _num(sens.get("wind_speed"))
        rajada = _num(sens.get("wind_burst"))
        if rajada is not None and not (0.0 <= rajada <= 100.0):
            rajada = None

        chuva = _num(sens.get("accumulated_rain"))
        dir_v = _num(sens.get("wind_direction"))
        uv = _num(sens.get("uv_index"))
        ghi_helper = _num(sens.get("solar_radiation"))
        ghi_helper_derivada = (
            _radiacao_derivada_do_uv_estacao(est) if est else None
        )

        # Timestamp de referência: leitura essencial mais antiga entre
        # temperatura, umidade e vento, para não associar radiação posterior
        # a nenhuma dessas observações.
        dt_obs = _parse_ts(est, agora_utc)

        rad = None
        erro_gfs_estacao = None
        if dt_obs is not None and sid in gfs_por_id:
            try:
                rad = _selecionar_radiacao_gfs(gfs_por_id[sid], dt_obs)
            except Exception as erro:
                erro_gfs_estacao = str(erro)

        fonte_ur = "Helper (sensor da estação)" if ur is not None else None
        td_gfs = rad.get("dew_point_c") if rad else None
        if ur is None and ta is not None and td_gfs is not None:
            ur = round(_ur_por_ponto_de_orvalho(ta, td_gfs), 1)
            fonte_ur = MODELO_UMIDADE

        v_10 = None
        v_10_utci_limitado = None
        ghi = None
        dni = None
        dhi = None
        dir_h = None
        nuvens = None
        zen = None
        tmrt_val = None
        utci_val = None

        status = "Sem leitura disponível"
        detalhe_erro = None
        fonte_radiacao = None
        fonte_nuvens = None

        # ----------------------------------------------------
        # 5. VALIDAÇÃO DOS DADOS METEOROLÓGICOS
        # ----------------------------------------------------
        if est and None not in (ta, ur, vento) and dt_obs is not None:
            if not (
                -50.0 <= ta <= 60.0
                and 0.0 <= ur <= 100.0
                and 0.0 <= vento <= 75.0
            ):
                status = "Leitura Helper fora da faixa física"
            elif rad is None:
                status = "Radiação/variáveis GFS indisponíveis para o horário Helper"
                detalhe_erro = (erro_gfs_estacao or erro_gfs or "Sem dados GFS")[:240]
            else:
                try:
                    # ----------------------------------------
                    # 6. RADIAÇÃO GFS NO INSTANTE DA LEITURA HELPER
                    # ----------------------------------------
                    ghi = rad["ghi_wm2"]
                    dir_h = rad["direta_h_wm2"]
                    dhi = rad["dhi_wm2"]
                    nuvens = rad["cloud_cover_pct"]
                    fonte_radiacao = MODELO_RADIACAO
                    fonte_nuvens = MODELO_COBERTURA_NUVENS

                    # ----------------------------------------
                    # 7. ÂNGULO ZENITAL NO MESMO INSTANTE
                    # ----------------------------------------
                    instante_solar = pd.DatetimeIndex([rad["valid_time"]])
                    zen = float(
                        np.asarray(
                            indices.zenite_solar(instante_solar, lat, lon)
                        ).reshape(-1)[0]
                    )

                    # DNI = direta horizontal / cos(zênite), com limite
                    # de 87° para evitar singularidade em sol muito rasante.
                    if ghi <= 1.0 or zen >= 90.0:
                        dni = 0.0
                    else:
                        cos_zen = math.cos(math.radians(zen))
                        dni = dir_h / max(cos_zen, math.cos(math.radians(87.0)))
                    if not math.isfinite(dni) or dni < 0.0 or dni > 1800.0:
                        raise ValueError(f"DNI derivada do GFS fora da faixa física: {dni!r} W/m².")

                    # ----------------------------------------
                    # 8. TEMPERATURA MÉDIA RADIANTE (TMRT)
                    # ----------------------------------------
                    tmrt_val = float(
                        np.asarray(
                            indices.tmrt_era5(
                                ta,
                                dni,
                                dhi,
                                dir_h,
                                zen,
                                ur=ur,
                                cobertura_nuvens=nuvens,
                            )
                        ).reshape(-1)[0]
                    )

                    # ----------------------------------------
                    # 9. VELOCIDADE DO VENTO A 10 m E DOMÍNIO UTCI
                    # ----------------------------------------
                    v_10 = float(vento)
                    if ALTURA_ANEMOMETRO_M != ALTURA_REFERENCIA_UTCI_M:
                        if ALTURA_ANEMOMETRO_M <= RUGOSIDADE_Z0_M:
                            raise ValueError(
                                "Altura do anemômetro incompatível com z0."
                            )
                        v_10 *= (
                            math.log(ALTURA_REFERENCIA_UTCI_M / RUGOSIDADE_Z0_M)
                            / math.log(ALTURA_ANEMOMETRO_M / RUGOSIDADE_Z0_M)
                        )

                    v_10_utci, v_10_utci_limitado = _preparar_vento_utci(v_10)

                    # ----------------------------------------
                    # 10. CÁLCULO DA UTCI
                    # ----------------------------------------
                    if not (UTCI_TA_MIN_C <= ta <= UTCI_TA_MAX_C):
                        raise ValueError(
                            f"Temperatura {ta:.1f} °C fora do domínio "
                            f"operacional da UTCI [{UTCI_TA_MIN_C}, {UTCI_TA_MAX_C}]."
                        )

                    utci_val = float(
                        np.asarray(
                            indices.utci(ta, tmrt_val, v_10_utci, ur)
                        ).reshape(-1)[0]
                    )

                    status = (
                        "Calculado (Helper + NOAA GFS interpolado no horário "
                        "da observação + Tmrt ERA5-HEAT + UTCI"
                        + (
                            "; umidade estimada pelo NOAA GFS)"
                            if fonte_ur == MODELO_UMIDADE else ")"
                        )
                    )

                except Exception as erro:
                    status = "Falha no cálculo da Tmrt/UTCI com GFS"
                    detalhe_erro = str(erro)[:240]

        elif est:
            status = "Leitura incompleta de sensores Helper"

        cor, fg, faixa = _classificar(utci_val)

        props = {
            "station_id": sid,
            "estacao": nome,
            "ta_c": ta,
            "ur_pct": ur,
            "ur_fonte": fonte_ur,
            "ponto_orvalho_gfs_c": (
                round(td_gfs, 2) if td_gfs is not None else None
            ),
            "vento_ms": vento,
            "vento_10m_ms": round(v_10, 3) if v_10 is not None else None,
            "vento_10m_utci_limitado": v_10_utci_limitado,
            "altura_anemometro_m": ALTURA_ANEMOMETRO_M,
            "altura_referencia_utci_m": ALTURA_REFERENCIA_UTCI_M,
            "rugosidade_z0_m": RUGOSIDADE_Z0_M,
            "vento_rajada_ms": rajada,
            "dir_vento": dir_v,
            "uv_helper_diagnostico": uv,
            # O campo Helper fica disponível para auditoria, não para Tmrt.
            "ghi_helper_wm2": ghi_helper,
            "radiacao_helper_derivada_uv": ghi_helper_derivada,
            "fonte_radiacao": fonte_radiacao,
            "ghi_wm2": round(ghi, 1) if ghi is not None else None,
            "rad_direta_horizontal_wm2": (
                round(dir_h, 1) if dir_h is not None else None
            ),
            "dhi_wm2": round(dhi, 1) if dhi is not None else None,
            "dni_wm2": round(dni, 1) if dni is not None else None,
            "cloud_cover_pct": (
                round(nuvens, 1) if nuvens is not None else None
            ),
            "fonte_cobertura_nuvens": fonte_nuvens,
            "zenite_graus": round(zen, 2) if zen is not None else None,
            "modelo_radiacao": MODELO_RADIACAO,
            "modelo_cobertura_nuvens": MODELO_COBERTURA_NUVENS,
            # O GFS foi interpolado exatamente para observed_at_utc.
            "rad_timestamp_utc": (
                rad["valid_time"].isoformat() if rad else None
            ),
            "rad_age_minutes": rad["age_minutes"] if rad else None,
            "rad_temporal_resolution_minutes": RESOLUCAO_RADIACAO_MIN,
            "rad_interpolado_no_horario_observacao": bool(rad),
            "rad_hora_fonte_inicio_utc": (
                rad["time_start"].isoformat() if rad else None
            ),
            "rad_hora_fonte_fim_utc": (
                rad["time_end"].isoformat() if rad else None
            ),
            "rad_fracao_interpolacao": (
                round(rad["interpolation_fraction"], 4) if rad else None
            ),
            "rad_metodo_temporal": (
                "Interpolação linear das variáveis instantâneas horárias GFS "
                "para o timestamp real da observação Helper"
            ),
            "chuva_mm": chuva,
            "tmrt_c": round(tmrt_val, 1) if tmrt_val is not None else None,
            "utci_c": round(utci_val, 1) if utci_val is not None else None,
            "escala_faixas_utci": ESCALA_FAIXAS_UTCI,
            "faixa": faixa,
            "cor": cor,
            "fg": fg,
            "observed_at_utc": dt_obs.isoformat() if dt_obs else None,
            "observed_at_local": (
                dt_obs.astimezone(FUSO_POA).strftime("%d/%m/%Y %H:%M")
                if dt_obs else None
            ),
            "status": status,
            "detalhe_erro": detalhe_erro,
        }

        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props,
        })

        print(
            f"[HELPER] {nome}: "
            f"temperatura={ta}; umidade={ur}; vento={vento} m/s; "
            f"rajada={rajada} m/s; rad_fonte={fonte_radiacao}; "
            f"GHI={ghi}; horário Helper={props['observed_at_local']}; "
            f"horário GFS interpolado={props['rad_timestamp_utc']}; "
            f"UTCI={utci_val}; status={status}; "
            f"detalhe_erro={detalhe_erro or erro_gfs_estacao or erro_gfs}"
        )

    return {"type": "FeatureCollection", "features": features}


# ============================================================
# ATRIBUIÇÃO DA UTCI ÀS SUBPREFEITURAS
# ============================================================

def atribuir_territorios(
    caminho_shp: Path,
    estacoes_fc: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Dissolve o rop.shp em 17 subprefeituras e atribui UTCI
    pela estação interna ou pela estação mais próxima.
    """
    if not caminho_shp.exists():
        return None

    import geopandas as gpd
    import pyogrio
    from shapely.geometry import Point, mapping

    pyogrio.set_gdal_config_options({"SHAPE_RESTORE_SHX": "YES"})

    gdf = gpd.read_file(caminho_shp, engine="pyogrio")
    if gdf.empty or gdf.crs is None:
        return None

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    if not gdf.geometry.is_valid.all():
        gdf["geometry"] = gdf.geometry.buffer(0)

    gdf_m = gdf.to_crs("EPSG:31982")
    cols_dissolve = (
        [c for c in ("NUM", "NOME") if c in gdf_m.columns] or ["NOME"]
    )
    gdf_m = gdf_m.dissolve(
        by=cols_dissolve,
        as_index=False,
        aggfunc="first",
    )
    gdf_m["geometry"] = gdf_m.geometry.simplify(
        tolerance=3.0,
        preserve_topology=True,
    )
    gdf_m = gdf_m.reset_index(drop=True)
    gdf_ll = gdf_m.to_crs("EPSG:4326").reset_index(drop=True)

    pts = []
    for f in estacoes_fc.get("features", []):
        p = f["properties"]
        if p.get("utci_c") is not None:
            lon, lat = f["geometry"]["coordinates"]
            pts.append({
                "estacao": p["estacao"],
                "utci_c": float(p["utci_c"]),
                "geometry": Point(lon, lat),
            })

    if pts:
        pts_m = gpd.GeoDataFrame(
            pts,
            geometry="geometry",
            crs="EPSG:4326",
        ).to_crs("EPSG:31982")
        geoms_pts = list(pts_m.geometry)
    else:
        pts_m = None
        geoms_pts = []

    features = []
    for idx, area in gdf_m.iterrows():
        pol = area.geometry
        dentro = [j for j, pt in enumerate(geoms_pts) if pol.covers(pt)]
        dist_km: float | None = 0.0

        if dentro and pts_m is not None:
            utci_area = float(np.mean([pts_m.iloc[j]["utci_c"] for j in dentro]))
            refs = [pts_m.iloc[j]["estacao"] for j in dentro]
            crit = (
                "Média das estações na subprefeitura"
                if len(dentro) > 1
                else "Estação na subprefeitura"
            )
        elif geoms_pts and pts_m is not None:
            c_area = pol.representative_point()
            dists = [c_area.distance(pt) for pt in geoms_pts]
            j = int(np.argmin(dists))
            utci_area = float(pts_m.iloc[j]["utci_c"])
            refs = [pts_m.iloc[j]["estacao"]]
            dist_km = round(float(dists[j] / 1000.0), 2)
            crit = "Estação mais próxima"
        else:
            utci_area = None
            refs = []
            crit = "Sem estação válida"
            dist_km = None

        cor, fg, faixa = _classificar(utci_area)
        features.append({
            "type": "Feature",
            "geometry": mapping(gdf_ll.geometry.iloc[idx]),
            "properties": {
                "NUM": (
                    int(area.get("NUM"))
                    if pd.notna(area.get("NUM"))
                    else None
                ),
                "NOME": str(area.get("NOME") or "Subprefeitura"),
                "utci_c": (
                    round(utci_area, 1) if utci_area is not None else None
                ),
                "utci_cor": cor,
                "utci_fg": fg,
                "faixa_utci": faixa,
                "estacao_referencia": ", ".join(refs) if refs else "—",
                "metodo_atribuicao": crit,
                "distancia_estacao_km": dist_km,
            },
        })

    minx, miny, maxx, maxy = map(float, gdf_ll.total_bounds)
    return {
        "type": "FeatureCollection",
        "features": features,
        "bbox": [minx, miny, maxx, maxy],
    }
