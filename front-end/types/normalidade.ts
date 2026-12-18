/**
 * Normalidade e alteração de exames. Espelho de back-end/app/models/normalidade.py.
 */

import { Localizacao } from "@/types/localizacao"

export type SituacaoParametro = "normal" | "acima" | "abaixo" | "alterado" | "sem_resultado" | "sem_referencia" | "depende_sexo"

/** Valor de um parâmetro (glicose, hemoglobina...) lido no laudo do documento. */
export type ParametroLido = {
  chave: string
  nome: string
  unidade: string
  valor: number | null
  /** Como saiu no laudo ("8,9", "148.000", "Reagente 1/4"). */
  valor_texto: string | null
  /** Corrigido pelo revisor na Checagem: o que o ProntuAI tinha lido. null = valor do laudo. */
  valor_lido?: string | null
  /** Ajustado para normal pelo revisor na Checagem: a situação pela faixa antes do ajuste ("acima"). null = sem ajuste. */
  situacao_lida?: SituacaoParametro | null
  /** Faixa impressa no laudo, já formatada ("70 a 99 mg/dL"), ou "faixa não identificada no laudo". */
  referencia: string
  situacao: SituacaoParametro
  /** Onde o valor está no PDF (valor e nome do parâmetro). Sem layout do OCR, null. */
  localizacao?: Localizacao | null
  /**
   * Só nos laudos que não são de laboratório (audiometria, ECG, RX...): a linha de baixo no lugar da referência
   * ("ritmo sinusal; FC 72 bpm", "Laudo não encontrado no PDF").
   */
  detalhe?: string | null
}

export type NormalidadeItem = {
  /** Mesmo texto do `exame` da tabela de comparação. */
  exame: string
  parametros: ParametroLido[]
}

/**
 * De onde vêm os exames lidos: da Comparação Detalhada (exames do BR NET) ou,
 * quando a consulta ao BR NET não trouxe exames (expedição já fechada, pedido não
 * encontrado), dos exames achados no próprio PDF.
 */
export type OrigemNormalidade = "brnet" | "documento"

/**
 * Exame dado como faltante na Comparação, mas com o laudo no documento: algum
 * valor lido (`valor_lido`) ou o revisor marcou "faltante incorreto" (`revisor`).
 * O médico o vê como encontrado e ele não segura a conduta; a Checagem não muda.
 */
export type FaltanteEncontrado = {
  exame: string
  motivo: "valor_lido" | "revisor"
  parametros: ParametroLido[]
}

export type NormalidadeDocumento = {
  habilitada: boolean
  itens: NormalidadeItem[]
  origem?: OrigemNormalidade
  /** Ausente em back-end anterior a 09/12/2026. */
  faltantes_encontrados?: FaltanteEncontrado[]
  /** Conclusão dos laudos que não são de laboratório, à parte de `itens` (18/12/2026). Ausente em back-end anterior. */
  laudos?: NormalidadeItem[]
}
