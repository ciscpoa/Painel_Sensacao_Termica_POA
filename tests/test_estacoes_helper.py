"""Testes da coleta Helper + NOAA GFS, sem acesso à rede."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from calor import estacoes

OBS = "2026-12-02T19:15:00.000Z"


def leitura(tipo, valor, unidade, criado=OBS, sensor_id=None):
    return {
        "sensor_id": sensor_id or tipo,
        "unit": unidade,
        "sensor_type": tipo,
        "created_at": criado,
        "value": valor,
        "value_string": None,
        "min_value": valor,
        "max_value": valor,
    }


def estacao_api(
    sid,
    nome,
    lat,
    lon,
    temp=26.0,
    ur=60.0,
    vento_ms=2.5,
    uv=8.0,
    rad=None,
    criado_rad=OBS,
    com_umidade=True,
):
    """rad default reproduz o campo Helper suspeito: UV x 24,2."""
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
    return {
        "station_id": sid,
        "name": nome,
        "latitude": f"{lat:.8f}",
        "longitude": f"{lon:.8f}",
        "contract_id": estacoes.CONTRACT_ID_POA,
        "readings": leituras,
    }


class Resposta:
    def __init__(self, dados, status=200):
        self.dados = dados
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.dados


def serie_gfs():
    """Série horária instantânea; a Helper é observada às 19:15 UTC."""
    inicio = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)
    tempos = [
        (inicio + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M")
        for i in range(5)
    ]
    return {
        "hourly": {
            "time": tempos,
            "shortwave_radiation_instant": [500.0, 600.0, 700.0, 800.0, 900.0],
            "diffuse_radiation_instant": [150.0, 200.0, 250.0, 300.0, 350.0],
            "cloud_cover": [35.0, 40.0, 45.0, 50.0, 55.0],
            "dew_point_2m": [17.0, 19.0, 21.0, 23.0, 25.0],
        }
    }


def simular(monkeypatch, fabrica=estacao_api, **kwargs):
    chamadas = []
    corpo = [
        fabrica(sid, nome, lat - 0.001, lon + 0.001, **kwargs)
        for sid, (nome, lat, lon) in estacoes.HELPER_STATIONS.items()
    ]
    corpo.append({
        "station_id": "fluv",
        "name": "CAIS MAUÁ C6",
        "latitude": "-30.02",
        "longitude": "-51.22",
        "contract_id": estacoes.CONTRACT_ID_POA,
        "quota_reference": [],
        "readings": [leitura("cota", 0.75, "m")],
    })

    def falso_get(url, params=None, headers=None, timeout=None):
        chamadas.append({"url": url, "params": params, "headers": headers})
        n = len(estacoes.HELPER_STATIONS)
        if url == estacoes.URL_API_HELPER:
            return Resposta({"statusCode": 200, "body": corpo})
        if url == estacoes.URL_OPEN_METEO_GFS:
            return Resposta([serie_gfs() for _ in range(n)])
        raise AssertionError(f"URL inesperada: {url}")

    monkeypatch.setattr(estacoes.requests, "get", falso_get)
    monkeypatch.setattr(
        estacoes.indices,
        "zenite_solar",
        lambda tempos, lat, lon: np.array([20.0]),
    )
    monkeypatch.setattr(
        estacoes.indices,
        "tmrt_era5",
        lambda ta, dni, dhi, dir_h, zen, **kwargs: np.array([40.0]),
    )
    monkeypatch.setattr(
        estacoes.indices,
        "utci",
        lambda ta, tmrt, vento, ur: np.array([31.5]),
    )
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


def test_radiacao_helper_derivada_do_uv_e_ignorada_gfs_usado(monkeypatch):
    chamadas = simular(monkeypatch)
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["utci_c"] == pytest.approx(31.5), p["detalhe_erro"]
        assert p["radiacao_helper_derivada_uv"] is True
        assert p["fonte_radiacao"] == estacoes.MODELO_RADIACAO
        assert p["ghi_wm2"] == pytest.approx(625.0)
        assert p["dhi_wm2"] == pytest.approx(212.5)
        assert p["rad_direta_horizontal_wm2"] == pytest.approx(412.5)
        assert p["dni_wm2"] == pytest.approx(412.5 / np.cos(np.deg2rad(20.0)), abs=0.1)
        assert p["ghi_helper_wm2"] == pytest.approx(8.0 * 24.2)
        assert p["rad_timestamp_utc"] == "2026-12-02T19:15:00+00:00"
        assert p["rad_hora_fonte_inicio_utc"] == "2026-12-02T19:00:00+00:00"
        assert p["rad_hora_fonte_fim_utc"] == "2026-12-02T20:00:00+00:00"
        assert p["rad_fracao_interpolacao"] == pytest.approx(0.25)
        assert p["rad_interpolado_no_horario_observacao"] is True
        assert "NOAA GFS" in p["status"]

    chamadas_gfs = next(c for c in chamadas if c["url"] == estacoes.URL_OPEN_METEO_GFS)
    variaveis = chamadas_gfs["params"]["hourly"].split(",")
    assert "shortwave_radiation_instant" in variaveis
    assert "diffuse_radiation_instant" in variaveis
    assert "cloud_cover" in variaveis
    assert "dew_point_2m" in variaveis
    # Directa horizontal e DNI são derivadas de GHI, DHI e zênite.
    assert "direct_radiation_instant" not in variaveis
    assert "direct_normal_irradiance_instant" not in variaveis


def test_valor_solar_helper_independente_tambem_nao_substitui_gfs(monkeypatch):
    simular(monkeypatch, rad=850.0)
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["utci_c"] is not None, p["detalhe_erro"]
        assert p["radiacao_helper_derivada_uv"] is False
        assert p["fonte_radiacao"] == estacoes.MODELO_RADIACAO
        assert p["ghi_wm2"] == pytest.approx(625.0)
        assert p["ghi_helper_wm2"] == pytest.approx(850.0)


def test_horario_antigo_da_radiacao_helper_nao_afeta_gfs(monkeypatch):
    simular(monkeypatch, rad=850.0, criado_rad="2026-12-02T16:00:00.000Z")
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["utci_c"] is not None
        assert p["fonte_radiacao"] == estacoes.MODELO_RADIACAO
        assert p["ghi_wm2"] == pytest.approx(625.0)


def test_sensores_da_rota_nova(monkeypatch):
    simular(monkeypatch)
    for p in propriedades(estacoes.coletar_estacoes_helper()):
        assert p["ur_pct"] == 60.0 and p["ur_fonte"].startswith("Helper")
        assert p["vento_ms"] == pytest.approx(2.5)
        assert p["vento_rajada_ms"] == pytest.approx(6.0)
        assert p["dir_vento"] == 180
        assert p["uv_helper_diagnostico"] == pytest.approx(8.0)
        assert p["observed_at_utc"].startswith("2026-12-02T19:15")


def test_sem_umidade_usa_ponto_de_orvalho_do_gfs(monkeypatch):
    simular(monkeypatch, com_umidade=False)
    for p in propriedades(estacoes.coletar_estacoes_helper()):
        assert p["ur_fonte"] == estacoes.MODELO_UMIDADE
        assert p["ur_pct"] == pytest.approx(
            estacoes._ur_por_ponto_de_orvalho(26.0, 19.5), abs=0.05
        )
        assert p["ponto_orvalho_gfs_c"] == pytest.approx(19.5)


def test_usa_as_coordenadas_publicadas_pela_api(monkeypatch):
    chamadas = simular(monkeypatch)
    estacoes.coletar_estacoes_helper()
    sid, (_, lat, lon) = next(iter(estacoes.HELPER_STATIONS.items()))
    # As coordenadas são enviadas como listas paralelas à API GFS.
    gfs = next(c for c in chamadas if c["url"] == estacoes.URL_OPEN_METEO_GFS)
    latitudes = [float(v) for v in gfs["params"]["latitude"].split(",")]
    longitudes = [float(v) for v in gfs["params"]["longitude"].split(",")]
    assert latitudes[0] == pytest.approx(lat - 0.001)
    assert longitudes[0] == pytest.approx(lon + 0.001)
    assert len(latitudes) == len(longitudes) == len(estacoes.HELPER_STATIONS)


def test_interpolacao_exata_para_horario_helper():
    resultado = estacoes._selecionar_radiacao_gfs(
        serie_gfs(), datetime.fromisoformat(OBS.replace("Z", "+00:00"))
    )
    assert resultado["valid_time"].isoformat() == "2026-12-02T19:15:00+00:00"
    assert resultado["ghi_wm2"] == pytest.approx(625.0)
    assert resultado["dhi_wm2"] == pytest.approx(212.5)
    assert resultado["direta_h_wm2"] == pytest.approx(412.5)
    assert resultado["cloud_cover_pct"] == pytest.approx(41.25)
    assert resultado["dew_point_c"] == pytest.approx(19.5)
    assert resultado["interpolation_fraction"] == pytest.approx(0.25)


def test_interpolacao_nao_extrapola_fora_da_serie():
    resposta = serie_gfs()
    instante = datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="não está enquadrado"):
        estacoes._selecionar_radiacao_gfs(resposta, instante)


def test_interpolacao_rejeita_lacuna_temporal_grande():
    resposta = {
        "hourly": {
            "time": ["2026-12-02T18:00", "2026-12-02T20:00"],
            "shortwave_radiation_instant": [500.0, 700.0],
        }
    }
    instante = datetime(2026, 12, 2, 19, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="Intervalo GFS de 120 min"):
        estacoes._interpolar_variavel_gfs(
            resposta, "shortwave_radiation_instant", instante
        )


def test_teste_da_radiacao_derivada():
    assert estacoes._radiacao_derivada_do_uv(188.76, 7.8) is True
    assert estacoes._radiacao_derivada_do_uv(19.36, 0.8) is True
    assert estacoes._radiacao_derivada_do_uv(950.0, 8.0) is False
    assert estacoes._radiacao_derivada_do_uv(0.0, 0.0) is None
    noite = [estacao_api("a", "A", -30.0, -51.2, uv=0.0, rad=0.0)]
    assert estacoes._radiacao_helper_e_medida(noite) is False


@pytest.mark.parametrize(
    "ta,td,ur",
    [(25.0, 25.0, 100.0), (30.0, 20.0, 55.2), (20.0, 10.0, 52.7)],
)
def test_umidade_pelo_ponto_de_orvalho(ta, td, ur):
    assert estacoes._ur_por_ponto_de_orvalho(ta, td) == pytest.approx(ur, abs=0.3)


def test_coordenadas_fora_de_porto_alegre_sao_ignoradas():
    assert estacoes._coordenadas_estacao(
        {"latitude": "0", "longitude": "0"}, (-30.1, -51.2)
    ) == (-30.1, -51.2)
    assert estacoes._coordenadas_estacao(
        {"latitude": "-30.05", "longitude": "-51.18"}, (-30.1, -51.2)
    ) == (-30.05, -51.18)


def test_interpolacao_vento_gfs_10m_quando_presente():
    resp = serie_gfs()
    n_pontos = len(resp["hourly"]["time"])
    resp["hourly"]["wind_speed_10m"] = [
        4.0 + i for i in range(n_pontos)
    ]
    instante = datetime.fromisoformat(OBS.replace("Z", "+00:00"))
    dados = estacoes._selecionar_dados_gfs(resp, instante)
    assert dados["wind_10m_ms"] is not None
    assert 4.0 <= dados["wind_10m_ms"] <= 4.0 + n_pontos


def test_vento_gfs_10m_tem_prioridade_sobre_vento_helper(monkeypatch):
    simular(monkeypatch)
    gfs_orig = estacoes._coletar_dados_gfs

    def gfs_com_vento(*args, **kwargs):
        dados = gfs_orig(*args, **kwargs)
        for loc in dados.values():
            n = len(loc["hourly"]["time"])
            loc["hourly"]["wind_speed_10m"] = [7.5] * n
        return dados

    monkeypatch.setattr(estacoes, "_coletar_dados_gfs", gfs_com_vento)
    fc = estacoes.coletar_estacoes_helper()
    for p in propriedades(fc):
        assert p["vento_gfs_10m_ms"] == pytest.approx(7.5)
        assert p["vento_10m_ms"] == pytest.approx(7.5)
        assert p["vento_fonte"] == estacoes.MODELO_VENTO
