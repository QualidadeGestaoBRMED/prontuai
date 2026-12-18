"""
Normalidade e alteração de exames: parâmetros lidos e leitura por documento.

A faixa de cada valor é a impressa pelo laboratório no laudo
(`app/services/normalidade_exames.py`). A tabela `faixas_normalidade` não é mais
consultada; continua no banco porque remover coluna ou tabela não é reversível.
"""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel

from app.models.localizacao import Localizacao

SituacaoParametro = Literal["normal", "acima", "abaixo", "alterado", "sem_resultado", "sem_referencia", "depende_sexo"]


class AjusteFaixa(BaseModel):
    """Linha da `faixas_normalidade`: o ajuste gravado de um parâmetro."""
    parametro: str
    minimo: Optional[float] = None
    maximo: Optional[float] = None
    atualizado_por_email: Optional[str] = None
    atualizado_por_nome: Optional[str] = None
    atualizado_em: datetime


class ParametroLeitura(BaseModel):
    """Um parâmetro como a tela de Normalidade mostra: o que o ProntuAI lê."""
    parametro: str
    nome: str
    unidade: str
    qualitativo: bool
    # Só nos qualitativos ("Não reagente").
    normal_texto: Optional[str] = None


class ParametroLido(BaseModel):
    chave: str
    nome: str
    unidade: str
    valor: Optional[float] = None
    # Como saiu no laudo ("8,9", "148.000", "Reagente 1/4").
    valor_texto: Optional[str] = None
    # Corrigido pelo revisor na Checagem: o que o ProntuAI tinha lido. None = valor do laudo.
    valor_lido: Optional[str] = None
    # Ajustado para normal pelo revisor na Checagem: a situação pela faixa antes do ajuste ("acima"). None = sem ajuste.
    situacao_lida: Optional[SituacaoParametro] = None
    referencia: str
    situacao: SituacaoParametro
    # Onde o valor está no PDF (página e caixas do valor e do nome). None sem
    # valor lido ou em documento sem layout do OCR.
    localizacao: Optional[Localizacao] = None
    # Laudo que não é de laboratório (`resultado_laudos`): o que a linha de baixo da célula mostra no lugar da
    # referência ("FC 72 bpm; PR 160 ms", "Laudo não encontrado no PDF"). None no laboratório.
    detalhe: Optional[str] = None


class NormalidadeItem(BaseModel):
    """Um exame da Comparação Detalhada e os valores lidos dos seus parâmetros."""
    exame: str
    parametros: List[ParametroLido]


# De onde vêm os exames lidos: da Comparação Detalhada (exames do BRNET) ou, sem
# ela, dos exames que o OCR achou no próprio PDF.
OrigemNormalidade = Literal["brnet", "documento"]


class FaltanteEncontrado(BaseModel):
    """Exame dado como faltante na Comparação, mas com o laudo no documento (`faltantes_encontrados`): o médico o vê
    como encontrado e ele não segura a conduta. A Checagem não muda."""
    exame: str
    # valor_lido: algum parâmetro tem valor lido no laudo; revisor: o revisor marcou "faltante incorreto".
    motivo: Literal["valor_lido", "revisor"]
    parametros: List[ParametroLido] = []


class CorrecaoValor(BaseModel):
    """Correção do revisor na Checagem. Só os campos enviados mudam: `valor` (null volta ao lido) e `situacao`
    ("normal" ajusta o alterado lido; null desfaz o ajuste)."""
    parametro: str
    valor: Optional[float] = None
    situacao: Optional[Literal["normal"]] = None


class NormalidadeDocumento(BaseModel):
    habilitada: bool
    itens: List[NormalidadeItem] = []
    origem: OrigemNormalidade = "brnet"
    faltantes_encontrados: List[FaltanteEncontrado] = []
    # Conclusão dos laudos que não são de laboratório (audiometria, ECG, RX...), à parte de `itens` para a tela do
    # médico e a fila da conduta seguirem só com o laboratório (18/12/2026).
    laudos: List[NormalidadeItem] = []
