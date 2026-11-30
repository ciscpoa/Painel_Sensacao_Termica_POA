"""Atualiza Helper/UTCI, subprefeituras e alertas regionais do POA Clima."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

from shapely.geometry import shape

from calor import estacoes
from calor.defesa_civil import coletar_alertas_defesa_civil

ROOT = Path(__file__).resolve().parent
SAIDA = ROOT / "docs" / "dados" / "estacoes.json"
SHAPEFILE = ROOT / "dados" / "rop.shp"
FUSO_POA = ZoneInfo("America/Sao_Paulo")
MIN_ESTACOES_VALIDAS = 5


def gravar_json_atomico(caminho: Path, dados: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    fd, temporario = tempfile.mkstemp(prefix="estacoes_", suffix=".tmp", dir=caminho.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
            arquivo.write(texto)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, caminho)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)


def carregar_arquivo_anterior() -> dict:
    try:
        with SAIDA.open("r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
        return dados if isinstance(dados, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def adicionar_pontos_representativos(territorios_fc: dict) -> None:
    """Adiciona um ponto garantidamente interno a cada subprefeitura."""
    for feature in territorios_fc.get("features", []):
        geometria = feature.get("geometry")
        if not geometria:
            continue
        ponto = shape(geometria).representative_point()
        feature.setdefault("properties", {})["ponto_mapa"] = [
            round(float(ponto.x), 7), round(float(ponto.y), 7)
        ]


def obter_alertas_com_fallback(anteriores: dict, agora: datetime) -> dict:
    """Em falha, preserva a leitura anterior como NÃO VALIDADA."""
    novo = coletar_alertas_defesa_civil(agora=agora)
    if novo.get("consultado") and novo.get("estrutura_ok") and len(novo.get("regioes", [])) == 17:
        return novo

    antigos = anteriores.get("alertas_defesa_civil")
    if isinstance(antigos, dict) and len(antigos.get("regioes", [])) == 17:
        preservado = dict(antigos)
        preservado["consultado"] = False
        preservado["estrutura_ok"] = False
        preservado["estado_publicacao"] = "ultima_leitura_validada"
        preservado["ultima_tentativa_em"] = agora.isoformat(timespec="seconds")
        preservado["erro_ultima_tentativa"] = novo.get("erro", "Falha ao validar a API regional.")
        return preservado
    return novo


def imprimir_diagnostico_estacoes(features: list[dict]) -> None:
    """Expõe, no log do Actions, por que cada estação ficou sem UTCI."""
    print("[Diagnóstico UTCI] Detalhes das estações sem índice válido:")
    for feature in features:
        props = feature.get("properties", {})
        if props.get("utci_c") is not None:
            continue
        print(
            "[Diagnóstico UTCI] "
            f"{props.get('estacao', 'Estação sem nome')}: "
            f"status={props.get('status', 'não informado')}; "
            f"Ta={props.get('ta_c')}; UR={props.get('ur_pct')}; "
            f"vento={props.get('vento_ms')} m/s; "
            f"rad_age={props.get('rad_age_minutes')} min; "
            f"erro={props.get('detalhe_erro') or 'não informado'}"
        )


def main() -> None:
    agora = datetime.now(FUSO_POA)
    anteriores = carregar_arquivo_anterior()
    print(f"Atualizando estações e alertas regionais em {agora.isoformat(timespec='seconds')}...")

    estacoes_fc = estacoes.coletar_estacoes_helper()
    features = estacoes_fc.get("features", [])
    validas = [f for f in features if f.get("properties", {}).get("utci_c") is not None]
    print(f"Helper: {len(features)} pontos; {len(validas)} com UTCI válido.")
    if len(features) != len(estacoes.HELPER_STATIONS):
        raise RuntimeError(
            f"A Helper retornou {len(features)} estações; esperadas {len(estacoes.HELPER_STATIONS)}."
        )
    if len(validas) < MIN_ESTACOES_VALIDAS:
        imprimir_diagnostico_estacoes(features)
        raise RuntimeError(
            f"Somente {len(validas)} estações possuem UTCI válido; mínimo: {MIN_ESTACOES_VALIDAS}. "
            "O JSON anterior foi preservado para não publicar dados incompletos."
        )

    territorios_fc = estacoes.atribuir_territorios(SHAPEFILE, estacoes_fc)
    if not territorios_fc or len(territorios_fc.get("features", [])) != 17:
        n = len(territorios_fc.get("features", [])) if territorios_fc else 0
        raise RuntimeError(f"Foram geradas {n} subprefeituras; eram esperadas 17.")
    adicionar_pontos_representativos(territorios_fc)

    alertas_dc = obter_alertas_com_fallback(anteriores, agora)
    print(
        "POA Clima / Defesa Civil: "
        f"consultado={alertas_dc.get('consultado')}; "
        f"regiões={alertas_dc.get('total_regioes', 0)}; "
        f"alertas vigentes={alertas_dc.get('total_alertas_vigentes', 0)}; "
        f"estado={alertas_dc.get('estado_publicacao')}"
    )

    dados = {
        "atualizado_em": agora.isoformat(timespec="seconds"),
        "atualizado_em_utc": agora.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
        "frequencia_programada_minutos": 15,
        "modelo_radiacao": estacoes.MODELO_RADIACAO,
        "metodo_tmrt": "ERA5-HEAT adaptado: Jendritzky + Hardy + Idso/Unsworth-Monteith",
        "resolucao_radiacao": "Horária; média do intervalo de 60 minutos precedente",
        "estacoes": estacoes_fc,
        "territorios": territorios_fc,
        "alertas_defesa_civil": alertas_dc,
    }
    gravar_json_atomico(SAIDA, dados)
    print(f"Subprefeituras: {len(territorios_fc['features'])}.")
    print(f"Arquivo atualizado: {SAIDA}")


if __name__ == "__main__":
    main()
