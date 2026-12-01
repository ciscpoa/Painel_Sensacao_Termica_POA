"""Coleta das 10 estações Helper de Porto Alegre e cálculo de Tmrt/UTCI.

A radiação de onda curta usada nas estações vem do satélite NOAA GOES-19,
por meio da Satellite Radiation API do Open-Meteo, em resolução nativa de
10 minutos. A seleção ``satellite_radiation_seamless`` escolhe GOES-19 para
Porto Alegre (longitude próxima de -51°).

A API fornece GHI observado pelo satélite. Para GOES-19, as componentes
DNI, DHI e radiação direta horizontal são estimadas pelo Open-Meteo a partir
da GHI usando o método de partição de Razo, Müller e Witwer. Elas não são
três medições independentes do satélite.

A correção de onda longa da Tmrt continua usando a cobertura de nuvens do
ECMWF IFS HRES, interpolada para o horário do pixel/scan GOES selecionado.
A função física ``indices.tmrt_era5`` e o cálculo da UTCI permanecem iguais
aos utilizados no restante do projeto. O módulo de previsão não é alterado.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from . import indices

FUSO_POA = ZoneInfo("America/Sao_Paulo")
CONTRACT_ID_POA = "61898029-2a65-4789-93b3-d58be1898d93"
URL_API_HELPER = (
    "https://api.helpertecnologia.com.br/dashboard/weathermonitor/public/sensors/"
    f"{CONTRACT_ID_POA}"
)
URL_OPEN_METEO_SATELLITE = "https://satellite-api.open-meteo.com/v1/archive"
URL_OPEN_METEO_IFS = "https://api.open-meteo.com/v1/ecmwf"
ALTURA_ANEMOMETRO_M = 10.0
RUGOSIDADE_Z0_M = 0.01

MODELO_RADIACAO = "NOAA GOES-19 via Open-Meteo Satellite Radiation API"
MODELO_COBERTURA_NUVENS = "ECMWF IFS HRES 9 km via Open-Meteo (correção de onda longa)"
RESOLUCAO_RADIACAO_MIN = 10
# GOES-19 tem atraso operacional de cerca de 20 min. 45 min tolera uma
# atualização atrasada, mas impede usar uma imagem excessivamente antiga.
IDADE_MAXIMA_GOES_MIN = 45.0

# Estimativas cartográficas a partir dos marcadores do mapa PoaClima.
# Substituir por coordenadas GPS quando estiverem disponíveis.
HELPER_STATIONS: dict[str, tuple[str, float, float]] = {
    "b8aa5051-0375-48fb-8f77-0e7ee1a46b38": ("GUARUJÁ", -30.15648, -51.22308),
    "e79f7137-c615-451c-9313-9d8ae29a3eba": ("ILHA DA PINTADA", -30.02788, -51.26012),
    "2436681d-826e-4d58-9733-164451c0edae": ("LAMI", -30.22000, -51.10000),
    "1451fe90-a912-43b7-916d-fd0aeb7191ba": ("LOMBA DO SABÃO", -30.07747, -51.10469),
    "d822b307-00e9-46d2-b70b-3985bfd5795d": ("PASSO DAS PEDRAS", -30.01774, -51.12512),
    "55318570-510f-4b0d-84ba-14c5ee8443ce": ("RUA DA REPRESA", -30.06907, -51.18307),
    "5a7d5ec1-3222-44db-88b2-11fedc953050": ("SARANDÍ | ASSIS BRASIL", -29.97400, -51.13200),
    "b14fb6bb-7179-4d6b-8b91-0f971c9c87d3": ("SARANDÍ | NOVA BRASÍLIA", -29.98900, -51.12100),
    "8ea207c9-248d-43ca-b200-d330b43c3c48": ("VILA FARRAPOS", -29.98387, -51.19555),
    "592de9d3-b1e7-4cf3-9aed-39bb94068cc9": ("ILHA DOS MARINHEIROS", -29.96240, -51.23315),
}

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
    if v is None or isinstance(v, bool):
        return None
    try:
        n = float(str(v).strip().replace(",", "."))
        return n if math.isfinite(n) and n not in (9999.0, -9999.0, 999.0, -999.0) else None
    except (TypeError, ValueError):
        return None


def _classificar(valor: float | None) -> tuple[str, str, str]:
    if valor is None or not math.isfinite(valor):
        return "#94a3b8", "#111111", "Sem UTCI calculado"
    for de, ate, cor, fg, nome in FAIXAS_UTCI:
        if de <= valor < ate:
            return cor, fg, nome
    return "#74c476", "#111111", "Sem estresse térmico"


def _parse_ts(est: dict[str, Any], agora_utc: datetime) -> datetime | None:
    for k in ("updated_at", "last_update", "timestamp", "datetime", "reading_time", "created_at"):
        raw = est.get(k)
        if raw:
            try:
                dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
                return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
            except ValueError:
                continue
    # Não inventa horário quando o registro existe sem timestamp: usa o horário
    # da coleta apenas como aproximação operacional e isso continua rastreável.
    return agora_utc if est else None


def _extrair_sensores(est: dict[str, Any]) -> dict[str, Any]:
    """Normaliza os sensores retornados pela API Helper.

    A rota vinculada ao hash do contrato pode apresentar os registros em
    readings ou sensors. Em ambos os casos, o resultado é um mapa
    sensor_type -> value, por exemplo wind_burst -> 5.4 (m/s).
    """
    leituras = est.get("readings")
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


def _parse_tempo_utc(valor: Any) -> pd.Timestamp:
    t = pd.Timestamp(valor)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _normalizar_respostas(payload: Any, quantidade_esperada: int, fonte: str) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(payload.get("reason", f"Erro retornado por {fonte}"))
    locais = payload if isinstance(payload, list) else [payload]
    if len(locais) != quantidade_esperada:
        raise RuntimeError(
            f"{fonte} retornou {len(locais)} localizações; eram esperadas {quantidade_esperada}."
        )
    if not all(isinstance(local, dict) for local in locais):
        raise RuntimeError(f"{fonte} retornou uma estrutura de localização inválida.")
    return locais


def _coletar_radiacao_goes19(timeout: int = 45) -> dict[str, dict[str, Any]]:
    """Obtém em lote radiação GOES-19 instantânea nas dez coordenadas Helper.

    ``satellite_radiation_seamless`` usa a seleção geográfica do Open-Meteo.
    Para as longitudes de Porto Alegre (~ -51°), o backend seleciona NOAA GOES-19.
    ``temporal_resolution=native`` solicita os registros nativos de 10 minutos.
    """
    ids = list(HELPER_STATIONS)
    latitudes = [HELPER_STATIONS[sid][1] for sid in ids]
    longitudes = [HELPER_STATIONS[sid][2] for sid in ids]
    params = {
        "latitude": ",".join(f"{v:.5f}" for v in latitudes),
        "longitude": ",".join(f"{v:.5f}" for v in longitudes),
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
    resposta = requests.get(URL_OPEN_METEO_SATELLITE, params=params, timeout=timeout)
    resposta.raise_for_status()
    locais = _normalizar_respostas(resposta.json(), len(ids), "GOES-19/Satellite Radiation API")
    return dict(zip(ids, locais))


def _coletar_cobertura_nuvens_ifs(timeout: int = 45) -> dict[str, dict[str, Any]]:
    """Obtém somente cloud_cover do IFS para a correção de onda longa da Tmrt.

    A radiação de onda curta usada nas estações não vem mais do IFS. A cobertura
    de nuvens do IFS é mantida apenas porque a função Tmrt atual utiliza esse
    campo para estimar a emissividade atmosférica de onda longa.
    """
    ids = list(HELPER_STATIONS)
    latitudes = [HELPER_STATIONS[sid][1] for sid in ids]
    longitudes = [HELPER_STATIONS[sid][2] for sid in ids]
    params = {
        "latitude": ",".join(f"{v:.5f}" for v in latitudes),
        "longitude": ",".join(f"{v:.5f}" for v in longitudes),
        "hourly": "cloud_cover",
        "timezone": "UTC",
        "past_days": 1,
        "forecast_days": 1,
        "timeformat": "iso8601",
    }
    resposta = requests.get(URL_OPEN_METEO_IFS, params=params, timeout=timeout)
    resposta.raise_for_status()
    locais = _normalizar_respostas(resposta.json(), len(ids), "ECMWF IFS (cloud_cover)")
    return dict(zip(ids, locais))


def _selecionar_radiacao_goes19(
    resposta: dict[str, Any], instante_obs: datetime
) -> dict[str, Any]:
    """Seleciona o GOES válido mais recente até a observação da estação.

    São usados os campos instantâneos nativos de 10 minutos, em W/m². A API
    corrige a diferença de horário entre partes do scan do satélite. Para
    GOES-19, o atraso normal publicado é de cerca de 20 minutos; rejeitamos
    registros com mais de 45 minutos para não alimentar a UTCI com radiação
    demasiadamente defasada.
    """
    hourly = resposta.get("hourly") or {}
    tempos_raw = hourly.get("time") or []
    if not tempos_raw:
        raise ValueError("GOES-19 não retornou horários de radiação.")

    tempos = pd.DatetimeIndex([_parse_tempo_utc(t) for t in tempos_raw])
    obs = pd.Timestamp(instante_obs)
    obs = obs.tz_localize("UTC") if obs.tzinfo is None else obs.tz_convert("UTC")
    candidatos = np.flatnonzero(tempos <= obs)
    if len(candidatos) == 0:
        raise ValueError("Não há registro GOES-19 anterior à observação Helper.")

    nomes = {
        "ghi": "shortwave_radiation_instant",
        "direta_h": "direct_radiation_instant",
        "dhi": "diffuse_radiation_instant",
        "dni": "direct_normal_irradiance_instant",
    }
    series = {chave: hourly.get(nome) for chave, nome in nomes.items()}
    for chave, serie in series.items():
        if not isinstance(serie, list) or len(serie) != len(tempos):
            raise ValueError(f"Variável GOES-19 ausente ou incompleta: {nomes[chave]}.")

    # Se o registro mais recente estiver incompleto, tenta o anterior, mas não
    # ultrapassa a idade máxima permitida.
    ultimo_erro = None
    for idx in candidatos[::-1]:
        instante = tempos[int(idx)]
        idade_min = (obs - instante).total_seconds() / 60.0
        if idade_min > IDADE_MAXIMA_GOES_MIN:
            break

        valores = {chave: _num(serie[int(idx)]) for chave, serie in series.items()}
        ghi = valores["ghi"]
        if ghi is None:
            ultimo_erro = f"GHI GOES-19 ausente em {instante.isoformat()}"
            continue

        # À noite, alguns produtos retornam null nas componentes particionadas.
        # GHI <= 1 W/m² permite assumir componentes de onda curta iguais a zero.
        if ghi <= 1.0:
            direta_h = dhi = dni = 0.0
        else:
            direta_h, dhi, dni = valores["direta_h"], valores["dhi"], valores["dni"]
            if None in (direta_h, dhi, dni):
                ultimo_erro = f"Partição DNI/DHI incompleta em {instante.isoformat()}"
                continue

        if any(v < 0 for v in (ghi, direta_h, dhi, dni)):
            ultimo_erro = f"Radiação GOES-19 negativa em {instante.isoformat()}"
            continue
        if ghi > 1600 or direta_h > 1600 or dhi > 1600 or dni > 1800:
            ultimo_erro = f"Radiação GOES-19 fora da faixa física em {instante.isoformat()}"
            continue

        return {
            "ghi_wm2": float(ghi),
            "direta_h_wm2": float(direta_h),
            "dhi_wm2": float(dhi),
            "dni_wm2": float(dni),
            "valid_time": instante,
            "age_minutes": round(float(idade_min), 1),
            "temporal_resolution_minutes": RESOLUCAO_RADIACAO_MIN,
        }

    if ultimo_erro:
        raise ValueError(ultimo_erro)
    idade = (obs - tempos[int(candidatos[-1])]).total_seconds() / 60.0
    raise ValueError(
        f"Último registro GOES-19 está defasado em {idade:.0f} min; "
        f"limite operacional: {IDADE_MAXIMA_GOES_MIN:.0f} min."
    )


def _interpolar_cobertura_ifs(
    resposta: dict[str, Any], instante: pd.Timestamp
) -> float | None:
    hourly = resposta.get("hourly") or {}
    tempos_raw = hourly.get("time") or []
    valores = hourly.get("cloud_cover") or []
    if not tempos_raw or not valores or len(tempos_raw) != len(valores):
        return None
    tempos = pd.DatetimeIndex([_parse_tempo_utc(t) for t in tempos_raw])
    nums = np.asarray([_num(v) if _num(v) is not None else np.nan for v in valores], dtype=float)
    validos = np.isfinite(nums)
    if not validos.any():
        return None
    x = tempos.asi8[validos].astype(np.float64) / 1e9
    y = nums[validos]
    valor = float(np.interp(instante.value / 1e9, x, y))
    return float(np.clip(valor, 0.0, 100.0))


def coletar_estacoes_helper(timeout: int = 45) -> dict[str, Any]:
    """Retorna estações Helper com Tmrt/UTCI usando radiação observada GOES-19."""
    agora_utc = datetime.now(timezone.utc)
    r = requests.get(URL_API_HELPER, timeout=timeout)
    r.raise_for_status()
    payload_helper = r.json()
    if isinstance(payload_helper, list):
        body = payload_helper
    elif isinstance(payload_helper, dict):
        body = payload_helper.get("body")
        if body is None:
            body = payload_helper.get("data")
    else:
        body = None

    if not isinstance(body, list):
        raise RuntimeError(
            "A nova rota da API Helper não retornou uma lista de estações "
            "em 'body', 'data' ou diretamente na resposta."
        )

    por_id: dict[str, dict[str, Any]] = {}
    for est in body:
        if not isinstance(est, dict):
            continue
        # A nova rota já seleciona as estações pelo hash do contrato.
        # Assim, não dependemos mais do campo contract_id no corpo da resposta.
        if est.get("station_id") in HELPER_STATIONS:
            por_id[est["station_id"]] = est

    # As duas fontes são consultadas uma única vez em lote para as dez estações.
    try:
        radiacao_por_id = _coletar_radiacao_goes19(timeout=timeout)
        erro_radiacao = None
    except Exception as erro:
        radiacao_por_id = {}
        erro_radiacao = str(erro)
        print(f"[GOES-19] Falha na consulta de radiação: {erro}")

    try:
        nuvens_por_id = _coletar_cobertura_nuvens_ifs(timeout=timeout)
        erro_nuvens = None
    except Exception as erro:
        nuvens_por_id = {}
        erro_nuvens = str(erro)
        print(f"[IFS cloud_cover] Falha na consulta de nuvens: {erro}")

    features = []
    for sid, (nome_padrao, lat, lon) in HELPER_STATIONS.items():
        est = por_id.get(sid) or {}
        nome = str(est.get("name") or nome_padrao)
        sens = _extrair_sensores(est)
        ta = _num(sens.get("temperature"))
        ur = _num(sens.get("humidity"))
        vento = _num(sens.get("wind_speed"))
        rajada = _num(sens.get("wind_burst"))
        # wind_burst é fornecido em m/s. A rajada é opcional para a UTCI:
        # se o sensor não retornar valor, as demais variáveis seguem normalmente.
        if rajada is not None and not (0.0 <= rajada <= 100.0):
            rajada = None
        chuva = _num(sens.get("accumulated_rain"))
        dir_v = _num(sens.get("wind_direction"))
        uv = _num(sens.get("solar_radiation"))  # Diagnóstico; não é convertido em GHI.
        dt_obs = _parse_ts(est, agora_utc)

        rad = None
        ghi = dni = dhi = dir_h = nuvens = zen = tmrt_val = utci_val = None
        status = "Sem leitura disponível"
        detalhe_erro = None
        fonte_nuvens = None

        if est and None not in (ta, ur, vento) and dt_obs is not None:
            if not (-50.0 <= ta <= 60.0 and 0.0 <= ur <= 100.0 and 0.0 <= vento <= 75.0):
                status = "Leitura Helper fora da faixa física"
            elif erro_radiacao:
                status = "Radiação GOES-19 indisponível"
                detalhe_erro = erro_radiacao[:240]
            else:
                try:
                    rad = _selecionar_radiacao_goes19(radiacao_por_id[sid], dt_obs)
                    ghi = rad["ghi_wm2"]
                    dir_h = rad["direta_h_wm2"]
                    dhi = rad["dhi_wm2"]
                    dni = rad["dni_wm2"]

                    # A API de satélite não fornece cloud_cover. Esse campo continua
                    # vindo do IFS, exclusivamente para a emissividade de onda longa.
                    if erro_nuvens:
                        raise RuntimeError(
                            "Cobertura de nuvens IFS indisponível para a correção de onda longa: "
                            + erro_nuvens[:180]
                        )
                    nuvens = _interpolar_cobertura_ifs(nuvens_por_id[sid], rad["valid_time"])
                    if nuvens is None:
                        raise ValueError("cloud_cover IFS ausente no horário do registro GOES-19.")
                    fonte_nuvens = MODELO_COBERTURA_NUVENS

                    # A Tmrt permanece no mesmo esquema físico usado pelo modelo.
                    # Apenas as componentes de onda curta agora são observadas/derivadas
                    # a partir do GOES-19 e estão alinhadas ao timestamp do satélite.
                    instante_solar = pd.DatetimeIndex([rad["valid_time"]])
                    zen = float(np.asarray(
                        indices.zenite_solar(instante_solar, lat, lon)
                    ).reshape(-1)[0])
                    tmrt_val = float(np.asarray(indices.tmrt_era5(
                        ta,
                        dni,
                        dhi,
                        dir_h,
                        zen,
                        ur=ur,
                        cobertura_nuvens=nuvens,
                    )).reshape(-1)[0])

                    # A velocidade do vento permanece exatamente como no código
                    # anterior; não alteramos a hipótese de altura do anemômetro.
                    v_10 = vento
                    if ALTURA_ANEMOMETRO_M != 10.0 and ALTURA_ANEMOMETRO_M > RUGOSIDADE_Z0_M:
                        v_10 *= (
                            math.log(10.0 / RUGOSIDADE_Z0_M)
                            / math.log(ALTURA_ANEMOMETRO_M / RUGOSIDADE_Z0_M)
                        )
                    utci_val = float(np.asarray(
                        indices.utci(ta, tmrt_val, v_10, ur)
                    ).reshape(-1)[0])
                    status = "Calculado (Helper + GOES-19 + Tmrt ERA5-HEAT + UTCI)"
                except Exception as erro:
                    status = "Falha no cálculo com radiação GOES-19"
                    detalhe_erro = str(erro)[:240]
        elif est:
            status = "Leitura incompleta de sensores Helper"

        cor, fg, faixa = _classificar(utci_val)
        props = {
            "station_id": sid,
            "estacao": nome,
            "ta_c": ta,
            "ur_pct": ur,
            "vento_ms": vento,
            "vento_rajada_ms": rajada,
            "dir_vento": dir_v,
            "uv_helper_diagnostico": uv,
            "ghi_wm2": round(ghi, 1) if ghi is not None else None,
            "rad_direta_horizontal_wm2": round(dir_h, 1) if dir_h is not None else None,
            "dhi_wm2": round(dhi, 1) if dhi is not None else None,
            "dni_wm2": round(dni, 1) if dni is not None else None,
            "cloud_cover_pct": round(nuvens, 1) if nuvens is not None else None,
            "fonte_cobertura_nuvens": fonte_nuvens,
            "zenite_graus": round(zen, 2) if zen is not None else None,
            "modelo_radiacao": MODELO_RADIACAO,
            "modelo_cobertura_nuvens": MODELO_COBERTURA_NUVENS,
            "rad_timestamp_utc": rad["valid_time"].isoformat() if rad else None,
            "rad_age_minutes": rad["age_minutes"] if rad else None,
            "rad_temporal_resolution_minutes": RESOLUCAO_RADIACAO_MIN,
            "chuva_mm": chuva,
            "tmrt_c": round(tmrt_val, 1) if tmrt_val is not None else None,
            "utci_c": round(utci_val, 1) if utci_val is not None else None,
            "faixa": faixa,
            "cor": cor,
            "fg": fg,
            "observed_at_utc": dt_obs.isoformat() if dt_obs else None,
            "observed_at_local": dt_obs.astimezone(FUSO_POA).strftime("%d/%m/%Y %H:%M") if dt_obs else None,
            "status": status,
            "detalhe_erro": detalhe_erro,
        }
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props,
        })

    return {"type": "FeatureCollection", "features": features}


def atribuir_territorios(caminho_shp: Path, estacoes_fc: dict[str, Any]) -> dict[str, Any] | None:
    """Dissolve rop.shp em 17 subprefeituras e atribui UTCI pela estação interna ou mais próxima."""
    if not caminho_shp.exists():
        return None
    import geopandas as gpd
    import pyogrio
    from shapely.geometry import Point, mapping

    # Reconstrói o índice .shx se o repositório ou o pacote não o contiver.
    pyogrio.set_gdal_config_options({"SHAPE_RESTORE_SHX": "YES"})
    gdf = gpd.read_file(caminho_shp, engine="pyogrio")
    if gdf.empty or gdf.crs is None:
        return None
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    if not gdf.geometry.is_valid.all():
        gdf["geometry"] = gdf.geometry.buffer(0)

    gdf_m = gdf.to_crs("EPSG:31982")
    cols_dissolve = [c for c in ("NUM", "NOME") if c in gdf_m.columns] or ["NOME"]
    gdf_m = gdf_m.dissolve(by=cols_dissolve, as_index=False, aggfunc="first")
    gdf_m["geometry"] = gdf_m.geometry.simplify(tolerance=3.0, preserve_topology=True)
    gdf_m = gdf_m.reset_index(drop=True)
    gdf_ll = gdf_m.to_crs("EPSG:4326").reset_index(drop=True)

    pts = []
    for f in estacoes_fc.get("features", []):
        p = f["properties"]
        if p.get("utci_c") is not None:
            lon, lat = f["geometry"]["coordinates"]
            pts.append({"estacao": p["estacao"], "utci_c": float(p["utci_c"]), "geometry": Point(lon, lat)})

    pts_m = gpd.GeoDataFrame(pts, geometry="geometry", crs="EPSG:4326").to_crs("EPSG:31982") if pts else None
    geoms_pts = list(pts_m.geometry) if pts_m is not None else []

    features = []
    for idx, area in gdf_m.iterrows():
        pol = area.geometry
        dentro = [j for j, pt in enumerate(geoms_pts) if pol.covers(pt)]
        dist_km = 0.0
        if dentro:
            utci_area = float(np.mean([pts_m.iloc[j]["utci_c"] for j in dentro]))
            refs = [pts_m.iloc[j]["estacao"] for j in dentro]
            crit = "Média das estações na subprefeitura" if len(dentro) > 1 else "Estação na subprefeitura"
        elif geoms_pts:
            c_area = pol.representative_point()
            dists = [c_area.distance(pt) for pt in geoms_pts]
            j = int(np.argmin(dists))
            utci_area = float(pts_m.iloc[j]["utci_c"])
            refs = [pts_m.iloc[j]["estacao"]]
            dist_km = round(float(dists[j] / 1000.0), 2)
            crit = "Estação mais próxima"
        else:
            utci_area, refs, crit, dist_km = None, [], "Sem estação válida", None

        cor, fg, faixa = _classificar(utci_area)
        features.append({
            "type": "Feature",
            "geometry": mapping(gdf_ll.geometry.iloc[idx]),
            "properties": {
                "NUM": int(area.get("NUM")) if pd.notna(area.get("NUM")) else None,
                "NOME": str(area.get("NOME") or "Subprefeitura"),
                "utci_c": round(utci_area, 1) if utci_area is not None else None,
                "utci_cor": cor,
                "utci_fg": fg,
                "faixa_utci": faixa,
                "estacao_referencia": ", ".join(refs) if refs else "—",
                "metodo_atribuicao": crit,
                "distancia_estacao_km": dist_km,
            },
        })

    minx, miny, maxx, maxy = map(float, gdf_ll.total_bounds)
    return {"type": "FeatureCollection", "features": features, "bbox": [minx, miny, maxx, maxy]}
