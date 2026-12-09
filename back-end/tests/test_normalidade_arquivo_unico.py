"""O leitor de laboratório é um arquivo só, idêntico nos três lugares onde roda (09/12/2026).

A checagem e a tela do médico (app/services/normalidade_exames.py), as features da conduta
(app/services/conduta/leitores/normalidade_exames.py) e o extrator da tabela de treino do ml-exams
(pipeline/features/normalidade_exames.py, fora deste repositório) se separaram em três linhagens entre 23/10 e 09/12:
cada uma lia o que as outras perdiam, e a conduta recebia features diferentes das que treinaram o modelo.
Mudou o leitor: mude o arquivo inteiro nos três lugares.
"""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1] / "app" / "services"


def test_as_duas_copias_do_back_end_sao_identicas():
    tela = (RAIZ / "normalidade_exames.py").read_bytes()
    conduta = (RAIZ / "conduta" / "leitores" / "normalidade_exames.py").read_bytes()
    assert tela == conduta, "normalidade_exames.py: copie o arquivo inteiro para as duas pastas (e para o extrator de treino)"
