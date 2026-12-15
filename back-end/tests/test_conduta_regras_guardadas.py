"""Regras disparadas da sugestão guardada para a coluna "Pontos de atenção" da lista do médico (STC-1260).

A rota só lê o que está guardado: as particularidades da chamada ao ml-exams já são só as regras que dispararam.
As `chaves` saem no mesmo corte do modal (`conduta_sugerida._regras_disparadas`), para a lista e o modal contarem igual.
"""
from app.api.v1.conduta import regras_da_sugestao
from app.services.conduta import conduta_sugerida as cs


def test_chaves_no_mesmo_corte_do_modal():
    partes = [
        {"regra_id": 7, "origem": "empresa", "exame": "Triglicerídeos", "motivo": "acima de 350",
         "campos": ["triglic__valor", "triglic__ref_max"], "acoes": ["encaminhar"]},
        {"regra_id": 9, "origem": "protocolo", "exame": "ECG", "campos": ["ecg_achado_repolarizacao"]},
        {"regra_id": 11, "origem": "empresa", "exame": "Pressão arterial", "campos": ["ficha_pa_sistolica"]},
    ]
    regras = regras_da_sugestao({"particularidades": partes})
    assert [r["chaves"] for r in regras] == [["triglic"], ["ecg"], ["ficha_pa_sistolica"]]
    assert [r["chaves"] for r in regras] == [d["chaves"] for d in cs._regras_disparadas(partes, None)]
    assert regras[0] == {"regra_id": 7, "origem": "empresa", "exame": "Triglicerídeos", "chaves": ["triglic"]}


def test_sem_sugestao_guardada_ou_sem_particularidades():
    assert regras_da_sugestao(None) == []
    assert regras_da_sugestao({"particularidades": None}) == []
    assert regras_da_sugestao({"particularidades": ["lixo", {"exame": "X"}]}) == [
        {"regra_id": None, "origem": None, "exame": "X", "chaves": []}
    ]
