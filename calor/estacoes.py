
"""Coleta das 10 estações Helper de Porto Alegre e cálculo de Tmrt/UTCI.

A coleta usa a rota documentada pela Helper em 03/12/2026 (API de Leitura de
Estações Meteorológicas e Fluviométricas, revisão 1.5.0):
GET /dashboard/weather-monitor/public/sensors/{hash}, em que o hash identifica o
contrato de Porto Alegre. A resposta traz, por estação, latitude e longitude e
as leituras de temperature, humidity, atm_pressure, solar_radiation, uv_index,
wind_direction, accumulated_rain, wind_speed e wind_burst (vento em m/s). A
Helper atualiza a resposta a cada 10 minutos.

Radiação de onda curta. A Tmrt usa a mesma metodologia da previsão (Open-Meteo):
radiação global horizontal (GHI) separada em difusa e direta pelo modelo de
Razo, Müller e Witwer, como o Open-Meteo faz para os modelos que só fornecem
GHI (Zensun.calculateDiffuseRadiationBackwards), DNI = direta horizontal /
cos(zênite) com o zênite limitado a 87°, e indices.tmrt_era5 com a cobertura de
nuvens do ECMWF IFS na onda longa.

A GHI vem da própria estação (solar_radiation) quando ela é medida. Em
03/12/2026 o campo solar_radiation da Helper era o índice UV multiplicado por
24,2 em todas as estações (e não radiação no espectro completo): ao meio-dia
de céu limpo ele marcava 19 a 225 W/m², contra 780 a 1036 W/m² do GOES-19.
Enquanto o campo for derivado do UV (razão 24,2), o código o recusa e usa a
GHI do satélite NOAA GOES-19 (Satellite Radiation API do Open-Meteo, 10 min),
cujas componentes o Open-Meteo separa pelo mesmo modelo de Razo, Müller e
Witwer. A fonte usada em cada estação fica em "fonte_radiacao".

A umidade relativa vem do sensor da estação; se faltar, é estimada pelo ponto
de orvalho do ECMWF IFS com a temperatura medida (_ur_por_ponto_de_orvalho).

A função física indices.tmrt_era5 e o cálculo da UTCI permanecem iguais
aos utilizados no restante do projeto. O módulo de previsão não é alterado.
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

# Identificador do contrato de Porto Alegre.
CONTRACT_ID_POA = "61898029-2a65-4789-93b3-d58be1898d93"

# Rota documentada pela Helper em 03/12/2026 (revisão 1.5.0 da API). O hash
# identifica o contrato de Porto Alegre; pode ser trocado pela variável de
# ambiente HELPER_HASH (por exemplo, um secret do GitHub Actions).
HASH_CONTRATO_POA = os.environ.get(
    "HELPER_HASH",
    "c3f68d707fe4be61a660dda49bcd3c9f4c1b09b7a7445ab1bee289f5a5bbbabd",
)

URL_API_HELPER = (
    "https://api.helpertecnologia.com.br/"
    "dashboard/weather-monitor/public/sensors/" + HASH_CONTRATO_POA
)

# Endereço publicado nos metadados, sem o hash do contrato.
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

# Radiação da estação: só é usada quando é medida. Em 03/12/2026 o campo
# solar_radiation era uv_index × 24,2 em todas as estações.
FONTE_RADIACAO = "estacao"   # "estacao" (com recusa automática) ou "satelite"
FATOR_RADIACAO_DERIVADA_UV = 24.2
TOLERANCIA_FATOR_UV = 0.15
UV_MINIMO_TESTE_DERIVADA = 0.5
IDADE_MAXIMA_RADIACAO_ESTACAO_MIN = 30.0
CONSTANTE_SOLAR_WM2 = 1367.7   # Zensun.solarConstant do Open-Meteo
MODELO_RADIACAO_ESTACAO = (
    "GHI medida na estação Helper; difusa e direta pelo modelo de "
    "Razo, Müller e Witwer (mesma separação do Open-Meteo)"
)

# Umidade relativa estimada quando a estação não publica o sensor humidity.
MODELO_UMIDADE = (
    "Estimada: ponto de orvalho ECMWF IFS + temperatura da estação"
)

# Caixa de Porto Alegre para aceitar as coordenadas publicadas pela API.
LIMITES_POA = (-30.30, -29.90, -51.35, -51.00)

URL_OPEN_METEO_SATELLITE = (
    "https://satellite-api.open-meteo.com/v1/archive"
)

URL_OPEN_METEO_IFS = (
    "https://api.open-meteo.com/v1/ecmwf"
)

ALTURA_REFERENCIA_UTCI_M = 10.0
ALTURA_ANEMOMETRO_M = 6.0
RUGOSIDADE_Z0_M = 0.01

MODELO_RADIACAO = (
    "NOAA GOES-19 via Open-Meteo Satellite Radiation API"
)

MODELO_COBERTURA_NUVENS = (
    "ECMWF IFS HRES 9 km via Open-Meteo "
    "(correção de onda longa)"
)

RESOLUCAO_RADIACAO_MIN = 10

# Tolerância máxima para o atraso do produto GOES-19.
IDADE_MAXIMA_GOES_MIN = 45.0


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

FAIXAS_UTCI = [

    (-99, 0, "#0d80bf", "#ffffff", "Frio forte"),

    (0, 6, "#3182bd", "#ffffff", "Frio moderado"),

    (6, 11, "#6baed6", "#111111", "Frio leve"),

    (11, 28, "#74c476", "#111111", "Sem estresse térmico"),

    (28, 34, "#facc15", "#111111",
     "Estresse moderado por calor"),

    (34, 38, "#ea580c", "#ffffff",
     "Estresse forte por calor"),

    (38, 46, "#dc2626", "#ffffff",
     "Estresse muito forte por calor"),

    (46, 99, "#6b21a8", "#ffffff",
     "Estresse extremo por calor"),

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


def _classificar(
    valor: float | None
) -> tuple[str, str, str]:

    if valor is None or not math.isfinite(valor):

        return "#94a3b8", "#111111", "Sem UTCI calculado"

    for de, ate, cor, fg, nome in FAIXAS_UTCI:

        if de <= valor < ate:

            return cor, fg, nome

    return "#74c476", "#111111", "Sem estresse térmico"


# ============================================================
# LEITURA DOS HORÁRIOS DA API HELPER
# ============================================================

def _parse_ts(
    est: dict[str, Any],
    agora_utc: datetime
) -> datetime | None:

    """
    Obtém o horário real das observações meteorológicas.

    Na API Helper, created_at aparece dentro de cada elemento
    de readings, e não necessariamente no objeto principal
    da estação.

    Utiliza a leitura essencial mais antiga entre temperatura,
    umidade e velocidade do vento, para evitar associar uma
    radiação GOES posterior a observações anteriores.
    """

    # As leituras essenciais têm preferência; o horário do objeto principal
    # fica como reserva (logo abaixo).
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

    # Fallback somente quando a API não fornece horário.
    return agora_utc if est else None


def _ts_leituras_essenciais(
    est: dict[str, Any]
) -> datetime | None:

    """Horário mais antigo entre as leituras essenciais da estação."""

    leituras = (
        est.get("readings")
        or est.get("sensor_readings")
        or est.get("sensors")
        or []
    )

    timestamps = []

    essenciais = {
        "temperature",
        "humidity",
        "wind_speed",
    }

    if isinstance(leituras, list):

        for leitura in leituras:

            if not isinstance(leitura, dict):
                continue

            if leitura.get("sensor_type") not in essenciais:
                continue

            raw = (
                leitura.get("created_at")
                or leitura.get("timestamp")
            )

            if not raw:
                continue

            try:

                dt = datetime.fromisoformat(
                    str(raw).strip().replace("Z", "+00:00")
                )

                if dt.tzinfo is None:

                    dt = dt.replace(tzinfo=timezone.utc)

                timestamps.append(
                    dt.astimezone(timezone.utc)
                )

            except (TypeError, ValueError):

                continue

    if timestamps:

        return min(timestamps)

    return None


# ============================================================
# EXTRAÇÃO DOS SENSORES HELPER
# ============================================================

def _extrair_sensores(
    est: dict[str, Any]
) -> dict[str, Any]:

    """
    Extrai os sensores da resposta da Helper.

    A resposta observada utiliza:

        readings:
            sensor_type
            value
            unit
            created_at

    Também mantém compatibilidade com respostas no formato
    alternativo sensors.
    """

    leituras = est.get("readings")

    if leituras is None:

        # Rota nova (bff/public/dashboard/weather-monitor).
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

            valor = leitura.get(
                "value",
                leitura.get("valor")
            )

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

                valor = leitura.get(
                    "value",
                    leitura.get("valor")
                )

            else:

                valor = leitura

            sensores[str(tipo)] = valor

    return sensores


# ============================================================
# FUNÇÕES AUXILIARES DE RADIAÇÃO
# ============================================================

def _parse_tempo_utc(valor: Any) -> pd.Timestamp:

    t = pd.Timestamp(valor)

    if t.tzinfo is None:

        return t.tz_localize("UTC")

    return t.tz_convert("UTC")


def _normalizar_respostas(
    payload: Any,
    quantidade_esperada: int,
    fonte: str
) -> list[dict[str, Any]]:

    if isinstance(payload, dict) and payload.get("error"):

        raise RuntimeError(
            payload.get(
                "reason",
                f"Erro retornado por {fonte}"
            )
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


# ============================================================
# COLETA DE RADIAÇÃO GOES-19
# ============================================================

def _coletar_radiacao_goes19(
    timeout: int = 45,
    coordenadas: dict[str, tuple[float, float]] | None = None,
) -> dict[str, dict[str, Any]]:

    """
    Obtém radiação GOES-19 para as dez coordenadas das estações.

    A resolução solicitada é a resolução nativa de 10 minutos.
    """

    ids = list(HELPER_STATIONS)

    coordenadas = coordenadas or {
        sid: (HELPER_STATIONS[sid][1], HELPER_STATIONS[sid][2])
        for sid in ids
    }

    latitudes = [
        coordenadas[sid][0]
        for sid in ids
    ]

    longitudes = [
        coordenadas[sid][1]
        for sid in ids
    ]

    params = {

        "latitude": ",".join(
            f"{v:.5f}" for v in latitudes
        ),

        "longitude": ",".join(
            f"{v:.5f}" for v in longitudes
        ),

        "hourly": ",".join((

            "shortwave_radiation_instant",

            "direct_radiation_instant",

            "diffuse_radiation_instant",

            "direct_normal_irradiance_instant",

        )),

        "models": "satellite_radiation_seamless",

        "temporal_resolution": "native",

        "timezone": "UTC",

        "past_days": 1,

        "forecast_days": 1,

        "timeformat": "iso8601",

    }

    resposta = requests.get(
        URL_OPEN_METEO_SATELLITE,
        params=params,
        timeout=timeout,
    )

    resposta.raise_for_status()

    locais = _normalizar_respostas(
        resposta.json(),
        len(ids),
        "GOES-19/Satellite Radiation API",
    )

    return dict(zip(ids, locais))


# ============================================================
# COLETA DE COBERTURA DE NUVENS IFS
# ============================================================

def _coletar_cobertura_nuvens_ifs(
    timeout: int = 45,
    coordenadas: dict[str, tuple[float, float]] | None = None,
) -> dict[str, dict[str, Any]]:

    """
    Obtém cloud_cover do ECMWF IFS.

    Essa variável é utilizada exclusivamente na correção
    de onda longa da temperatura média radiante.
    """

    ids = list(HELPER_STATIONS)

    coordenadas = coordenadas or {
        sid: (HELPER_STATIONS[sid][1], HELPER_STATIONS[sid][2])
        for sid in ids
    }

    latitudes = [
        coordenadas[sid][0]
        for sid in ids
    ]

    longitudes = [
        coordenadas[sid][1]
        for sid in ids
    ]

    params = {

        "latitude": ",".join(
            f"{v:.5f}" for v in latitudes
        ),

        "longitude": ",".join(
            f"{v:.5f}" for v in longitudes
        ),

        # dew_point_2m estima a umidade quando a estação não a publica.
        "hourly": "cloud_cover,dew_point_2m",

        "timezone": "UTC",

        "past_days": 1,

        "forecast_days": 1,

        "timeformat": "iso8601",

    }

    resposta = requests.get(
        URL_OPEN_METEO_IFS,
        params=params,
        timeout=timeout,
    )

    resposta.raise_for_status()

    locais = _normalizar_respostas(
        resposta.json(),
        len(ids),
        "ECMWF IFS (cloud_cover)",
    )

    return dict(zip(ids, locais))


# ============================================================
# SELEÇÃO DO REGISTRO GOES
# ============================================================

def _selecionar_radiacao_goes19(
    resposta: dict[str, Any],
    instante_obs: datetime
) -> dict[str, Any]:

    """
    Seleciona o registro GOES mais recente anterior
    ou igual ao horário da observação Helper.

    Rejeita radiação com defasagem superior a 45 minutos.
    """

    hourly = resposta.get("hourly") or {}

    tempos_raw = hourly.get("time") or []

    if not tempos_raw:

        raise ValueError(
            "GOES-19 não retornou horários de radiação."
        )

    tempos = pd.DatetimeIndex([
        _parse_tempo_utc(t)
        for t in tempos_raw
    ])

    obs = pd.Timestamp(instante_obs)

    if obs.tzinfo is None:

        obs = obs.tz_localize("UTC")

    else:

        obs = obs.tz_convert("UTC")

    candidatos = np.flatnonzero(tempos <= obs)

    if len(candidatos) == 0:

        raise ValueError(
            "Não há registro GOES-19 anterior à observação Helper."
        )

    nomes = {

        "ghi": "shortwave_radiation_instant",

        "direta_h": "direct_radiation_instant",

        "dhi": "diffuse_radiation_instant",

        "dni": "direct_normal_irradiance_instant",

    }

    series = {
        chave: hourly.get(nome)
        for chave, nome in nomes.items()
    }

    for chave, serie in series.items():

        if (
            not isinstance(serie, list)
            or len(serie) != len(tempos)
        ):

            raise ValueError(
                f"Variável GOES-19 ausente ou incompleta: "
                f"{nomes[chave]}."
            )

    ultimo_erro = None

    for idx in candidatos[::-1]:

        instante = tempos[int(idx)]

        idade_min = (
            obs - instante
        ).total_seconds() / 60.0

        if idade_min > IDADE_MAXIMA_GOES_MIN:

            break

        valores = {

            chave: _num(serie[int(idx)])

            for chave, serie in series.items()

        }

        ghi = valores["ghi"]

        if ghi is None:

            ultimo_erro = (
                f"GHI GOES-19 ausente em {instante.isoformat()}"
            )

            continue

        # Durante a noite, as componentes podem ser retornadas como null.
        if ghi <= 1.0:

            direta_h = 0.0
            dhi = 0.0
            dni = 0.0

        else:

            direta_h = valores["direta_h"]

            dhi = valores["dhi"]

            dni = valores["dni"]

            if None in (direta_h, dhi, dni):

                ultimo_erro = (
                    "Partição DNI/DHI incompleta em "
                    f"{instante.isoformat()}"
                )

                continue

        if any(
            v < 0
            for v in (ghi, direta_h, dhi, dni)
        ):

            ultimo_erro = (
                f"Radiação GOES-19 negativa em {instante.isoformat()}"
            )

            continue

        if (
            ghi > 1600
            or direta_h > 1600
            or dhi > 1600
            or dni > 1800
        ):

            ultimo_erro = (
                f"Radiação GOES-19 fora da faixa física "
                f"em {instante.isoformat()}"
            )

            continue

        return {

            "ghi_wm2": float(ghi),

            "direta_h_wm2": float(direta_h),

            "dhi_wm2": float(dhi),

            "dni_wm2": float(dni),

            "valid_time": instante,

            "age_minutes": round(
                float(idade_min), 1
            ),

            "temporal_resolution_minutes":
                RESOLUCAO_RADIACAO_MIN,

        }

    if ultimo_erro:

        raise ValueError(ultimo_erro)

    idade = (
        obs - tempos[int(candidatos[-1])]
    ).total_seconds() / 60.0

    raise ValueError(
        f"Último registro GOES-19 está defasado em "
        f"{idade:.0f} min; limite operacional: "
        f"{IDADE_MAXIMA_GOES_MIN:.0f} min."
    )


# ============================================================
# INTERPOLAÇÃO DA COBERTURA DE NUVENS
# ============================================================

def _interpolar_cobertura_ifs(
    resposta: dict[str, Any],
    instante: pd.Timestamp
) -> float | None:

    valor = _interpolar_ifs(resposta, instante, "cloud_cover")

    return None if valor is None else float(np.clip(valor, 0.0, 100.0))


def _ur_por_ponto_de_orvalho(
    ta: float,
    td: float
) -> float:

    """Umidade relativa (%) pela fórmula de Magnus (Alduchov e Eskridge, 1996)."""

    def es(t: float) -> float:
        return 6.1094 * math.exp(17.625 * t / (t + 243.04))

    return float(np.clip(100.0 * es(td) / es(ta), 1.0, 100.0))


def _coordenadas_estacao(
    est: dict[str, Any],
    padrao: tuple[float, float]
) -> tuple[float, float]:

    """Latitude e longitude publicadas pela API, se estiverem em Porto Alegre."""

    lat = _num(est.get("latitude")) if est else None
    lon = _num(est.get("longitude")) if est else None

    lat_min, lat_max, lon_min, lon_max = LIMITES_POA

    if (
        lat is not None and lon is not None
        and lat_min <= lat <= lat_max
        and lon_min <= lon <= lon_max
    ):
        return lat, lon

    return padrao


def _separar_radiacao_razo_muller_witwer(
    ghi: float,
    zenite: float
) -> tuple[float, float, float]:

    """GHI -> (difusa, direta horizontal, DNI), como o Open-Meteo.

    Mesmo cálculo de Zensun.calculateDiffuseRadiationBackwards (Razo, Müller e
    Witwer) e de Zensun.calculateInstantDNI no código do Open-Meteo: abaixo de
    5 W/m² de radiação extraterrestre toda a GHI é difusa; kt = GHI / (sen α ·
    1367,7), limitado a 0,95 da constante solar; kd é o polinômio de terceiro
    grau em kt e no ângulo zenital (rad); DNI = direta / max(cos z, cos 87°).
    """

    ghi = max(0.0, float(ghi))
    sen_alfa = math.cos(math.radians(float(zenite)))

    if sen_alfa <= 5.0 / CONSTANTE_SOLAR_WM2:
        return ghi, 0.0, 0.0

    exrad = min(sen_alfa * CONSTANTE_SOLAR_WM2, 0.95 * CONSTANTE_SOLAR_WM2)
    kt = ghi / exrad
    aoi = math.acos(sen_alfa)

    kd = (
        1.58 * kt + 0.991 * aoi - 5.084 * kt ** 2 - 2.11 * kt * aoi
        - 1.16 * aoi ** 2 + 2.918 * kt ** 3 + 1.307 * kt ** 2 * aoi
        + 0.762 * kt * aoi ** 2 + 0.432 * aoi ** 3 + 0.718
    )

    difusa = min(max(kd * ghi, 0.0), ghi)
    direta_h = ghi - difusa
    dni = direta_h / max(sen_alfa, math.cos(math.radians(87.0)))

    return difusa, direta_h, dni


def _leitura(
    est: dict[str, Any],
    tipo: str
) -> dict[str, Any] | None:

    """Leitura bruta (valor, unidade e horário) de um sensor da estação."""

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
    uv: float | None
) -> bool | None:

    """True se solar_radiation = uv_index × 24,2; None se não dá para saber."""

    if radiacao is None or uv is None or uv < UV_MINIMO_TESTE_DERIVADA:

        return None

    return abs(radiacao / uv - FATOR_RADIACAO_DERIVADA_UV) <= TOLERANCIA_FATOR_UV


def _radiacao_helper_e_medida(
    estacoes: list[dict[str, Any]]
) -> bool:

    """A GHI da Helper só é aceita se nenhuma estação mostrar a razão 24,2
    com o UV e pelo menos uma permitir o teste (UV de 0,5 ou mais)."""

    testes = [
        _radiacao_derivada_do_uv(
            _num((_leitura(est, "solar_radiation") or {}).get("value")),
            _num((_leitura(est, "uv_index") or {}).get("value")),
        )
        for est in estacoes
    ]

    testes = [t for t in testes if t is not None]

    return bool(testes) and not any(testes)


def _radiacao_da_estacao(
    est: dict[str, Any],
    lat: float,
    lon: float,
    instante_obs: datetime,
) -> dict[str, Any]:

    """GHI da estação separada em difusa, direta e DNI (Razo, Müller e Witwer)."""

    leitura = _leitura(est, "solar_radiation")
    ghi = _num((leitura or {}).get("value"))

    if ghi is None or not (0.0 <= ghi <= 1500.0):
        raise ValueError("solar_radiation ausente ou fora da faixa física.")

    instante = (
        _parse_tempo_utc(leitura["created_at"])
        if leitura.get("created_at") else pd.Timestamp(instante_obs)
    )

    idade = abs(
        (pd.Timestamp(instante_obs).tz_convert("UTC") - instante).total_seconds()
    ) / 60.0

    if idade > IDADE_MAXIMA_RADIACAO_ESTACAO_MIN:
        raise ValueError(
            f"solar_radiation com {idade:.0f} min de diferença da temperatura."
        )

    zen = float(np.asarray(indices.zenite_solar(
        pd.DatetimeIndex([instante]), lat, lon
    )).reshape(-1)[0])

    dhi, dir_h, dni = _separar_radiacao_razo_muller_witwer(ghi, zen)

    return {
        "valid_time": instante,
        "age_minutes": round(idade, 1),
        "ghi_wm2": ghi,
        "direta_h_wm2": dir_h,
        "dhi_wm2": dhi,
        "dni_wm2": dni,
    }


def _interpolar_ifs(
    resposta: dict[str, Any],
    instante: pd.Timestamp,
    variavel: str
) -> float | None:

    """Interpola linearmente no tempo uma variável horária do IFS."""

    hourly = resposta.get("hourly") or {}

    tempos_raw = hourly.get("time") or []

    valores = hourly.get(variavel) or []

    if (
        not tempos_raw
        or not valores
        or len(tempos_raw) != len(valores)
    ):

        return None

    tempos = pd.DatetimeIndex([
        _parse_tempo_utc(t)
        for t in tempos_raw
    ])

    nums = np.asarray([

        _num(v) if _num(v) is not None else np.nan

        for v in valores

    ], dtype=float)

    validos = np.isfinite(nums)

    if not validos.any():

        return None

    x = (
        tempos.asi8[validos].astype(np.float64) / 1e9
    )

    y = nums[validos]

    valor = float(
        np.interp(
            instante.value / 1e9,
            x,
            y,
        )
    )

    return valor


# ============================================================
# COLETA PRINCIPAL DAS ESTAÇÕES HELPER
# ============================================================

def coletar_estacoes_helper(
    timeout: int = 45
) -> dict[str, Any]:

    """
    Coleta as estações do contrato de Porto Alegre.

    API Helper:
        dashboard/weather-monitor/public/sensors/{hash}

    Filtro:
        contract_id == CONTRACT_ID_POA e estações de HELPER_STATIONS

    Sensores:
        temperature, humidity, wind_speed, wind_burst, wind_direction,
        accumulated_rain, solar_radiation, uv_index
    """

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

            raise RuntimeError(
                f"API Helper informou statusCode={status_api}."
            )

        body = payload_helper.get("body")

        if body is None:

            body = payload_helper.get("data")

    elif isinstance(payload_helper, list):

        body = payload_helper

    else:

        body = None

    if not isinstance(body, list):

        raise RuntimeError(
            "A API Helper não retornou uma lista de estações "
            "em body ou data."
        )

    # --------------------------------------------------------
    # 2. FILTRO DO CONTRATO DE PORTO ALEGRE
    # --------------------------------------------------------

    por_id: dict[str, dict[str, Any]] = {}

    for est in body:

        if not isinstance(est, dict):
            continue

        contrato = str(
            est.get("contract_id", "")
        ).strip()

        # A rota do hash já é do contrato de Porto Alegre; o filtro fica
        # como proteção caso a resposta traga outros contratos.
        if contrato and contrato != CONTRACT_ID_POA:
            continue

        sid = est.get("station_id") or est.get("id")

        if sid in HELPER_STATIONS:

            por_id[sid] = est

    if not por_id:

        contratos = sorted({

            str(est.get("contract_id"))

            for est in body

            if (
                isinstance(est, dict)
                and est.get("contract_id")
            )

        })

        raise RuntimeError(
            "A API Helper respondeu, mas nenhuma das estações "
            "cadastradas em HELPER_STATIONS veio na resposta "
            f"({len(body)} itens). "
            f"Contratos presentes na resposta: {contratos[:10]}"
        )

    print(
        f"[HELPER] {len(por_id)} das "
        f"{len(HELPER_STATIONS)} estações cadastradas "
        "foram encontradas no contrato de Porto Alegre."
    )

    # A GHI da Helper só é usada se for medida (ver _radiacao_helper_e_medida).
    usar_radiacao_estacao = (
        FONTE_RADIACAO == "estacao"
        and _radiacao_helper_e_medida(list(por_id.values()))
    )

    print(
        "[RADIAÇÃO] "
        + (
            "GHI medida nas estações Helper."
            if usar_radiacao_estacao else
            "GHI da Helper recusada (derivada do UV ou sem teste possível); "
            "usando GOES-19."
        )
    )

    # Coordenadas publicadas pela API (reserva: HELPER_STATIONS).
    coordenadas = {
        sid: _coordenadas_estacao(
            por_id.get(sid) or {},
            (lat_padrao, lon_padrao),
        )
        for sid, (_, lat_padrao, lon_padrao) in HELPER_STATIONS.items()
    }

    # --------------------------------------------------------
    # 3. CONSULTA À RADIAÇÃO GOES-19
    # --------------------------------------------------------

    try:

        radiacao_por_id = _coletar_radiacao_goes19(
            timeout=timeout,
            coordenadas=coordenadas,
        )

        erro_radiacao = None

    except Exception as erro:

        radiacao_por_id = {}

        erro_radiacao = str(erro)

        print(
            f"[GOES-19] Falha na consulta de radiação: {erro}"
        )

    # --------------------------------------------------------
    # 4. CONSULTA À COBERTURA DE NUVENS IFS
    # --------------------------------------------------------

    try:

        nuvens_por_id = _coletar_cobertura_nuvens_ifs(
            timeout=timeout,
            coordenadas=coordenadas,
        )

        erro_nuvens = None

    except Exception as erro:

        nuvens_por_id = {}

        erro_nuvens = str(erro)

        print(
            f"[IFS cloud_cover] Falha na consulta de nuvens: {erro}"
        )

    # --------------------------------------------------------
    # 5. PROCESSAMENTO DE CADA ESTAÇÃO
    # --------------------------------------------------------

    features = []

    for sid, (nome_padrao, _, _) in HELPER_STATIONS.items():

        lat, lon = coordenadas[sid]

        est = por_id.get(sid) or {}

        nome = str(
            est.get("name") or nome_padrao
        )

        sens = _extrair_sensores(est)

        # Variáveis meteorológicas.
        ta = _num(sens.get("temperature"))

        ur = _num(sens.get("humidity"))

        vento = _num(sens.get("wind_speed"))

        # Rajada de vento: sensor wind_burst, unidade m/s.
        rajada = _num(sens.get("wind_burst"))

        if rajada is not None and not (0.0 <= rajada <= 100.0):

            rajada = None

        chuva = _num(
            sens.get("accumulated_rain")
        )

        dir_v = _num(
            sens.get("wind_direction")
        )

        # Índice UV medido (sensor uv_index). Na rota antiga o UV vinha,
        # trocado, no campo solar_radiation.
        uv = _num(
            sens.get("uv_index")
        )

        ghi_helper = _num(
            sens.get("solar_radiation")
        )

        ghi_helper_derivada = _radiacao_derivada_do_uv(ghi_helper, uv)

        # Horário real das leituras Helper.
        dt_obs = _parse_ts(
            est,
            agora_utc
        )

        # Umidade: sensor da estação ou, na falta dele, ponto de orvalho
        # do ECMWF IFS no horário da leitura com a temperatura medida.
        fonte_ur = "Helper (sensor da estação)" if ur is not None else None
        td_ifs = None

        if (
            ur is None
            and ta is not None
            and dt_obs is not None
            and nuvens_por_id.get(sid)
        ):

            td_ifs = _interpolar_ifs(
                nuvens_por_id[sid],
                pd.Timestamp(dt_obs),
                "dew_point_2m",
            )

            if td_ifs is not None:

                ur = round(_ur_por_ponto_de_orvalho(ta, td_ifs), 1)

                fonte_ur = MODELO_UMIDADE

        v_10 = None
        rad = None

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
        # 6. VALIDAÇÃO DOS DADOS METEOROLÓGICOS
        # ----------------------------------------------------

        if (
            est
            and None not in (ta, ur, vento)
            and dt_obs is not None
        ):

            if not (
                -50.0 <= ta <= 60.0
                and 0.0 <= ur <= 100.0
                and 0.0 <= vento <= 75.0
            ):

                status = (
                    "Leitura Helper fora da faixa física"
                )

            elif erro_radiacao and not usar_radiacao_estacao:

                status = (
                    "Radiação GOES-19 indisponível"
                )

                detalhe_erro = erro_radiacao[:240]

            else:

                try:

                    # ----------------------------------------
                    # 7. RADIAÇÃO: ESTAÇÃO (SE MEDIDA) OU GOES-19
                    # ----------------------------------------

                    rad = None

                    if usar_radiacao_estacao:

                        try:

                            rad = _radiacao_da_estacao(est, lat, lon, dt_obs)

                            fonte_radiacao = MODELO_RADIACAO_ESTACAO

                        except ValueError as erro_estacao:

                            if erro_radiacao:
                                raise

                            detalhe_erro = str(erro_estacao)[:240]

                    if rad is None:

                        rad = _selecionar_radiacao_goes19(
                            radiacao_por_id[sid],
                            dt_obs,
                        )

                        fonte_radiacao = MODELO_RADIACAO

                    ghi = rad["ghi_wm2"]

                    dir_h = rad["direta_h_wm2"]

                    dhi = rad["dhi_wm2"]

                    dni = rad["dni_wm2"]

                    # ----------------------------------------
                    # 8. COBERTURA DE NUVENS IFS
                    # ----------------------------------------

                    if erro_nuvens:

                        raise RuntimeError(
                            "Cobertura de nuvens IFS indisponível "
                            "para a correção de onda longa: "
                            + erro_nuvens[:180]
                        )

                    nuvens = _interpolar_cobertura_ifs(
                        nuvens_por_id[sid],
                        rad["valid_time"],
                    )

                    if nuvens is None:

                        raise ValueError(
                            "cloud_cover IFS ausente no horário "
                            "do registro GOES-19."
                        )

                    fonte_nuvens = MODELO_COBERTURA_NUVENS

                    # ----------------------------------------
                    # 9. ÂNGULO ZENITAL SOLAR
                    # ----------------------------------------

                    instante_solar = pd.DatetimeIndex([
                        rad["valid_time"]
                    ])

                    zen = float(
                        np.asarray(
                            indices.zenite_solar(
                                instante_solar,
                                lat,
                                lon,
                            )
                        ).reshape(-1)[0]
                    )

                    # ----------------------------------------
                    # 10. TEMPERATURA MÉDIA RADIANTE (TMRT)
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
                    # 11. VELOCIDADE DO VENTO PARA UTCI
                    # ----------------------------------------

                    # Mantém a velocidade média do vento.
                    # A rajada é disponibilizada no painel,
                    # mas não substitui o vento médio na UTCI.

                    v_10 = float(vento)

                    if ALTURA_ANEMOMETRO_M != ALTURA_REFERENCIA_UTCI_M:

                        if ALTURA_ANEMOMETRO_M <= RUGOSIDADE_Z0_M:
                            raise ValueError(
                                "Altura do anemômetro incompatível com z0."
                            )

                        v_10 *= (
                            math.log(
                                ALTURA_REFERENCIA_UTCI_M / RUGOSIDADE_Z0_M
                            )
                            /
                            math.log(
                                ALTURA_ANEMOMETRO_M / RUGOSIDADE_Z0_M
                            )
                        )
                    # ----------------------------------------
                    # 12. CÁLCULO DA UTCI
                    # ----------------------------------------

                    utci_val = float(
                        np.asarray(
                            indices.utci(
                                ta,
                                tmrt_val,
                                v_10,
                                ur,
                            )
                        ).reshape(-1)[0]
                    )

                    status = (
                        "Calculado (Helper + "
                        + (
                            "radiação da estação"
                            if fonte_radiacao == MODELO_RADIACAO_ESTACAO
                            else "GOES-19"
                        )
                        + " + Tmrt ERA5-HEAT + UTCI"
                        + (
                            "; umidade estimada pelo ECMWF IFS)"
                            if fonte_ur == MODELO_UMIDADE else ")"
                        )
                    )

                except Exception as erro:

                    status = (
                        "Falha no cálculo da Tmrt/UTCI"
                    )

                    detalhe_erro = str(erro)[:240]

        elif est:

            status = (
                "Leitura incompleta de sensores Helper"
            )

        # ----------------------------------------------------
        # 13. CLASSIFICAÇÃO UTCI
        # ----------------------------------------------------

        cor, fg, faixa = _classificar(
            utci_val
        )

        # ----------------------------------------------------
        # 14. PROPRIEDADES DO GEOJSON
        # ----------------------------------------------------

        props = {

            "station_id": sid,

            "estacao": nome,

            "ta_c": ta,

            "ur_pct": ur,

            # Origem da umidade: sensor da estação ou estimativa IFS.
            "ur_fonte": fonte_ur,

            "ponto_orvalho_ifs_c": (
                round(td_ifs, 2) if td_ifs is not None else None
            ),

            # Vento médio em m/s.
            "vento_ms": vento,
            "vento_10m_ms": (
                round(v_10, 3) if v_10 is not None else None
            ),

            "altura_anemometro_m": ALTURA_ANEMOMETRO_M,
            "altura_referencia_utci_m": ALTURA_REFERENCIA_UTCI_M,
            "rugosidade_z0_m": RUGOSIDADE_Z0_M,

            # Rajada em m/s.
            # O frontend converte para km/h.
            "vento_rajada_ms": rajada,

            "dir_vento": dir_v,

            "uv_helper_diagnostico": uv,

            # solar_radiation como veio da Helper e se é derivada do UV.
            "ghi_helper_wm2": ghi_helper,

            "radiacao_helper_derivada_uv": ghi_helper_derivada,

            "fonte_radiacao": fonte_radiacao,

            "ghi_wm2": (
                round(ghi, 1)
                if ghi is not None else None
            ),

            "rad_direta_horizontal_wm2": (
                round(dir_h, 1)
                if dir_h is not None else None
            ),

            "dhi_wm2": (
                round(dhi, 1)
                if dhi is not None else None
            ),

            "dni_wm2": (
                round(dni, 1)
                if dni is not None else None
            ),

            "cloud_cover_pct": (
                round(nuvens, 1)
                if nuvens is not None else None
            ),

            "fonte_cobertura_nuvens": fonte_nuvens,

            "zenite_graus": (
                round(zen, 2)
                if zen is not None else None
            ),

            "modelo_radiacao": fonte_radiacao or MODELO_RADIACAO,

            "modelo_cobertura_nuvens": MODELO_COBERTURA_NUVENS,

            "rad_timestamp_utc": (
                rad["valid_time"].isoformat()
                if rad else None
            ),

            "rad_age_minutes": (
                rad["age_minutes"]
                if rad else None
            ),

            "rad_temporal_resolution_minutes":
                RESOLUCAO_RADIACAO_MIN,

            "chuva_mm": chuva,

            "tmrt_c": (
                round(tmrt_val, 1)
                if tmrt_val is not None else None
            ),

            "utci_c": (
                round(utci_val, 1)
                if utci_val is not None else None
            ),

            "faixa": faixa,

            "cor": cor,

            "fg": fg,

            "observed_at_utc": (
                dt_obs.isoformat()
                if dt_obs else None
            ),

            "observed_at_local": (
                dt_obs.astimezone(FUSO_POA).strftime(
                    "%d/%m/%Y %H:%M"
                )
                if dt_obs else None
            ),

            "status": status,

            "detalhe_erro": detalhe_erro,

        }

        features.append({

            "type": "Feature",

            "geometry": {

                "type": "Point",

                "coordinates": [lon, lat],

            },

            "properties": props,

        })

        print(

            f"[HELPER] {nome}: "

            f"temperatura={ta}; "

            f"umidade={ur}; "

            f"vento={vento} m/s; "

            f"rajada={rajada} m/s; "

            f"horário={props['observed_at_local']}; "

            f"UTCI={utci_val}; "

            f"status={status}"

        )

    return {

        "type": "FeatureCollection",

        "features": features,

    }


# ============================================================
# ATRIBUIÇÃO DA UTCI ÀS SUBPREFEITURAS
# ============================================================

def atribuir_territorios(
    caminho_shp: Path,
    estacoes_fc: dict[str, Any]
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

    # Reconstrói o índice .shx se necessário.
    pyogrio.set_gdal_config_options({

        "SHAPE_RESTORE_SHX": "YES"

    })

    gdf = gpd.read_file(
        caminho_shp,
        engine="pyogrio"
    )

    if gdf.empty or gdf.crs is None:

        return None

    gdf = gdf[
        gdf.geometry.notna()
        & ~gdf.geometry.is_empty
    ].copy()

    if not gdf.geometry.is_valid.all():

        gdf["geometry"] = gdf.geometry.buffer(0)

    gdf_m = gdf.to_crs("EPSG:31982")

    cols_dissolve = (
        [c for c in ("NUM", "NOME") if c in gdf_m.columns]
        or ["NOME"]
    )

    gdf_m = gdf_m.dissolve(
        by=cols_dissolve,
        as_index=False,
        aggfunc="first"
    )

    gdf_m["geometry"] = gdf_m.geometry.simplify(
        tolerance=3.0,
        preserve_topology=True
    )

    gdf_m = gdf_m.reset_index(drop=True)

    gdf_ll = gdf_m.to_crs(
        "EPSG:4326"
    ).reset_index(drop=True)

    # --------------------------------------------------------
    # ESTAÇÕES COM UTCI VÁLIDA
    # --------------------------------------------------------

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
            crs="EPSG:4326"
        ).to_crs("EPSG:31982")

        geoms_pts = list(
            pts_m.geometry
        )

    else:

        pts_m = None

        geoms_pts = []

    # --------------------------------------------------------
    # PROCESSAMENTO DAS SUBPREFEITURAS
    # --------------------------------------------------------

    features = []

    for idx, area in gdf_m.iterrows():

        pol = area.geometry

        dentro = [

            j

            for j, pt in enumerate(geoms_pts)

            if pol.covers(pt)

        ]

        dist_km = 0.0

        if dentro:

            utci_area = float(

                np.mean([

                    pts_m.iloc[j]["utci_c"]

                    for j in dentro

                ])

            )

            refs = [

                pts_m.iloc[j]["estacao"]

                for j in dentro

            ]

            crit = (

                "Média das estações na subprefeitura"

                if len(dentro) > 1

                else "Estação na subprefeitura"

            )

        elif geoms_pts:

            c_area = pol.representative_point()

            dists = [

                c_area.distance(pt)

                for pt in geoms_pts

            ]

            j = int(
                np.argmin(dists)
            )

            utci_area = float(
                pts_m.iloc[j]["utci_c"]
            )

            refs = [
                pts_m.iloc[j]["estacao"]
            ]

            dist_km = round(
                float(dists[j] / 1000.0),
                2
            )

            crit = "Estação mais próxima"

        else:

            utci_area = None

            refs = []

            crit = "Sem estação válida"

            dist_km = None

        cor, fg, faixa = _classificar(
            utci_area
        )

        features.append({

            "type": "Feature",

            "geometry": mapping(
                gdf_ll.geometry.iloc[idx]
            ),

            "properties": {

                "NUM": (
                    int(area.get("NUM"))
                    if pd.notna(area.get("NUM"))
                    else None
                ),

                "NOME": str(
                    area.get("NOME") or "Subprefeitura"
                ),

                "utci_c": (
                    round(utci_area, 1)
                    if utci_area is not None
                    else None
                ),

                "utci_cor": cor,

                "utci_fg": fg,

                "faixa_utci": faixa,

                "estacao_referencia": (
                    ", ".join(refs)
                    if refs else "—"
                ),

                "metodo_atribuicao": crit,

                "distancia_estacao_km": dist_km,

            },

        })

    minx, miny, maxx, maxy = map(
        float,
        gdf_ll.total_bounds
    )

    return {

        "type": "FeatureCollection",

        "features": features,

        "bbox": [
            minx,
            miny,
            maxx,
            maxy
        ],

    }
