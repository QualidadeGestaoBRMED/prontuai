"""Tela do médico só com o aprovado COM alteração (04/12/2026) — `app/services/conduta/alteracao.py`.

Alteração = valor de laboratório fora da faixa do laudo ou exame qualitativo com conclusão alterada. Sem leitura
não é alteração. Documento sem cálculo guardado continua aparecendo (na dúvida, aparece).

    PYTHONPATH=back-end pytest back-end/tests/test_alteracao_medico.py -q --noconftest
"""
from datetime import datetime

from app.services.conduta import alteracao as alt
from tests.test_fila_medico import _doc
from tests.test_filtro_data_envio import BancoFalso, carregar


def _param(nome, situacao):
    return {"nome": nome, "situacao": situacao, "valor": 1.0}


def test_laboratorio_so_conta_fora_da_faixa():
    itens = [
        {"exame": "GLICEMIA DE JEJUM", "parametros": [_param("Glicemia", "acima")]},
        {"exame": "HEMOGRAMA", "parametros": [_param("Hemoglobina", "normal"), _param("Plaquetas", "abaixo")]},
        {"exame": "VDRL", "parametros": [_param("VDRL", "alterado")]},
        # Sem resultado ou sem referência não é alteração: não se sabe.
        {"exame": "CREATININA", "parametros": [_param("Creatinina", "sem_resultado"), _param("Ureia", "sem_referencia")]},
    ]
    assert alt.alteracoes_do_laboratorio(itens) == [
        "GLICEMIA DE JEJUM: Glicemia acima da faixa",
        "HEMOGRAMA: Plaquetas abaixo da faixa",
        "VDRL: VDRL alterado",
    ]


def test_qualitativo_so_conta_conclusao_alterada():
    linha = {
        "audiometria__conclusao": "alterado",
        "ecg__conclusao": "normal",
        "espirometria__conclusao": "sem_laudo",
        "rx_torax__oit": "ilegivel",
        "teste_ergometrico__conclusao": "isquemia",
        "avaliacao_psicologica__resultado": "favoravel",
        "avaliacao_odontologica__resultado": "inapto",
        "senso_cromatico__conclusao": "nao_informado",
    }
    assert alt.alteracoes_qualitativas(linha) == [
        "Audiometria: alterado",
        "Teste ergométrico: isquemia",
        "Avaliação odontológica: inapto",
    ]


def test_documento_sem_leitura_nao_tem_alteracao():
    assert alt.alteracoes("", []) == []


def test_sem_expedicao_em_aberto_le_o_laboratorio_pelos_exames_do_pdf():
    # Sem Comparação Detalhada (expedição já fechada), a glicemia alta no laudo ainda é alteração:
    # sem isso, o documento não chegava ao médico.
    from tests.test_normalidade_exames import LAUDO
    lista = alt.alteracoes(LAUDO, [], ["GLICEMIA DE JEJUM", "HEMOGRAMA"])
    assert "GLICEMIA DE JEJUM: Glicose em jejum acima da faixa" in lista
    assert "HEMOGRAMA: Hemoglobina abaixo da faixa" in lista


def test_envio_de_clinica_sem_expedicao_nao_le_o_laboratorio_pelo_pdf():
    # Só o envio do médico lê pelos exames do PDF quando falta o BRNET (15/12/2026).
    from tests.test_normalidade_exames import LAUDO
    lista = alt.alteracoes(LAUDO, [], ["GLICEMIA DE JEJUM", "HEMOGRAMA"], pelo_pdf=False)
    assert not any(a.startswith(("GLICEMIA", "HEMOGRAMA")) for a in lista)


def test_com_brnet_so_le_os_exames_da_comparacao():
    from tests.test_normalidade_exames import LAUDO
    tabela = [{"exame": "HEMOGRAMA", "status": "encontrado"}]
    lista = alt.alteracoes(LAUDO, tabela, ["GLICEMIA DE JEJUM", "HEMOGRAMA"])
    assert not any(a.startswith("GLICEMIA") for a in lista)
    assert "HEMOGRAMA: Hemoglobina abaixo da faixa" in lista


class BancoComAlteracao(BancoFalso):
    def __init__(self, sem_alteracao):
        super().__init__()
        self.sem_alteracao = set(sem_alteracao)

    def documentos_sem_alteracao(self, ids):
        return self.sem_alteracao & set(ids)


def test_fila_em_memoria_tira_so_o_calculado_sem_alteracao(monkeypatch):
    mod = carregar(monkeypatch, BancoComAlteracao({"normal"}))
    docs = [
        _doc("alterado", "validated", "rev@x", datetime(2026, 12, 4, 12)),
        _doc("normal", "validated", "rev@x", datetime(2026, 12, 4, 13)),
        _doc("nao_calculado", "validated", "rev@x", datetime(2026, 12, 4, 14)),
    ]
    pagina = mod._in_memory_paged_documents(
        docs, page=1, page_size=10, queue=mod.DocumentQueue.MEDICO, status_filter=None, search=None,
        sort_by="reviewed_at", sort_dir="desc",
    )
    assert [d.id for d in pagina["items"]] == ["nao_calculado", "alterado"]


def test_outras_filas_nao_perdem_o_sem_alteracao(monkeypatch):
    mod = carregar(monkeypatch, BancoComAlteracao({"normal"}))
    docs = [_doc("normal", "validated", "rev@x", datetime(2026, 12, 4, 13))]
    pagina = mod._in_memory_paged_documents(
        docs, page=1, page_size=10, queue=mod.DocumentQueue.CHECAGEM, status_filter=None, search=None,
        sort_by="reviewed_at", sort_dir="desc",
    )
    assert [d.id for d in pagina["items"]] == ["normal"]
