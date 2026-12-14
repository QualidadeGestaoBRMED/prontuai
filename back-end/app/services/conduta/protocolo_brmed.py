"""
Ajustes do protocolo BR MED na conduta sugerida (STC-1240, migration 022).

O protocolo "Empresas com coordenação BR MED" (Critérios de avaliação médica, versão 08/01/2026) é a trava do
liberar: se o modelo liberaria e algum fluxo do protocolo não libera, o caso vai para revisão médica. O protocolo
nunca encaminha nem libera sozinho. Desde o contrato v2 (STC-1246) quem o avalia é o ProntuAI
(`protocolo_brmed_fluxos.py`, com os limites e fluxos daqui, lidos por `particularidades.carregar`), e o ml-exams
recebe só os achados que não liberam.

O que a coordenação médica ajusta pela tela Administração › Regras de conduta fica aqui:
- quais fluxos travam (`conduta_protocolo_fluxos.ligado`);
- os limites numéricos (`conduta_protocolo_parametros.valor`), com o padrão do protocolo ao lado.

`ajustes_para_o_modelo` monta o campo `protocolo` do contrato v1 (só o que difere do padrão). A conduta não o
manda mais (v2: `particularidades` e `protocolo` juntos dão 422); fica para quem precisar do resumo dos ajustes.

O padrão daqui (carga `migrations/022_protocolo_brmed.json`) é o `PARAMETROS_PADRAO` do ml-exams: mude os dois juntos.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db.models import CondutaProtocoloFluxoModel, CondutaProtocoloParametroModel
from app.services.conduta.regras_empresa import Autor, NaoEncontrada, RegraInvalida, _iso, _registrar

logger = logging.getLogger(__name__)

SEMENTE = Path(__file__).resolve().parents[3] / "migrations" / "022_protocolo_brmed.json"

# Empresa do histórico (conduta_regras_historico.empresa_id) para tudo o que é do protocolo.
EMPRESA_HISTORICO = "brmed"

# Limites que precisam ficar em ordem (o primeiro estritamente abaixo do segundo); fora dela os fluxos do ml-exams
# deixam faixas vazias ou sobrepostas.
ORDEM = (
    ("gli.normal_abaixo", "gli.sem_ac_encaminhar_abaixo"),
    ("gli.normal_abaixo", "gli.ac_encaminhar_ate"),
    ("gli.ac_encaminhar_ate", "gli.ac_pendencia_acima"),
    ("hba1c.normal_abaixo", "hba1c.controlado_abaixo"),
    ("hba1c.normal_abaixo", "hba1c.sem_ac_encaminhar_abaixo"),
    ("pa.normal_sistolica", "pa.ac_sistolica"),
    ("pa.ac_sistolica", "pa.grave_sistolica"),
    ("pa.normal_diastolica", "pa.ac_diastolica"),
    ("pa.ac_diastolica", "pa.grave_diastolica"),
    ("plq.minimo_geral", "plq.minimo_atividade_critica"),
    ("av.limite_melhor_olho_conducao", "av.limite_pior_olho"),
    ("imc.peso_avaliar", "imc.peso_inapto"),
    ("imc.imc_avaliar", "imc.imc_inapto"),
)
# Na condução o melhor olho pode ter o mesmo limite do pior: ali a ordem aceita igual.
_ACEITA_IGUAL = {("av.limite_melhor_olho_conducao", "av.limite_pior_olho")}


# ---------------------------------------------------------------------------
# Serialização
# ---------------------------------------------------------------------------

def parametro_dict(m: CondutaProtocoloParametroModel) -> dict:
    return {
        "chave": m.chave, "fluxo_id": m.fluxo_id, "ordem": m.ordem, "rotulo": m.rotulo, "unidade": m.unidade,
        "valor": m.valor, "padrao": m.padrao, "minimo": m.minimo, "maximo": m.maximo,
        "ajustado": not math.isclose(m.valor, m.padrao),
        "atualizado_em": _iso(m.atualizado_em), "atualizado_por_email": m.atualizado_por_email,
    }


def fluxo_dict(m: CondutaProtocoloFluxoModel, parametros: Optional[list[dict]] = None) -> dict:
    return {
        "id": m.id, "nome": m.nome, "descricao": m.descricao, "ordem": m.ordem, "ligado": m.ligado,
        "atualizado_em": _iso(m.atualizado_em), "atualizado_por_email": m.atualizado_por_email,
        "parametros": parametros or [],
    }


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------

def listar(session: Session) -> dict:
    """Fluxos na ordem do protocolo, cada um com os seus limites."""
    parametros: dict[str, list[dict]] = {}
    for p in session.query(CondutaProtocoloParametroModel).order_by(
        CondutaProtocoloParametroModel.fluxo_id, CondutaProtocoloParametroModel.ordem,
    ):
        parametros.setdefault(p.fluxo_id, []).append(parametro_dict(p))
    fluxos = session.query(CondutaProtocoloFluxoModel).order_by(CondutaProtocoloFluxoModel.ordem).all()
    return {"fluxos": [fluxo_dict(f, parametros.get(f.id)) for f in fluxos]}


def ajustes_para_o_modelo(session: Session) -> Optional[dict]:
    """O campo `protocolo` do POST /prever: só os limites fora do padrão e os fluxos desligados. None sem ajuste
    nenhum, para a requisição (e o hash da resposta guardada) ficar igual à de antes."""
    parametros = {
        p.chave: p.valor for p in session.query(CondutaProtocoloParametroModel)
        if not math.isclose(p.valor, p.padrao)
    }
    desligados = sorted(
        f.id for f in session.query(CondutaProtocoloFluxoModel).filter(CondutaProtocoloFluxoModel.ligado.is_(False))
    )
    if not parametros and not desligados:
        return None
    return {"parametros": dict(sorted(parametros.items())), "fluxos_desligados": desligados}


# ---------------------------------------------------------------------------
# Edição
# ---------------------------------------------------------------------------

def _numero(valor: Any) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise RegraInvalida("O valor precisa ser um número")
    numero = float(valor)
    if not math.isfinite(numero):
        raise RegraInvalida("O valor precisa ser um número")
    return numero


def _texto_numero(valor: float) -> str:
    return f"{valor:g}".replace(".", ",")


def _validar_valor(session: Session, parametro: CondutaProtocoloParametroModel, valor: float) -> None:
    if not parametro.minimo <= valor <= parametro.maximo:
        raise RegraInvalida(
            f"{parametro.rotulo}: use um valor entre {_texto_numero(parametro.minimo)} e "
            f"{_texto_numero(parametro.maximo)}"
        )
    valores = {p.chave: p for p in session.query(CondutaProtocoloParametroModel)}
    novo = {chave: p.valor for chave, p in valores.items()}
    novo[parametro.chave] = valor
    for menor, maior in ORDEM:
        if parametro.chave not in (menor, maior) or menor not in novo or maior not in novo:
            continue
        ok = novo[menor] <= novo[maior] if (menor, maior) in _ACEITA_IGUAL else novo[menor] < novo[maior]
        if not ok:
            raise RegraInvalida(
                f"\"{valores[menor].rotulo}\" ({_texto_numero(novo[menor])}) precisa ficar abaixo de "
                f"\"{valores[maior].rotulo}\" ({_texto_numero(novo[maior])})"
            )


def _parametro(session: Session, chave: str) -> CondutaProtocoloParametroModel:
    parametro = session.get(CondutaProtocoloParametroModel, chave)
    if parametro is None:
        raise NaoEncontrada(f"Limite do protocolo não encontrado: {chave}")
    return parametro


def editar_parametro(session: Session, chave: str, valor: Any, autor: Autor) -> dict:
    parametro = _parametro(session, chave)
    numero = _numero(valor)
    _validar_valor(session, parametro, numero)
    antes = {"valor": parametro.valor}
    if math.isclose(parametro.valor, numero):
        return parametro_dict(parametro)
    agora = datetime.utcnow()
    parametro.valor = numero
    parametro.atualizado_em = agora
    parametro.atualizado_por_email = autor.email
    _registrar(session, "protocolo_parametro", chave, EMPRESA_HISTORICO, "editar", antes, {"valor": numero}, autor,
               agora)
    session.commit()
    return parametro_dict(parametro)


def restaurar_padrao(session: Session, chave: str, autor: Autor) -> dict:
    return editar_parametro(session, chave, _parametro(session, chave).padrao, autor)


def definir_fluxo_ligado(session: Session, fluxo_id: str, ligado: bool, autor: Autor) -> dict:
    fluxo = session.get(CondutaProtocoloFluxoModel, fluxo_id)
    if fluxo is None:
        raise NaoEncontrada(f"Fluxo do protocolo não encontrado: {fluxo_id}")
    if fluxo.ligado == ligado:
        return fluxo_dict(fluxo)
    agora = datetime.utcnow()
    antes = {"ligado": fluxo.ligado}
    fluxo.ligado = ligado
    fluxo.atualizado_em = agora
    fluxo.atualizado_por_email = autor.email
    _registrar(session, "protocolo_fluxo", fluxo_id, EMPRESA_HISTORICO, "reativar" if ligado else "desativar",
               antes, {"ligado": ligado}, autor, agora)
    session.commit()
    return fluxo_dict(fluxo)


# ---------------------------------------------------------------------------
# Carga inicial (chamada por app.core.migrations depois da 022)
# ---------------------------------------------------------------------------

def ler_semente(caminho: Path = SEMENTE) -> dict:
    with open(caminho, encoding="utf-8") as arquivo:
        return json.load(arquivo)


def validar_semente(semente: dict) -> None:
    fluxos = {f["id"] for f in semente["fluxos"]}
    padroes = {}
    for p in semente["parametros"]:
        if p["fluxo_id"] not in fluxos:
            raise RegraInvalida(f"Limite de fluxo desconhecido: {p['chave']}")
        if not p["minimo"] <= p["padrao"] <= p["maximo"]:
            raise RegraInvalida(f"Padrão fora da faixa aceita: {p['chave']}")
        padroes[p["chave"]] = p["padrao"]
    for menor, maior in ORDEM:
        if menor not in padroes or maior not in padroes:
            raise RegraInvalida(f"Ordem com limite que não está na carga: {menor} / {maior}")
        if padroes[menor] > padroes[maior] or ((menor, maior) not in _ACEITA_IGUAL and padroes[menor] == padroes[maior]):
            raise RegraInvalida(f"Padrões fora de ordem: {menor} / {maior}")


def semear_se_vazio(session: Session, semente: Optional[dict] = None, autor: str = "migracao_022") -> int:
    """Grava os fluxos e limites do protocolo quando não há nenhum fluxo. Devolve quantos limites gravou."""
    if session.query(func.count(CondutaProtocoloFluxoModel.id)).scalar():
        return 0
    semente = semente or ler_semente()
    validar_semente(semente)
    agora = datetime.utcnow()
    for f in semente["fluxos"]:
        session.add(CondutaProtocoloFluxoModel(
            id=f["id"], nome=f["nome"], descricao=f.get("descricao"), ordem=f["ordem"], ligado=True,
            atualizado_em=agora, atualizado_por_email=autor,
        ))
    session.flush()
    for p in semente["parametros"]:
        session.add(CondutaProtocoloParametroModel(
            chave=p["chave"], fluxo_id=p["fluxo_id"], ordem=p["ordem"], rotulo=p["rotulo"], unidade=p.get("unidade"),
            valor=p["padrao"], padrao=p["padrao"], minimo=p["minimo"], maximo=p["maximo"],
            atualizado_em=agora, atualizado_por_email=autor,
        ))
    _registrar(
        session, "protocolo", EMPRESA_HISTORICO, EMPRESA_HISTORICO, "carga", None,
        {"origem": semente.get("origem"), "fluxos": len(semente["fluxos"]), "parametros": len(semente["parametros"])},
        Autor(id=None, email=autor, nome=None), agora,
    )
    session.commit()
    logger.info(
        "[REGRAS_CONDUTA] Protocolo BR MED gravado: %d fluxos, %d limites",
        len(semente["fluxos"]), len(semente["parametros"]),
    )
    return len(semente["parametros"])
