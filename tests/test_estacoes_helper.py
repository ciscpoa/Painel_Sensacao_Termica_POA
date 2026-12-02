"""Coleta das estações Helper com a rota nova (02/12/2026), sem acessar a rede.

A resposta simulada segue o formato observado em
https://api.helpertecnologia.com.br/defesa-civil/bff/public/dashboard/weather-monitor/poadc
(station_type=METEOROLOGICAL): id, name, latitude e longitude em texto, sensor_readings com
temperature (°C), accumulated_rain (mm) e wind_speed (km/h, sem created_at). Não há umidade.
"""
from datetime import datetime, timedelta, timezone

import pytest

from calor import estacoes

OBS = "2026-12-02T19:15:00.000Z"


def estacao_nova(sid, nome, lat, lon, temp=26.0, vento_kmh=9.0):
    return {
        "id": sid, "name": nome, "station_type": "METEOROLOGICAL", "created_at": OBS,
        "latitude": f"{lat:.8f}", "longitude": f"{lon:.8f}",
        "sensor_readings": [
            {"sensor_type": "accumulated_rain", "unit": "mm", "value": 0.4, "created_at": OBS},
            {"sensor_type": "temperature", "unit": "°C", "value": temp, "created_at": OBS},
            {"sensor_type": "wind_speed", "value": vento_kmh, "unit": "km/h", "max_value": 12.0, "min_value": 1.0},
        ],
        "fluviometric_station": None, "status_quota": False, "last_read_at": None,
    }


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


@pytest.fixture
def api_simulada(monkeypatch):
    chamadas = []
    corpo = [estacao_nova(sid, nome, lat - 0.001, lon + 0.001)
             for sid, (nome, lat, lon) in estacoes.HELPER_STATIONS.items()]
    corpo.append({"id": "outra", "name": "AMRIGS", "station_type": "ATMOSPHERIC", "sensor_readings": []})

    def falso_get(url, params=None, headers=None, timeout=None):
        chamadas.append({"url": url, "params": params, "headers": headers})
        n = len(estacoes.HELPER_STATIONS)
        if url == estacoes.URL_API_HELPER:
            return Resposta(corpo)
        if url == estacoes.URL_OPEN_METEO_SATELLITE:
            return Resposta([serie_goes() for _ in range(n)])
        if url == estacoes.URL_OPEN_METEO_IFS:
            return Resposta([serie_ifs() for _ in range(n)])
        raise AssertionError(f"URL inesperada: {url}")

    monkeypatch.setattr(estacoes.requests, "get", falso_get)
    return chamadas


def test_rota_nova_com_cabecalho_de_fuso(api_simulada):
    estacoes.coletar_estacoes_helper()
    helper = api_simulada[0]
    assert helper["url"].endswith("/defesa-civil/bff/public/dashboard/weather-monitor/poadc")
    assert helper["headers"]["x-timezone"] == "America/Sao_Paulo"
    assert helper["params"] == {"station_type": "METEOROLOGICAL"}


def test_calcula_utci_das_dez_estacoes_com_umidade_estimada(api_simulada):
    fc = estacoes.coletar_estacoes_helper()
    props = [f["properties"] for f in fc["features"]]
    assert len(props) == len(estacoes.HELPER_STATIONS)
    for p in props:
        assert p["utci_c"] is not None, p["status"]
        assert p["vento_ms"] == pytest.approx(9.0 / 3.6)                 # km/h convertido para m/s
        assert p["ur_fonte"] == estacoes.MODELO_UMIDADE
        assert p["ur_pct"] == pytest.approx(estacoes._ur_por_ponto_de_orvalho(26.0, 19.0), abs=0.05)
        assert "umidade estimada" in p["status"]
        assert p["observed_at_utc"].startswith("2026-12-02T19:15")


def test_usa_as_coordenadas_publicadas_pela_api(api_simulada):
    fc = estacoes.coletar_estacoes_helper()
    sid, (_, lat, lon) = next(iter(estacoes.HELPER_STATIONS.items()))
    f = next(f for f in fc["features"] if f["properties"]["station_id"] == sid)
    assert f["geometry"]["coordinates"] == [pytest.approx(lon + 0.001), pytest.approx(lat - 0.001)]
    ifs = next(c for c in api_simulada if c["url"] == estacoes.URL_OPEN_METEO_IFS)
    assert "dew_point_2m" in ifs["params"]["hourly"]
    assert f"{lat - 0.001:.5f}" in ifs["params"]["latitude"]


def test_umidade_do_sensor_tem_preferencia():
    est = estacao_nova("x", "X", -30.0, -51.2)
    est["sensor_readings"].append({"sensor_type": "humidity", "unit": "%", "value": 61, "created_at": OBS})
    assert estacoes._extrair_sensores(est)["humidity"] == 61


@pytest.mark.parametrize("ta,td,ur", [(25.0, 25.0, 100.0), (30.0, 20.0, 55.2), (20.0, 10.0, 52.7)])
def test_umidade_pelo_ponto_de_orvalho(ta, td, ur):
    assert estacoes._ur_por_ponto_de_orvalho(ta, td) == pytest.approx(ur, abs=0.3)


def test_coordenadas_fora_de_porto_alegre_sao_ignoradas():
    assert estacoes._coordenadas_estacao({"latitude": "0", "longitude": "0"}, (-30.1, -51.2)) == (-30.1, -51.2)
    assert estacoes._coordenadas_estacao({"latitude": "-30.05", "longitude": "-51.18"}, (-30.1, -51.2)) == (-30.05, -51.18)
