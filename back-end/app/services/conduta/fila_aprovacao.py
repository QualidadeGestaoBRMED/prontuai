"""Conduta sugerida calculada na aprovação da Checagem, numa fila com N documentos em paralelo.

Montar as features leva ~0,1 s; o que demora na primeira abertura da Conduta Médica é o POST /prever do ml-exams
(até ML_TIMEOUT). Aprovado o documento, ele entra nesta fila: as features e a resposta do modelo ficam guardadas em
`conduta_sugestoes`, e a abertura só remonta as features, acha a resposta pelo hash e responde sem chamar o modelo.

- `CONDUTA_FILA_PARALELO` (padrão 6): quantos documentos são calculados ao mesmo tempo. Cada um leva ~20 s, quase
  tudo na ficha pelo 4o mini (o ml-exams responde em ~2 s); com 3, um lote de 50 aprovados levava ~7 min (08/12/2026).
- `CONDUTA_NA_APROVACAO=false` desliga a fila e volta ao cálculo só na abertura.
- A fila é em memória, como o JobManager: um restart perde o que estava esperando. Sem prejuízo: esses documentos
  calculam na primeira abertura, como antes.
- Restart (deploy) perde a fila: no startup, `retomar` põe de volta os aprovados dos últimos CONDUTA_RETOMAR_DIAS
  (padrão 2; 0 desliga) que estão na Conduta Médica sem conduta calculada nem decisão, no máximo
  CONDUTA_RETOMAR_LIMITE (padrão 200), os mais recentes primeiro (10/12/2026). A janela é curta de propósito: o que o
  restart perde é o aprovado pouco antes dele. Na produção sem a conduta, 14 dias seriam 2.084 documentos de uma vez
  (192 com 3 dias), cada um uma chamada ao ml-exams e à ficha; o mais antigo calcula na abertura, como antes.
- O ml-exams sem resposta (timeout, erro) ou a ficha pelo 4o mini falhando não guardam o cálculo: a fila tenta de
  novo depois de CONDUTA_RETENTAR_S s (padrão 300), até CONDUTA_RETENTATIVAS vezes (padrão 2), em vez de deixar a
  chamada para a abertura do médico. Em 09/12 foram 27 timeouts de 20 s na staging (10/12/2026).
- Abrir um documento que ainda está na fila fura a fila: o cálculo dele começa na hora, e a fila pula o documento
  quando chegar nele. Se a fila já está calculando, a abertura espera terminar (até CONDUTA_ESPERA_ABERTURA s) em vez
  de chamar o modelo uma segunda vez. Antes, o último de um lote de 50 esperava 60 s e ainda calculava sozinho.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Optional

from app.core.database import user_db
from app.services.conduta import conduta_sugerida as cs
from app.services import faltantes_encontrados
from app.services.conduta import particularidades

logger = logging.getLogger(__name__)

CONDUTA_NA_APROVACAO = os.getenv("CONDUTA_NA_APROVACAO", "true").lower() == "true"
CONDUTA_FILA_PARALELO = max(1, int(os.getenv("CONDUTA_FILA_PARALELO", "6")))
CONDUTA_ESPERA_ABERTURA = float(os.getenv("CONDUTA_ESPERA_ABERTURA", "60"))
CONDUTA_RETOMAR_DIAS = int(os.getenv("CONDUTA_RETOMAR_DIAS", "2"))
CONDUTA_RETOMAR_LIMITE = int(os.getenv("CONDUTA_RETOMAR_LIMITE", "200"))
CONDUTA_RETENTAR_S = float(os.getenv("CONDUTA_RETENTAR_S", "300"))
CONDUTA_RETENTATIVAS = int(os.getenv("CONDUTA_RETENTATIVAS", "2"))


class Guardada:
    """As chamadas ao ml-exams do documento na tabela conduta_sugestoes."""

    def __init__(self, document_id: str):
        self.document_id = document_id

    def ler(self, features_hash):
        return user_db.ultima_conduta_sugestao(self.document_id, features_hash)

    def ler_calculo(self, entrada_hash):
        return user_db.obter_conduta_calculo(self.document_id, entrada_hash)

    def gravar_calculo(self, entrada_hash, sugestao_id, ficha_fonte):
        user_db.registrar_conduta_calculo(self.document_id, entrada_hash, sugestao_id, ficha_fonte)

    def gravar(self, features_hash, features, versao_modelo, resposta, status_http, erro, duracao_ms, request_id,
               **particularidades):
        return user_db.registrar_conduta_sugestao(self.document_id, features_hash, cs.VERSAO_FEATURES, versao_modelo,
                                                  features, resposta, status_http, erro, duracao_ms, request_id,
                                                  **particularidades)


def gravar_conduta_ml(document_id: str, out: dict[str, Any]) -> None:
    """Guarda a conduta que vale para o documento (documento_conduta_ml), para a Checagem mostrar "Liberado pelo ML"
    e decidir se o revisor pode aprovar sem encaminhar ao médico. Falhou: a Checagem segue sem a etiqueta, e o
    documento só tem o "Aprovar" que encaminha."""
    try:
        user_db.registrar_conduta_ml(
            document_id,
            (out.get("conduta_sugerida") or {}).get("situacao_aso"),
            out.get("motivo_sem_sugestao"),
            (out.get("acao_obrigatoria") or {}).get("acao"),
            out.get("sugestao_id"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Conduta do ML do documento {document_id} não gravada: {type(exc).__name__}")


def pedir_recalculo(document_id: str, de_outra_thread: bool = False) -> bool:
    """O revisor mudou algo que entra na conduta (aprovou, corrigiu um valor, deixou parecer): marca no banco que a
    conduta guardada ficou para trás, e a fila do médico espera o novo cálculo (11/12/2026), e põe o documento na
    fila. Com a mesma entrada, a fila só reaproveita o guardado e limpa a marca. `de_outra_thread`: chamada de rota
    síncrona, fora do loop da aplicação. Falhou a marca: segue enfileirando, como antes."""
    if not CONDUTA_NA_APROVACAO:
        return False
    try:
        user_db.pedir_recalculo_conduta(document_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Pedido de recálculo de {document_id} não marcado: {type(exc).__name__}")
    return fila.enfileirar_de_outra_thread(document_id) if de_outra_thread else fila.enfileirar(document_id)


def liberado_pelo_ml(conduta_ml: Optional[dict]) -> bool:
    """O ML liberou o documento: sugestão LIBERADO, sem regra que exija reter ou inapto. Só nesse caso vale a escolha
    do revisor de não encaminhar ao médico (STC-1286)."""
    return bool(conduta_ml) and conduta_ml.get("situacao_aso") == "LIBERADO" and not conduta_ml.get("acao_obrigatoria")


def sugerir_para_documento(document, regras: Optional[particularidades.Regras] = None,
                           qualquer_guardado: bool = False, so_guardado: bool = False) -> dict[str, Any]:
    """`cs.sugerir` com o que o documento tem; síncrono (leitura + HTTP). Mesmo caminho na fila e na abertura, para
    as duas montarem as mesmas features e a abertura achar a resposta guardada pelo hash."""
    payload = document.result_payload if isinstance(document.result_payload, dict) else {}
    # Faltante com o laudo no documento (valor lido ou parecer do revisor) não segura a conduta: é o mesmo exame que a
    # tela do médico mostra como encontrado (faltantes_encontrados).
    ausentes = faltantes_encontrados.ausentes(document.ocr_markdown or "", payload.get("tabela_comparacao") or [],
                                              _parecer(document.id))
    data = document.uploaded_at.date().isoformat() if getattr(document, "uploaded_at", None) else None
    # Nome e CPF já extraídos localmente reforçam a redação antes de a ficha ir ao 4o mini (pii_redaction).
    conhecidos = tuple(v for v in (getattr(document, "cpf", None), payload.get("patient_name"),
                                   getattr(document, "patient_name", None)) if v)
    return cs.sugerir(document.ocr_markdown or "", data, ausentes, document.exams_ocr or [],
                      document.exams_brnet or [], Guardada(document.id), conhecidos,
                      regras if regras is not None else regras_atuais(), layout_do_documento(document.id),
                      qualquer_guardado=qualquer_guardado, correcoes=correcoes_do_documento(document.id),
                      so_guardado=so_guardado)


def conduta_para_abertura(document, so_guardado: bool = False) -> dict[str, Any]:
    """A sugestão e as referências do cliente para a tela do médico, com as regras lidas uma vez. Vale o cálculo
    guardado do documento, qualquer que seja a versão (calculado uma vez); sem nenhum, calcula agora. As referências
    saem das features guardadas com o cálculo; sem elas (falha na leitura), do documento, como antes.
    `so_guardado` (prévia da lista): sem cálculo guardado, `guardado` False e nada é calculado."""
    regras = regras_atuais()
    out = sugerir_para_documento(document, regras, qualquer_guardado=True, so_guardado=so_guardado)
    if out.get("guardado") is False:
        return out
    features = out.pop("_features", None)
    if isinstance(features, dict):
        try:
            out["referencias_cliente"] = cs.referencias_das_features(
                features, (out.get("empresa") or {}).get("id"), regras)
        except Exception as exc:  # noqa: BLE001 — a tela segue só com a faixa do laudo
            logger.warning(f"[CONDUTA] Referências do cliente não calculadas: {type(exc).__name__}")
            out["referencias_cliente"] = None
    else:
        out["referencias_cliente"] = referencias_para_documento(document)
    return out


def correcoes_do_documento(document_id: str) -> dict[str, Any]:
    """Os valores corrigidos pelo revisor na Checagem, no lugar dos lidos. Falhou: segue com o valor lido."""
    try:
        return user_db.correcoes_normalidade(document_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Correções do revisor não lidas: {type(exc).__name__}")
        return {}


def layout_do_documento(document_id: str) -> Optional[dict]:
    """O layout do OCR, para o leucograma em tabela sair pela posição. Falhou ou não tem: segue só pelo texto."""
    try:
        return user_db.get_document_layout(document_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Layout do documento não lido: {type(exc).__name__}")
        return None


def _parecer(document_id: str):
    """O parecer do revisor, para o "faltante incorreto". Falhou: segue só com o valor lido."""
    try:
        return user_db.get_document_feedback(document_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Parecer do revisor não lido: {type(exc).__name__}")
        return None


def referencias_para_documento(document) -> Optional[dict[str, Any]]:
    """As regras da empresa do documento com a referência dela, para a tela do médico (cs.referencias_do_documento).
    Falhou: a tela segue só com a faixa do laudo."""
    try:
        data = document.uploaded_at.date().isoformat() if getattr(document, "uploaded_at", None) else None
        return cs.referencias_do_documento(document.ocr_markdown or "", data, document.exams_ocr or [],
                                           document.exams_brnet or [], regras_atuais(),
                                           layout_do_documento(document.id), correcoes_do_documento(document.id))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[CONDUTA] Referências do cliente não calculadas: {type(exc).__name__}")
        return None


def regras_atuais() -> Optional[particularidades.Regras]:
    """Protocolo BR MED (limites e fluxos da tela) e regras das empresas, lidos a cada documento: a mudança na tela
    vale na próxima sugestão. Se o banco não responde, segue sem particularidades (o ml-exams decide sozinho, com a
    trava interna dele quando a tiver)."""
    try:
        session = user_db._get_session()
        try:
            return particularidades.carregar(session)
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[CONDUTA] Regras de conduta não lidas, segue sem particularidades: {type(exc).__name__}")
        return None


class FilaConduta:
    def __init__(self, paralelo: int = CONDUTA_FILA_PARALELO):
        self.paralelo = paralelo
        self._fila: Optional[asyncio.Queue] = None
        self._pendentes: dict[str, asyncio.Event] = {}
        # Já sendo calculados, por um trabalhador da fila ou pela abertura que furou a fila.
        self._em_andamento: set[str] = set()
        # Pedidos de novo enquanto já calculavam: o cálculo em andamento leu o documento antes do que mudou (correção,
        # parecer), e o documento volta para a fila quando ele termina (11/12/2026).
        self._de_novo: set[str] = set()
        self._tarefas: list[asyncio.Task] = []
        self._avulsas: set[asyncio.Task] = set()
        # Tentativas já refeitas por documento (ml-exams ou ficha sem resposta).
        self._tentativas: dict[str, int] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        # Threads próprias para o cálculo (~20 s cada): no executor padrão do asyncio, que na staging tem 5 threads
        # (1 CPU), a fila cheia deixava a abertura da conduta e o dashboard esperando thread livre (10/12/2026).
        # Duas a mais que o paralelo para a abertura que fura a fila não esperar um trabalhador terminar.
        self._executor: Optional[ThreadPoolExecutor] = None

    def iniciar(self) -> None:
        """Chamado no startup: a fila e os eventos nascem no loop da aplicação (primitivas do asyncio ficam presas
        ao loop em que foram criadas; ver o lock do JobManager)."""
        if self._fila is not None:
            return
        self._fila = asyncio.Queue()
        self._loop = asyncio.get_running_loop()
        self._executor = ThreadPoolExecutor(max_workers=self.paralelo + 2, thread_name_prefix="conduta-fila")
        self._tarefas = [asyncio.create_task(self._trabalhar(i)) for i in range(self.paralelo)]
        logger.info(f"[CONDUTA] Fila da aprovação iniciada: {self.paralelo} documento(s) em paralelo")

    async def parar(self) -> None:
        for t in (*self._tarefas, *self._avulsas):
            t.cancel()
        await asyncio.gather(*self._tarefas, *self._avulsas, return_exceptions=True)
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
        self._tarefas, self._fila = [], None
        self._avulsas.clear()
        self._pendentes.clear()
        self._em_andamento.clear()
        self._de_novo.clear()
        self._tentativas.clear()

    def pendente(self, document_id: str) -> bool:
        """O documento espera a vez ou está sendo calculado: a conduta guardada dele pode mudar."""
        return document_id in self._pendentes or document_id in self._em_andamento

    def enfileirar(self, document_id: str) -> bool:
        """True se entrou (ou vai entrar de novo quando o cálculo em andamento terminar); False se a fila está
        desligada ou o documento já espera a vez nela."""
        if self._fila is None:
            return False
        if document_id in self._em_andamento:
            self._de_novo.add(document_id)
            return True
        if document_id in self._pendentes:
            return False
        self._pendentes[document_id] = asyncio.Event()
        self._fila.put_nowait(document_id)
        logger.info(f"[CONDUTA] Documento {document_id} na fila da conduta ({self._fila.qsize()} esperando)")
        return True

    async def retomar(self, dias: int = CONDUTA_RETOMAR_DIAS, limite: int = CONDUTA_RETOMAR_LIMITE) -> int:
        """Startup: põe de volta na fila os aprovados sem conduta calculada nem decisão (o restart perdeu a fila).
        Quantos entraram."""
        if dias <= 0 or limite <= 0:
            return 0
        try:
            # Com o ML logo após o envio, entram também os que esperam a Checagem (ver v1_brmed.CONDUTA_NO_ENVIO).
            com_checagem = os.getenv("CONDUTA_NO_ENVIO", "false").lower() == "true"
            ids = await asyncio.to_thread(user_db.aprovados_sem_conduta, datetime.utcnow() - timedelta(days=dias),
                                          limite, com_checagem)
        except Exception as exc:  # noqa: BLE001 — sem a lista, esses documentos calculam na abertura
            logger.warning(f"[CONDUTA] Aprovados sem conduta não lidos: {type(exc).__name__}")
            return 0
        entraram = sum(self.enfileirar(i) for i in ids)
        if ids:
            logger.info(f"[CONDUTA] Fila retomada no startup: {entraram} aprovado(s) sem conduta dos últimos {dias} dias")
        return entraram

    def retomar_em_segundo_plano(self) -> None:
        """`retomar` sem segurar o startup; a tarefa fica guardada até terminar (e é cancelada no `parar`)."""
        tarefa = asyncio.create_task(self.retomar())
        self._avulsas.add(tarefa)
        tarefa.add_done_callback(self._avulsas.discard)

    def _tentar_de_novo(self, document_id: str, motivo: str) -> None:
        """O cálculo não ficou guardado (ml-exams ou ficha sem resposta): volta para a fila depois de um tempo."""
        feitas = self._tentativas.get(document_id, 0)
        if feitas >= CONDUTA_RETENTATIVAS:
            self._tentativas.pop(document_id, None)
            logger.warning(f"[CONDUTA] Documento {document_id}: {motivo}, sem mais tentativas na fila")
            return
        self._tentativas[document_id] = feitas + 1

        async def depois():
            await asyncio.sleep(CONDUTA_RETENTAR_S)
            self.enfileirar(document_id)

        tarefa = asyncio.create_task(depois())
        self._avulsas.add(tarefa)
        tarefa.add_done_callback(self._avulsas.discard)
        logger.info(f"[CONDUTA] Documento {document_id}: {motivo}; tentativa {feitas + 1} de {CONDUTA_RETENTATIVAS} "
                    f"em {CONDUTA_RETENTAR_S:.0f} s")

    def enfileirar_de_outra_thread(self, document_id: str) -> bool:
        """`enfileirar` chamado fora do loop da aplicação, como o job de envio, que roda em thread e loop próprios
        (`v1_brmed._run_background_job_in_thread`): a fila e os eventos são do loop da aplicação e só podem ser
        mexidos nele. False se a fila está desligada."""
        if self._fila is None or self._loop is None or self._loop.is_closed():
            return False
        self._loop.call_soon_threadsafe(self.enfileirar, document_id)
        return True

    async def aguardar(self, document_id: str, timeout: float = CONDUTA_ESPERA_ABERTURA) -> None:
        """Se o documento está na fila, espera ele sair dela. Ainda esperando a vez, ele fura a fila: o médico abriu e
        não deve esperar os outros aprovados. Passado o tempo, segue: a abertura calcula sozinha."""
        evento = self._pendentes.get(document_id)
        if evento is None:
            return
        if document_id not in self._em_andamento:
            self._em_andamento.add(document_id)
            tarefa = asyncio.create_task(self._calcular(document_id, "Abertura"))
            self._avulsas.add(tarefa)
            tarefa.add_done_callback(self._avulsas.discard)
            logger.info(f"[CONDUTA] Abertura de {document_id}: furou a fila ({self._fila.qsize() if self._fila else 0} "
                        f"esperando)")
        try:
            await asyncio.wait_for(evento.wait(), timeout)
        except asyncio.TimeoutError:
            logger.warning(f"[CONDUTA] Abertura de {document_id} não esperou a fila além de {timeout:.0f} s")

    async def _trabalhar(self, n: int) -> None:
        assert self._fila is not None
        while True:
            document_id = await self._fila.get()
            try:
                # Já calculado ou sendo calculado pela abertura que furou a fila: pula.
                if document_id not in self._pendentes or document_id in self._em_andamento:
                    continue
                self._em_andamento.add(document_id)
                await self._calcular(document_id, f"Fila {n}")
            finally:
                self._fila.task_done()

    async def _na_thread(self, funcao, *args):
        """`asyncio.to_thread` nas threads da fila (com o contexto, como ele), não no executor padrão."""
        if self._executor is None:
            return await asyncio.to_thread(funcao, *args)
        contexto = contextvars.copy_context()
        return await asyncio.get_running_loop().run_in_executor(
            self._executor, functools.partial(contexto.run, funcao, *args))

    async def _calcular(self, document_id: str, quem: str) -> None:
        try:
            document = await self._na_thread(user_db.get_document_by_id, document_id)
            if document is None:
                return
            out = await self._na_thread(sugerir_para_documento, document)
            situacao = (out.get("conduta_sugerida") or {}).get("situacao_aso")
            logger.info(f"[CONDUTA] {quem}: documento {document_id} → "
                        f"{situacao or out.get('motivo_sem_sugestao')} (sugestao_id={out.get('sugestao_id')})")
            if out.get("erro_modelo"):
                self._tentar_de_novo(document_id, f"ml-exams sem resposta ({out['erro_modelo']})")
            elif out.get("ficha_llm_falhou"):
                self._tentar_de_novo(document_id, "ficha pelo 4o mini falhou")
            else:
                self._tentativas.pop(document_id, None)
                await self._na_thread(gravar_conduta_ml, document_id, out)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — um documento ruim não para a fila
            logger.warning(f"[CONDUTA] {quem}: falha no documento {document_id}: {type(exc).__name__}")
        finally:
            self._em_andamento.discard(document_id)
            evento = self._pendentes.pop(document_id, None)
            if evento is not None:
                evento.set()
            if document_id in self._de_novo:
                self._de_novo.discard(document_id)
                self.enfileirar(document_id)


fila = FilaConduta()
