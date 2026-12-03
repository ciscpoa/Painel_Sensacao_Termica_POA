"""Coleta das estações Helper pela rota /sensors/{hash} (revisão 1.5.0, 03/12/2026), sem rede.

A resposta simulada segue o exemplo da documentação da Helper: statusCode e body, e em cada
estação station_id, name, latitude e longitude em texto, contract_id e readings com
temperature, humidity, atm_pressure, solar_radiation, uv_index, wind_direction,
accumulated_rain, wind_speed e wind_burst (vento em m/s).
"""
from datetime import datetime, timedelta, timezone

import pytest

from calor import estacoes

OBS = "2026-12-02T19:15:00.000Z"


def leitura(tipo, valor, unidade, criado=OBS):
    return {"sensor_id": tipo, "unit": unidade, "sensor_type": tipo, "created_at": criado,
            "value": valor, "value_string": None, "min_value": valor, "max_value": valor}


def estacao_api(sid, nome, lat, lon, temp=26.0, ur=60.0, vento_ms=2.5, uv=8.0, rad=None,
                criado_rad=OBS, com_umidade=True):
    """rad=None imita a Helper em 03/12/2026: solar_radiation = uv_index × 24,2."""
    rad = round(uv * 24.2, 2) if rad is None else rad
    leituras = [
        leitura("temperature", temp, "°C"),
        leitura("atm_pressure", 1013.0, "hPa"),
        leitura("solar_radiation", rad, "W/m²", criado_rad),
        leitura("uv_index", uv, "UV", criado_rad),
        leitura("wind_direction", 180, "°"),
        leitura("accumulated_rain", 0.0, "mm"),
        leitura("wind_speed", vento_ms, "m/s"),
        leitura("wind_burst", 6.0, "m/s"),
    ]
    if com_umidade:
        leituras.append(leitura("humidity", ur, "%"))
    return {"station_id": sid, "name": nome, "latitude": f"{lat:.8f}", "longitude": f"{lon:.8f}",
            "contract_id": estacoes.CONTRACT_ID_POA, "readings": leituras}


class Resposta:
    def __init__(self, dados, status=200):
        self.dados, self.status_code = dados, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.dados


def serie_goes():
    inicio = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
    tempos = [(inicio + timedelta(minutes=10 * i)).strftime("%Y-%m-%dT%H:%M") for i in range(12)]
    return {"hourly": {"time": tempos,
                       "shortwave_radiation_instant": [600.0] * 12,
                       "direct_radiation_instant": [400.0] * 12,
                       "diffuse_radiation_instant": [200.0] * 12,
                       "direct_normal_irradiance_instant": [700.0] * 12}}


def serie_ifs():
    tempos = [f"2026-12-02T{h:02d}:00" for h in range(16, 23)]
    return {"hourly": {"time": tempos, "cloud_cover": [40.0] * 7, "dew_point_2m": [19.0] * 7}}


def simular(monkeypatch, fabrica=estacao_api, **kwargs):
    chamadas = []
    corpo = [fabrica(sid, nome, lat - 0.001, lon + 0.001, **kwargs)
             for sid, (nome, lat, lon) in estacoes.HELPER_STATIONS.items()]
    corpo.append({"station_id": "fluv", "name": "CAIS MAUÁ C6", "latitude": "-30.02", "longitude": "-51.22",
                  "contract_id": estacoes.CONTRACT_ID_POA, "quota_reference": [],
                  "readings": [leitura("cota", 0.75, "m")]})

    def falso_get(url, params=None, headers=None, timeout=None):
        chamadas.append({"url": url, "params": params, "headers": headers})
        n = len(estacoes.HELPER_STATIONS)
        if url == estacoes.URL_API_HELPER:
            return Resposta({"statusCode": 200, "body": corpo})
        if url == estacoes.URL_OPEN_METEO_SATELLITE:
            return Resposta([serie_goes() for _ in range(n)])
        if url == estacoes.URL_OPEN_METEO_IFS:
            return Resposta([serie_ifs() for _ in range(n)])
        raise AssertionError(f"URL inesperada: {url}")

    monkeypatch.setattr(estacoes.requests, "get", falso_get)
    return chamadas


def propriedades(fc):
    return [f["properties"] for f in fc["features"]]


def test_rota_do_hash_do_contrato(monkeypatch):
    chamadas = simular(monkeypatch)
    estacoes.coletar_estacoes_helper()
    helper = chamadas[0]
    assert "/dashboard/weather-monitor/public/sensors/" in helper["url"]
    assert helper["url"].endswith(estacoes.HASH_CONTRATO_POA)
    assert helper["headers"]["Accept"] == "application/json"


def test_radiacao_derivada_do_uv_e_recusada_e_usa_goes(monkeypatch):
    simular(monkeypatch)
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["utci_c"] is not None, p["status"]
        assert p["radiacao_helper_derivada_uv"] is True
        assert p["fonte_radiacao"] == estacoes.MODELO_RADIACAO          # GOES-19
        assert p["ghi_wm2"] == pytest.approx(600.0)
        assert p["ghi_helper_wm2"] == pytest.approx(8.0 * 24.2)
        assert "GOES-19" in p["status"]


def test_radiacao_medida_na_estacao_entra_na_tmrt(monkeypatch):
    simular(monkeypatch, rad=850.0)
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["utci_c"] is not None, p["status"]
        assert p["radiacao_helper_derivada_uv"] is False
        assert p["fonte_radiacao"] == estacoes.MODELO_RADIACAO_ESTACAO
        assert p["ghi_wm2"] == pytest.approx(850.0)
        assert p["dhi_wm2"] + p["rad_direta_horizontal_wm2"] == pytest.approx(850.0, abs=0.2)
        assert "radiação da estação" in p["status"]


def test_radiacao_da_estacao_antiga_volta_para_o_goes(monkeypatch):
    simular(monkeypatch, rad=850.0, criado_rad="2026-12-02T16:00:00.000Z")
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["utci_c"] is not None
        assert p["fonte_radiacao"] == estacoes.MODELO_RADIACAO
        assert "min de diferença" in (p["detalhe_erro"] or "")


def test_sensores_da_rota_nova(monkeypatch):
    simular(monkeypatch)
    for p in propriedades(estacoes.coletar_estacoes_helper()):
        assert p["ur_pct"] == 60.0 and p["ur_fonte"].startswith("Helper")
        assert p["vento_ms"] == pytest.approx(2.5)                     # já em m/s
        assert p["vento_rajada_ms"] == pytest.approx(6.0)
        assert p["dir_vento"] == 180
        assert p["uv_helper_diagnostico"] == pytest.approx(8.0)
        assert p["observed_at_utc"].startswith("2026-12-02T19:15")


def test_sem_umidade_usa_o_ponto_de_orvalho_do_ifs(monkeypatch):
    simular(monkeypatch, com_umidade=False)
    for p in propriedades(estacoes.coletar_estacoes_helper()):
        assert p["ur_fonte"] == estacoes.MODELO_UMIDADE
        assert p["ur_pct"] == pytest.approx(estacoes._ur_por_ponto_de_orvalho(26.0, 19.0), abs=0.05)


def test_usa_as_coordenadas_publicadas_pela_api(monkeypatch):
    chamadas = simular(monkeypatch)
    fc = estacoes.coletar_estacoes_helper()
    sid, (_, lat, lon) = next(iter(estacoes.HELPER_STATIONS.items()))
    f = next(f for f in fc["features"] if f["properties"]["station_id"] == sid)
    assert f["geometry"]["coordinates"] == [pytest.approx(lon + 0.001), pytest.approx(lat - 0.001)]
    ifs = next(c for c in chamadas if c["url"] == estacoes.URL_OPEN_METEO_IFS)
    assert "dew_point_2m" in ifs["params"]["hourly"]


def test_teste_da_radiacao_derivada():
    assert estacoes._radiacao_derivada_do_uv(188.76, 7.8) is True
    assert estacoes._radiacao_derivada_do_uv(19.36, 0.8) is True
    assert estacoes._radiacao_derivada_do_uv(950.0, 8.0) is False
    assert estacoes._radiacao_derivada_do_uv(0.0, 0.0) is None          # noite: não dá para saber
    noite = [estacao_api("a", "A", -30.0, -51.2, uv=0.0, rad=0.0)]
    assert estacoes._radiacao_helper_e_medida(noite) is False            # sem teste possível: usa GOES


def test_separacao_razo_muller_witwer():
    # Noite e sol rasante: toda a GHI é difusa.
    assert estacoes._separar_radiacao_razo_muller_witwer(0.0, 95.0) == (0.0, 0.0, 0.0)
    assert estacoes._separar_radiacao_razo_muller_witwer(3.0, 89.9) == (3.0, 0.0, 0.0)
    # Céu limpo ao meio-dia de verão (kt ≈ 0,77): predominância da direta.
    dif, dir_h, dni = estacoes._separar_radiacao_razo_muller_witwer(1000.0, 20.0)
    assert dif + dir_h == pytest.approx(1000.0)
    assert dif < 0.3 * 1000.0 and dni == pytest.approx(dir_h / 0.9396926, rel=1e-6)
    # Nublado (kt ≈ 0,15): quase toda difusa.
    dif, dir_h, _ = estacoes._separar_radiacao_razo_muller_witwer(200.0, 20.0)
    assert dif > 0.9 * 200.0


@pytest.mark.parametrize("ta,td,ur", [(25.0, 25.0, 100.0), (30.0, 20.0, 55.2), (20.0, 10.0, 52.7)])
def test_umidade_pelo_ponto_de_orvalho(ta, td, ur):
    assert estacoes._ur_por_ponto_de_orvalho(ta, td) == pytest.approx(ur, abs=0.3)


def test_coordenadas_fora_de_porto_alegre_sao_ignoradas():
    assert estacoes._coordenadas_estacao({"latitude": "0", "longitude": "0"}, (-30.1, -51.2)) == (-30.1, -51.2)
    assert estacoes._coordenadas_estacao({"latitude": "-30.05", "longitude": "-51.18"}, (-30.1, -51.2)) == (-30.05, -51.18)
