"""Coleta as estações Helper, calcula Tmrt/UTCI e atualiza docs/dados/estacoes.json."""
from __future__ import annotations

from datetime import datetime
import json
import math
import os
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

from calor import estacoes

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
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporario, caminho)
    finally:
        if os.path.exists(temporario):
            os.unlink(temporario)


def main() -> None:
    agora = datetime.now(FUSO_POA)
    print(f"Atualizando estações em {agora.isoformat(timespec='seconds')}...")

    estacoes_fc = estacoes.coletar_estacoes_helper()
    features = estacoes_fc.get("features", [])
    validas = [f for f in features if f.get("properties", {}).get("utci_c") is not None]
    print(f"Helper: {len(features)} pontos; {len(validas)} com UTCI válido.")

    if len(features) != len(estacoes.HELPER_STATIONS):
        raise RuntimeError(
            f"A Helper retornou {len(features)} estações; esperadas {len(estacoes.HELPER_STATIONS)}."
        )
    if len(validas) < MIN_ESTACOES_VALIDAS:
        raise RuntimeError(
            f"Somente {len(validas)} estações possuem UTCI válido; mínimo para publicar: {MIN_ESTACOES_VALIDAS}. "
            "O arquivo anterior será preservado."
        )

    territorios_fc = estacoes.atribuir_territorios(SHAPEFILE, estacoes_fc)
    if not territorios_fc or len(territorios_fc.get("features", [])) != 17:
        n = len(territorios_fc.get("features", [])) if territorios_fc else 0
        raise RuntimeError(f"Foram geradas {n} subprefeituras; eram esperadas 17. Arquivo anterior preservado.")

    dados = {
        "atualizado_em": agora.isoformat(timespec="seconds"),
        "atualizado_em_utc": agora.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
        "frequencia_programada_minutos": 15,
        "modelo_radiacao": estacoes.MODELO_RADIACAO,
        "metodo_tmrt": "ERA5-HEAT adaptado: Jendritzky + Hardy + Idso/Unsworth-Monteith",
        "resolucao_radiacao": "Horária; média do intervalo de 60 minutos precedente",
        "estacoes": estacoes_fc,
        "territorios": territorios_fc,
    }
    gravar_json_atomico(SAIDA, dados)
    print(f"Subprefeituras: {len(territorios_fc['features'])}.")
    print(f"Arquivo atualizado: {SAIDA}")


if __name__ == "__main__":
    main()
