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
