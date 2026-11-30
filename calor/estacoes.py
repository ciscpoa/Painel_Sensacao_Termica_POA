"""Coleta das 10 estações Helper de Porto Alegre, cálculo de Tmrt/UTCI com
radiação horária do ECMWF IFS HRES via Open-Meteo e associação às 17 subprefeituras.

A radiação do Open-Meteo representa a média da hora precedente. Para manter a
consistência temporal, o ângulo zenital é calculado no ponto médio desse intervalo.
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
URL_API_HELPER = "https://api.helpertecnologia.com.br/dashboard/weather-monitor/public/sensors"
URL_OPEN_METEO_IFS = "https://api.open-meteo.com/v1/ecmwf"
CONTRACT_ID_POA = "61898029-2a65-4789-93b3-d58be1898d93"
ALTURA_ANEMOMETRO_M = 10.0
RUGOSIDADE_Z0_M = 0.01
MODELO_RADIACAO = "ECMWF IFS HRES 9 km via Open-Meteo"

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
    # Não inventa horário de observação se o registro da Helper não informa timestamp.
    return agora_utc if est else None


def _parse_tempo_utc(valor: Any) -> pd.Timestamp:
    t = pd.Timestamp(valor)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _interp_nuvens(tempos: pd.DatetimeIndex, valores: list[Any], instante: pd.Timestamp) -> float | None:
    """Interpola cloud_cover (instantâneo) para o ponto médio da hora de radiação."""
    if not valores:
        return None
    nums = np.asarray([_num(v) if _num(v) is not None else np.nan for v in valores], dtype=float)
    ok = np.isfinite(nums)
    if not ok.any():
        return None
    x = tempos.asi8[ok].astype(np.float64) / 1e9
    y = nums[ok]
    return float(np.clip(np.interp(instante.value / 1e9, x, y), 0.0, 100.0))


def _coletar_radiacao_ifs(timeout: int = 45) -> dict[str, dict[str, Any]]:
    """Consulta em lote a radiação IFS HRES nas coordenadas das dez estações."""
    ids = list(HELPER_STATIONS)
    latitudes = [HELPER_STATIONS[sid][1] for sid in ids]
    longitudes = [HELPER_STATIONS[sid][2] for sid in ids]
    params = {
        "latitude": ",".join(f"{v:.5f}" for v in latitudes),
        "longitude": ",".join(f"{v:.5f}" for v in longitudes),
        "hourly": ",".join((
            "shortwave_radiation",
            "direct_radiation",
            "diffuse_radiation",
            "direct_normal_irradiance",
            "cloud_cover",
        )),
        "timezone": "UTC",
        "past_days": 1,
        "forecast_days": 1,
        "timeformat": "iso8601",
    }
    resposta = requests.get(URL_OPEN_METEO_IFS, params=params, timeout=timeout)
    resposta.raise_for_status()
    payload = resposta.json()
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(payload.get("reason", "Erro retornado pelo Open-Meteo IFS"))
    locais = payload if isinstance(payload, list) else [payload]
    if len(locais) != len(ids):
        raise RuntimeError(
            f"Open-Meteo retornou {len(locais)} localizações; eram esperadas {len(ids)}."
        )
    return dict(zip(ids, locais))


def _selecionar_radiacao_ifs(resposta: dict[str, Any], instante_obs: datetime) -> dict[str, Any]:
    """Seleciona a última média horária concluída até o horário da observação.

    Os campos de radiação do Open-Meteo são médias da hora precedente. Se o
    timestamp da série é 14:00 UTC, por exemplo, a média representa 13:00–14:00;
    a geometria solar é calculada às 13:30 UTC.
    """
    hourly = resposta.get("hourly") or {}
    tempos_raw = hourly.get("time") or []
    if not tempos_raw:
        raise ValueError("Open-Meteo não retornou a série horária de radiação.")
    tempos = pd.DatetimeIndex([_parse_tempo_utc(t) for t in tempos_raw])
    obs = pd.Timestamp(instante_obs)
    obs = obs.tz_localize("UTC") if obs.tzinfo is None else obs.tz_convert("UTC")
    candidatos = np.flatnonzero(tempos <= obs)
    if len(candidatos) == 0:
        raise ValueError("Não há horário de radiação IFS anterior à observação Helper.")
    idx = int(candidatos[-1])
    fim = tempos[idx]
    inicio = fim - pd.Timedelta(hours=1)
    meio = inicio + pd.Timedelta(minutes=30)
    idade_min = (obs - fim).total_seconds() / 60.0
    if idade_min > 150:
        raise ValueError(f"Radiação IFS mais recente está defasada em {idade_min:.0f} minutos.")

    def valor(nome: str) -> float:
        serie = hourly.get(nome)
        if serie is None or idx >= len(serie):
            raise ValueError(f"Variável {nome} ausente na resposta do Open-Meteo.")
        n = _num(serie[idx])
        if n is None:
            raise ValueError(f"Valor inválido de {nome} para {fim.isoformat()}.")
        return max(0.0, n)

    nuvens = _interp_nuvens(tempos, hourly.get("cloud_cover") or [], meio)
    return {
        "ghi_wm2": valor("shortwave_radiation"),
        "direta_h_wm2": valor("direct_radiation"),
        "dhi_wm2": valor("diffuse_radiation"),
        "dni_wm2": valor("direct_normal_irradiance"),
        "cloud_cover_pct": nuvens,
        "valid_time": fim,
        "period_start": inicio,
        "period_midpoint": meio,
        "age_minutes": round(idade_min, 1),
    }


def coletar_estacoes_helper(timeout: int = 45) -> dict[str, Any]:
    """Retorna FeatureCollection GeoJSON com Tmrt/UTCI usando radiação ECMWF IFS HRES."""
    agora_utc = datetime.now(timezone.utc)
    r = requests.get(URL_API_HELPER, timeout=timeout)
    r.raise_for_status()
    body = r.json().get("body", [])

    por_id: dict[str, dict[str, Any]] = {}
    for est in body:
        if est.get("contract_id") == CONTRACT_ID_POA and est.get("station_id") in HELPER_STATIONS:
            por_id[est["station_id"]] = est

    # Uma única consulta em lote cobre as dez coordenadas.
    try:
        radiacao_por_id = _coletar_radiacao_ifs(timeout=timeout)
        erro_radiacao = None
    except Exception as erro:
        radiacao_por_id = {}
        erro_radiacao = str(erro)

    features = []
    for sid, (nome_padrao, lat, lon) in HELPER_STATIONS.items():
        est = por_id.get(sid) or {}
        nome = str(est.get("name") or nome_padrao)
        sens = {
            s.get("sensor_type"): s.get("value")
            for s in (est.get("readings") or [])
            if isinstance(s, dict) and s.get("sensor_type")
        }
        ta = _num(sens.get("temperature"))
        ur = _num(sens.get("humidity"))
        vento = _num(sens.get("wind_speed"))
        chuva = _num(sens.get("accumulated_rain"))
        dir_v = _num(sens.get("wind_direction"))
        uv = _num(sens.get("solar_radiation"))  # Mantido apenas como diagnóstico; não entra na Tmrt.
        dt_obs = _parse_ts(est, agora_utc)

        rad = None
        ghi = dni = dhi = dir_h = nuvens = zen = tmrt_val = utci_val = None
        status = "Sem leitura disponível"
        detalhe_erro = None

        if est and None not in (ta, ur, vento) and dt_obs is not None:
            if not (-50.0 <= ta <= 60.0 and 0.0 <= ur <= 100.0 and 0.0 <= vento <= 75.0):
                status = "Leitura Helper fora da faixa física"
            elif erro_radiacao:
                status = "Radiação IFS indisponível"
                detalhe_erro = erro_radiacao[:240]
            else:
                try:
                    rad = _selecionar_radiacao_ifs(radiacao_por_id[sid], dt_obs)
                    ghi = rad["ghi_wm2"]
                    dir_h = rad["direta_h_wm2"]
                    dhi = rad["dhi_wm2"]
                    dni = rad["dni_wm2"]
                    nuvens = rad["cloud_cover_pct"]
                    if nuvens is None:
                        raise ValueError("Cobertura de nuvens indisponível para a hora analisada.")

                    # A radiação é média do intervalo anterior; usa-se o ponto médio.
                    instante_solar = pd.DatetimeIndex([rad["period_midpoint"]])
                    zen = float(np.asarray(indices.zenite_solar(instante_solar, lat, lon)).reshape(-1)[0])
                    tmrt_val = float(np.asarray(indices.tmrt_era5(
                        ta, dni, dhi, dir_h, zen, ur=ur, cobertura_nuvens=nuvens
                    )).reshape(-1)[0])
                    v_10 = vento
                    if ALTURA_ANEMOMETRO_M != 10.0 and ALTURA_ANEMOMETRO_M > RUGOSIDADE_Z0_M:
                        v_10 *= math.log(10.0 / RUGOSIDADE_Z0_M) / math.log(ALTURA_ANEMOMETRO_M / RUGOSIDADE_Z0_M)
                    utci_val = float(np.asarray(indices.utci(ta, tmrt_val, v_10, ur)).reshape(-1)[0])
                    status = "Calculado (Helper + IFS HRES + Tmrt ERA5-HEAT + UTCI)"
                except Exception as erro:
                    status = "Falha no cálculo com radiação IFS"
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
            "dir_vento": dir_v,
            "uv_helper_diagnostico": uv,
            "ghi_wm2": round(ghi, 1) if ghi is not None else None,
            "rad_direta_horizontal_wm2": round(dir_h, 1) if dir_h is not None else None,
            "dhi_wm2": round(dhi, 1) if dhi is not None else None,
            "dni_wm2": round(dni, 1) if dni is not None else None,
            "cloud_cover_pct": round(nuvens, 1) if nuvens is not None else None,
            "zenite_graus": round(zen, 2) if zen is not None else None,
            "modelo_radiacao": MODELO_RADIACAO,
            "rad_period_start_utc": rad["period_start"].isoformat() if rad else None,
            "rad_period_end_utc": rad["valid_time"].isoformat() if rad else None,
            "rad_period_midpoint_utc": rad["period_midpoint"].isoformat() if rad else None,
            "rad_age_minutes": rad["age_minutes"] if rad else None,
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
