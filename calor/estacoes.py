"""Coleta das 10 estações meteorológicas de Porto Alegre (Helper Tecnologia),
estimativa de GHI via UV observado + Erbs et al. (1982), cálculo de Tmrt e UTCI
(reutilizando calor/indices.py) e associação espacial às 17 subprefeituras (rop.shp).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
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
CONTRACT_ID_POA = "61898029-2a65-4789-93b3-d58be1898d93"
ALTURA_ANEMOMETRO_M = 10.0
RUGOSIDADE_Z0_M = 0.01

# Estimativas cartográficas a partir dos marcadores do mapa PoaClima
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


def _decompor_erbs(ghi: float, zen_deg: float, dia_ano: int) -> tuple[float, float, float]:
    g = max(0.0, float(ghi))
    cos_z = math.cos(math.radians(float(zen_deg)))
    if g <= 0.0 or cos_z <= 0.065:
        return 0.0, g, 0.0
    isc = 1367.0 * (1.0 + 0.033 * math.cos(2.0 * math.pi * dia_ano / 365.0))
    kt = float(np.clip(g / max(isc * cos_z, 1e-9), 0.0, 1.2))
    if kt <= 0.22:
        kd = 1.0 - 0.09 * kt
    elif kt <= 0.80:
        kd = 0.9511 - 0.1604 * kt + 4.388 * kt**2 - 16.638 * kt**3 + 12.336 * kt**4
    else:
        kd = 0.165
    kd = float(np.clip(kd, 0.0, 1.0))
    dhi = kd * g
    dir_h = max(0.0, g - dhi)
    dni = min(dir_h / max(cos_z, 1e-9), isc)
    return float(dni), float(dhi), float(dir_h)


def _estimar_ghi_de_uv(uv_obs: float, uv_clr: float | None, zen_deg: float) -> float:
    cos_z = math.cos(math.radians(zen_deg))
    if cos_z <= 0.065 or uv_obs <= 0.0:
        return 0.0
    g_clr = max(0.0, 1098.0 * cos_z * math.exp(-0.057 / cos_z))
    if uv_clr is not None and uv_clr > 0.2:
        tau = float(np.clip(uv_obs / uv_clr, 0.0, 1.05))
    else:
        tau = float(np.clip(uv_obs / max(0.5, 11.0 * cos_z), 0.0, 1.0))
    return g_clr * tau


def _parse_ts(est: dict[str, Any], agora_utc: datetime) -> datetime:
    for k in ("updated_at", "last_update", "timestamp", "datetime", "reading_time", "created_at"):
        raw = est.get(k)
        if raw:
            try:
                dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
                return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
            except ValueError:
                pass
    return agora_utc


def coletar_estacoes_helper(uv_clear: float | None = None, timeout: int = 25) -> dict[str, Any]:
    """Retorna FeatureCollection GeoJSON das 10 estações Helper com UTCI calculada."""
    agora_utc = datetime.now(timezone.utc)
    r = requests.get(URL_API_HELPER, timeout=timeout)
    r.raise_for_status()
    body = r.json().get("body", [])

    por_id = {}
    for est in body:
        if est.get("contract_id") == CONTRACT_ID_POA and est.get("station_id") in HELPER_STATIONS:
            por_id[est["station_id"]] = est

    features = []
    for sid, (nome_padrao, lat, lon) in HELPER_STATIONS.items():
        est = por_id.get(sid) or {}
        nome = str(est.get("name") or nome_padrao)
        sens = {
            s.get("sensor_type"): s.get("value")
            for s in (est.get("readings") or [])
            if isinstance(s, dict) and s.get("sensor_type")
        }
        ta, ur = _num(sens.get("temperature")), _num(sens.get("humidity"))
        vento, uv = _num(sens.get("wind_speed")), _num(sens.get("solar_radiation"))
        chuva, dir_v = _num(sens.get("accumulated_rain")), _num(sens.get("wind_direction"))
        dt_obs = _parse_ts(est, agora_utc) if est else None

        ghi = dni = dhi = tmrt_val = utci_val = None
        status = "Sem leitura disponível"

        if None not in (ta, ur, vento, uv) and dt_obs is not None:
            if -50.0 <= ta <= 60.0 and 0.0 <= ur <= 100.0 and 0.0 <= vento <= 75.0 and uv >= 0.0:
                idx_t = pd.DatetimeIndex([pd.Timestamp(dt_obs)])
                zen = float(np.asarray(indices.zenite_solar(idx_t, lat, lon)).reshape(-1)[0])
                ghi = _estimar_ghi_de_uv(uv, uv_clear, zen)
                dni, dhi, dir_h = _decompor_erbs(ghi, zen, dt_obs.timetuple().tm_yday)
                tmrt_val = float(np.asarray(indices.tmrt_era5(ta, dni, dhi, dir_h, zen, ur=ur)).reshape(-1)[0])
                v_10 = vento
                if ALTURA_ANEMOMETRO_M != 10.0 and ALTURA_ANEMOMETRO_M > RUGOSIDADE_Z0_M:
                    v_10 *= math.log(10.0 / RUGOSIDADE_Z0_M) / math.log(ALTURA_ANEMOMETRO_M / RUGOSIDADE_Z0_M)
                utci_val = float(np.asarray(indices.utci(ta, tmrt_val, v_10, ur)).reshape(-1)[0])
                status = "Calculado (UV Helper + Erbs + Tmrt + UTCI)"
            else:
                status = "Leitura fora da faixa física"
        elif est:
            status = "Leitura incompleta de sensores"

        cor, fg, faixa = _classificar(utci_val)
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "station_id": sid,
                "estacao": nome,
                "ta_c": ta,
                "ur_pct": ur,
                "vento_ms": vento,
                "dir_vento": dir_v,
                "uv": uv,
                "ghi_wm2": round(ghi, 1) if ghi is not None else None,
                "chuva_mm": chuva,
                "tmrt_c": round(tmrt_val, 1) if tmrt_val is not None else None,
                "utci_c": round(utci_val, 1) if utci_val is not None else None,
                "faixa": faixa,
                "cor": cor,
                "fg": fg,
                "observed_at_local": dt_obs.astimezone(FUSO_POA).strftime("%d/%m %H:%M") if dt_obs else None,
                "status": status,
            },
        })

    return {"type": "FeatureCollection", "features": features}


def atribuir_territorios(caminho_shp: Path, estacoes_fc: dict[str, Any]) -> dict[str, Any] | None:
    """Dissolve rop.shp em 17 subprefeituras e atribui a UTCI pela estação interna ou mais próxima."""
    if not caminho_shp.exists():
        return None
    import geopandas as gpd
    import pyogrio
    from shapely.geometry import Point, mapping

    # O repositório mantém .shp/.dbf/.prj, mas pode não conter o índice .shx.
    # O GDAL consegue reconstruir o .shx a partir do .shp durante a leitura.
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
