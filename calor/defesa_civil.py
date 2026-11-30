# -*- coding: utf-8 -*-
"""Coleta os alertas regionais ativos do POA Clima / Defesa Civil de Porto Alegre.

A rota usada é a mesma rota pública de alertas agrupados por região consumida
pelo aplicativo POA Clima. Cada registro traz `order`, `name` e `alert`.
O `order` identifica uma das 17 regiões do mapa e é associado ao NUM do rop.shp.

Falha de consulta ou estrutura incompleta nunca é convertida em "sem risco".
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

FUSO_POA = ZoneInfo("America/Sao_Paulo")
URL_POACLIMA = "https://prefeitura.poa.br/poaclima/"
URL_APLICATIVO = "https://clima.helpertecnologia.com.br/poadc"
URL_API_ALERTAS = (
    "https://api.helpertecnologia.com.br/defesa-civil/bff/climate/alert/"
    "public/poadc/grouped-by-region"
)
TIMEOUT_S = 25
TENTATIVAS = 3

NIVEIS = {
    "noRisk": {"estado": "sem_aviso", "rotulo": "Sem risco (monitoramento)"},
    "attention_notice": {"estado": "amarelo", "rotulo": "Aviso de atenção"},
    "high_risk": {"estado": "laranja", "rotulo": "Alerta de risco alto"},
    "very_high_risk": {"estado": "vermelho", "rotulo": "Alerta de risco muito alto"},
    "extreme_risk": {"estado": "roxo", "rotulo": "Alerta de risco extremo"},
}


def _agora_local(agora: datetime | None = None) -> datetime:
    if agora is None:
        return datetime.now(FUSO_POA)
    if agora.tzinfo is None:
        return agora.replace(tzinfo=FUSO_POA)
    return agora.astimezone(FUSO_POA)


def _parse_data(valor: Any, campo: str) -> tuple[datetime, bool]:
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"Campo {campo} ausente no alerta regional.")
    texto = valor.strip().replace("Z", "+00:00")
    try:
        instante = datetime.fromisoformat(texto)
    except ValueError as exc:
        raise ValueError(f"Campo {campo} possui data inválida: {valor!r}") from exc
    assumiu_fuso = instante.tzinfo is None
    if assumiu_fuso:
        instante = instante.replace(tzinfo=FUSO_POA)
    return instante.astimezone(FUSO_POA), assumiu_fuso


def _texto_seguro(valor: Any, limite: int = 4000) -> str:
    if valor is None:
        return ""
    if not isinstance(valor, str):
        raise ValueError("Descrição do alerta regional não é texto.")
    sopa = BeautifulSoup(valor, "html.parser")
    for tag in sopa(("script", "style", "noscript")):
        tag.decompose()
    texto = " ".join(sopa.get_text(" ", strip=True).split())
    return texto[:limite]


def normalizar_alertas_por_regiao(payload: Any, agora: datetime | None = None) -> dict[str, Any]:
    """Valida e normaliza uma resposta com as 17 regiões do POA Clima."""
    agora = _agora_local(agora)
    if not isinstance(payload, list) or len(payload) != 17:
        raise ValueError("POA Clima não retornou a lista completa das 17 regiões.")

    vistos: set[int] = set()
    regioes: list[dict[str, Any]] = []
    total_alertas = 0
    total_ativos = 0

    for bruto in payload:
        if not isinstance(bruto, dict):
            raise ValueError("Registro de região do POA Clima não é um objeto.")
        ordem = bruto.get("order")
        if type(ordem) is not int or ordem < 1 or ordem > 17 or ordem in vistos:
            raise ValueError("Identificadores order ausentes, duplicados ou fora de 1–17.")
        nome = bruto.get("name")
        if not isinstance(nome, str) or not nome.strip():
            raise ValueError(f"Região {ordem} sem nome válido.")
        vistos.add(ordem)

        alerta_bruto = bruto.get("alert")
        alerta: dict[str, Any] | None = None
        criticality = "noRisk"
        estado = "sem_aviso"
        rotulo = NIVEIS["noRisk"]["rotulo"]

        if alerta_bruto is not None:
            if not isinstance(alerta_bruto, dict):
                raise ValueError(f"Alerta inválido na região {ordem}.")
            criticality = str(alerta_bruto.get("criticality") or "")
            if criticality not in NIVEIS:
                # Não converte nível desconhecido em verde; a região ficará cinza.
                criticality = "unknown"
                estado = "indefinido"
                rotulo = "Nível de risco não reconhecido"
            elif criticality == "noRisk":
                estado = "sem_aviso"
                rotulo = NIVEIS[criticality]["rotulo"]
            else:
                inicio, fuso_inicio_assumido = _parse_data(alerta_bruto.get("start_date"), "start_date")
                fim, fuso_fim_assumido = _parse_data(alerta_bruto.get("end_date"), "end_date")
                if fim <= inicio:
                    raise ValueError(f"Vigência inválida na região {ordem}.")
                tipos_brutos = alerta_bruto.get("alert_types") or []
                if not isinstance(tipos_brutos, list):
                    raise ValueError(f"alert_types inválido na região {ordem}.")
                tipos: list[str] = []
                for item in tipos_brutos:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                        raise ValueError(f"Tipo de alerta inválido na região {ordem}.")
                    tipo = " ".join(item["name"].split())[:160]
                    if tipo and tipo not in tipos:
                        tipos.append(tipo)

                descricao = _texto_seguro(alerta_bruto.get("alert_description"))
                if fim <= agora:
                    # O alerta terminou: não permanece colorindo a região.
                    estado = "sem_aviso"
                    criticality = "noRisk"
                    rotulo = NIVEIS["noRisk"]["rotulo"]
                else:
                    nivel = NIVEIS[criticality]
                    estado = nivel["estado"]
                    rotulo = nivel["rotulo"]
                    total_alertas += 1
                    if inicio <= agora < fim:
                        total_ativos += 1
                    alerta = {
                        "criticality": criticality,
                        "rotulo": rotulo,
                        "inicio": inicio.isoformat(timespec="minutes"),
                        "fim": fim.isoformat(timespec="minutes"),
                        "ativo_agora": inicio <= agora < fim,
                        "futuro": inicio > agora,
                        "fuso_assumido": fuso_inicio_assumido or fuso_fim_assumido,
                        "tipos": tipos,
                        "descricao": descricao,
                        "id": str(alerta_bruto.get("id") or ""),
                    }

        regioes.append({
            "NUM": ordem,
            "NOME_POACLIMA": nome.strip()[:120],
            "criticality": criticality,
            "estado": estado,
            "rotulo": rotulo,
            "alerta": alerta,
        })

    if vistos != set(range(1, 18)):
        faltantes = sorted(set(range(1, 18)) - vistos)
        raise ValueError(f"POA Clima não retornou todas as regiões; faltantes: {faltantes}.")

    regioes.sort(key=lambda item: item["NUM"])
    return {
        "consultado": True,
        "estrutura_ok": True,
        "estado_publicacao": "atualizado",
        "fonte": "POA Clima / Defesa Civil de Porto Alegre",
        "url": URL_POACLIMA,
        "url_api": URL_API_ALERTAS,
        "verificado_em": agora.isoformat(timespec="seconds"),
        "regra": "Alertas por região, conforme criticality e start_date/end_date publicados pelo POA Clima.",
        "total_regioes": len(regioes),
        "total_alertas_vigentes": total_alertas,
        "total_alertas_ativos_agora": total_ativos,
        "regioes": regioes,
    }


def coletar_alertas_defesa_civil(
    agora: datetime | None = None,
    tentativas: int = TENTATIVAS,
    timeout: int = TIMEOUT_S,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """Consulta a API regional do POA Clima; falha é sinalizada, nunca vira verde."""
    agora = _agora_local(agora)
    headers = {
        "Accept": "application/json",
        "Origin": "https://clima.helpertecnologia.com.br",
        "Referer": URL_APLICATIVO,
        "x-timezone": "America/Sao_Paulo",
        "User-Agent": "CISC-Painel-Sensacao-Termica/1.0",
    }
    cliente = session or requests.Session()
    ultimo_erro: str | None = None
    try:
        for tentativa in range(1, max(1, tentativas) + 1):
            try:
                resposta = cliente.get(URL_API_ALERTAS, headers=headers, timeout=timeout)
                resposta.raise_for_status()
                resultado = normalizar_alertas_por_regiao(resposta.json(), agora=agora)
                print(
                    "[POA Clima] 17 regiões validadas; "
                    f"{resultado['total_alertas_vigentes']} alerta(s) com vigência futura/atual; "
                    f"{resultado['total_alertas_ativos_agora']} ativo(s) neste instante."
                )
                return resultado
            except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
                ultimo_erro = str(exc)
                print(f"[POA Clima] tentativa {tentativa}/{tentativas} falhou: {ultimo_erro}")
        return {
            "consultado": False,
            "estrutura_ok": False,
            "estado_publicacao": "nao_validado",
            "fonte": "POA Clima / Defesa Civil de Porto Alegre",
            "url": URL_POACLIMA,
            "url_api": URL_API_ALERTAS,
            "verificado_em": agora.isoformat(timespec="seconds"),
            "total_regioes": 0,
            "total_alertas_vigentes": 0,
            "total_alertas_ativos_agora": 0,
            "regioes": [],
            "erro": ultimo_erro or "Não foi possível consultar os alertas regionais.",
        }
    finally:
        if session is None:
            cliente.close()
