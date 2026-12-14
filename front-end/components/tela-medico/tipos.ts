/**
 * Contrato da análise de normalidade e conduta sugerida, como descrito no doc
 * "ProntuAI — API de Normalidade e Conduta Sugerida" (rev. 421). A API ainda
 * não existe: por enquanto a tela monta a `Analise` a partir do documento
 * aprovado e da leitura de normalidade que já existem (`documento-medico.ts`).
 * Os campos marcados "fora do doc" são dessa montagem.
 */

import type { Localizacao } from "@/types/localizacao"
import type { ParametroLido } from "@/types/normalidade"

export type SituacaoAso = "LIBERADO" | "LIBERADO_COM_ENCAMINHAMENTO" | "RETIDO" | "INAPTO"

export type TipoExame =
  | "ADMISSIONAL"
  | "PERIODICO"
  | "RETORNO_AO_TRABALHO"
  | "MUDANCA_DE_RISCO"
  | "DEMISSIONAL"

export type MotivoSemSugestao =
  | "CONFIANCA_BAIXA"
  | "FORA_DO_PROTOCOLO"
  | "FALHA_NA_LEITURA"
  | "PEDIDO_DIVERGENTE"
  | "APTO_COM_RESTRICAO"

export type Classificacao = "normal" | "alterado" | "inconclusivo"

export interface CampoFicha {
  campo: string
  /** "sim", "nao", "nao_informado" ou já em texto ("120x59 mmHg", "3x ou mais por semana"). */
  valor: string
}

/** Trabalhador e ficha médica como a conduta lê do documento (conduta_sugerida.contexto_do_trabalhador). */
export interface ContextoTrabalhador {
  funcao: string | null
  tipo_exame: string | null
  atividades_criticas: string[]
  riscos: string[]
  ficha_medica: CampoFicha[]
}

export interface ContextoAnalise {
  /** null enquanto o ProntuAI não recebe a empresa (fora do doc). */
  empresa: string | null
  /** O BRNET manda texto livre ("PERIÓDICO SEMESTRAL"), não só os do doc. */
  tipo_exame: TipoExame | string | null
  /** null enquanto o ProntuAI não recebe a função (fora do doc). */
  funcao: string | null
  riscos: string[]
  atividades_criticas: string[]
  particularidades: string[]
  ficha_medica: CampoFicha[]
}

export interface ExamePrevisto {
  exame_id: string
  exame: string
  encontrado: boolean
  /**
   * Faltante na Comparação, mas com o laudo no documento: valor lido no laudo ou
   * "faltante incorreto" no parecer do revisor. Ausente no exame que a Comparação achou.
   */
  encontrado_por?: "valor_lido" | "revisor"
  pagina: number | null
  /**
   * Onde o exame aparece no PDF: os valores fora da faixa quando há, senão o
   * próprio exame (fora do doc). Ver `ocorrenciasDo`.
   */
  ocorrencias?: Localizacao[]
  /** true quando `ocorrencias` são valores alterados: só esses entram na navegação. */
  ocorrencias_alteradas?: boolean
}

export interface NormalidadeExame {
  exame_id: string
  exame: string
  classificacao: Classificacao
  direcao: "acima" | "abaixo" | null
  desvio: number | null
  valor: string | null
  unidade: string | null
  faixa_referencia: { min?: number | null; max?: number | null; texto: string } | null
  pagina: number | null
  /**
   * Todos os valores lidos no laudo deste exame, pela rota de normalidade que
   * já existe (fora do doc). Presente, a tela mostra um valor por parâmetro
   * em vez do `valor` único.
   */
  parametros?: ParametroLido[]
}

export interface RegraCliente {
  exame_id: string
  regra: string
  efeito: SituacaoAso
}

/**
 * Exigência de uma regra (empresa ou Protocolo BR MED): reter o ASO ou inapto (contrato v3.1 do ml-exams). O médico
 * pode registrar outra conduta, mas só com justificativa.
 */
export interface AcaoObrigatoria {
  acao: "reter_aso" | "inapto"
  situacao_aso: SituacaoAso
  /** `regra_id` das regras que exigem. */
  origem: string[]
  motivo: string
}

/** Regra automática (empresa ou Protocolo BR MED) que disparou, com o exame e o que foi lido nele. */
export interface RegraDisparada {
  regra_id: string
  origem: "empresa" | "protocolo_brmed" | string
  exame: string
  /** O texto da regra no cadastro ("Acima do valor de referência (ACIMA DE 350 mg/dL)"). */
  motivo: string
  /** O que o ProntuAI leu ("542 (referência até 150)", "achado: osteófitos"); null sem leitura. */
  lido: string | null
  /** Ex.: o laudo tem o achado mas conclui "normal". */
  aviso: string | null
  acoes: string[]
  especialidades: string[]
  /** Exames que a regra lê (`triglic`, `ecg`, `ficha_pa_sistolica`): liga a regra à linha dos Pontos de atenção. */
  chaves?: string[]
  /** Observação do cadastro da empresa ou providência do Protocolo BR MED: entram na Observação pré-preenchida. */
  orientacoes?: string[]
}

/** Exame de laudo (sem valor de laboratório) com conclusão ou achado alterado, como a fila do médico o conta. */
export interface AlteracaoLaudo {
  chave: string
  exame: string
  /** "perda neurossensorial, grau severo, bilateral", "achado: alteração da repolarização". */
  texto: string
  aviso: string | null
  /** Os exames do documento que são esse exame, para achar a linha dele nos Pontos de atenção. */
  nomes: string[]
}

export interface EspecialidadeSugerida {
  especialidade: string
  nome: string
  /** true: a regra encaminha para ela; false: só o modelo indicou. */
  pela_regra: boolean
  prob_modelo: number | null
}

/** Regras manuais da empresa (o ProntuAI não avalia sozinho), agrupadas por exame. */
export interface RegrasManuaisExame {
  exame: string
  /** false: a regra não tem campos mapeados e fica só para consulta. */
  avaliavel: boolean
  lido: string | null
  aviso: string | null
  regras: string[]
}

export interface CondutaSugerida {
  situacao_aso: SituacaoAso
  confianca: number
  fatores: string[]
  /** Contexto que pesou (tipo de exame, função, NR, riscos), à parte dos achados (contrato do ml-exams v13). */
  contexto?: string[]
  explicacao: string | null
  alertas: string[]
  regras_cliente: RegraCliente[]
}

export interface Analise {
  analise_id: string
  status: "processando" | "concluido" | "erro"
  pedido_exame_id: string | null
  origem_pedido: "informado" | "encontrado"
  versao_modelo: string
  confianca_calibrada: boolean
  /** Probabilidade de COM encaminhamento que o modelo deu (0 a 1); null sem resposta do modelo. */
  prob_encaminhamento?: number | null
  /** Id do caso na chamada ao ml-exams: acha a previsão no log do serviço. Null sem chamada. */
  caso_id?: string | null
  /** A chamada ao ml-exams que gerou a sugestão (trilha `conduta_sugestoes`). */
  sugestao_id?: number | null
  disponivel_ate: string
  decisao_ate: string
  contexto: ContextoAnalise
  presenca_exames: { todos_encontrados: boolean; exames: ExamePrevisto[] }
  normalidade: NormalidadeExame[]
  conduta_sugerida: CondutaSugerida | null
  motivo_sem_sugestao: MotivoSemSugestao | null
  /** Exigência de regra (reter o ASO, inapto); null quando nenhuma regra exige. */
  acao_obrigatoria?: AcaoObrigatoria | null
  /** As regras da empresa do documento com a referência dela; null no Protocolo BR MED. */
  referencias_cliente?: ReferenciasCliente | null
  /** O que as regras pedem, em qualquer zona (contrato v6). */
  regras_disparadas?: RegraDisparada[]
  especialidades_sugeridas?: EspecialidadeSugerida[]
  regras_manuais_do_caso?: RegrasManuaisExame[]
  /** O trecho em que o examinador registra "apto com restrições"; o ProntuAI não libera sozinho. */
  restricao_examinador?: string | null
  /** Exames de laudo alterados (audiometria, ECG, RX...): entram nos Pontos de atenção. */
  alteracoes_laudo?: AlteracaoLaudo[]
  /**
   * false enquanto riscos, atividade crítica e ficha médica não chegam ao
   * ProntuAI: a tela avisa em vez de mostrar "Nenhum" (fora do doc).
   */
  contexto_disponivel?: boolean
  /** Observação do revisor para o médico, escrita ao aprovar na Checagem; null = sem observação. */
  observacao_revisor?: string | null
}

/** Uma regra da empresa que vale para o caso, com a referência dela, para mostrar ao lado da faixa do laudo. */
export interface ReferenciaCliente {
  regra_id: string
  exame: string
  alteracao: string
  referencia: string | null
  acoes: string[]
  /** Chaves dos analitos a que a regra se refere, as mesmas do `ParametroLido.chave` (`triglic`). */
  chaves: string[]
  /** Se a regra disparou com o valor lido; null na regra manual, que o ProntuAI não avalia sozinho. */
  disparou: boolean | null
}

export interface ReferenciasCliente {
  empresa: string
  regras: ReferenciaCliente[]
}

/**
 * Linha da tela do médico: um documento que um revisor APROVOU na Checagem
 * (rejeitado e o aprovado só pela IA não chegam aqui). Tudo vem do documento,
 * que já guarda CPF e nome extraídos localmente (nada vai para a OpenAI).
 */
export interface DocumentoAprovado {
  documento_id: string
  filename: string
  /** Só dígitos. */
  paciente_cpf: string | null
  paciente_nome: string | null
  clinica: string | null
  /** ISO 8601. */
  enviado_em: string | null
  /** ISO 8601: quando o revisor aprovou. */
  aprovado_em: string | null
  /** Como o BRNET manda ("PERIÓDICO", "ADMISSIONAL"...). */
  tipo_exame: string | null
  pedido_exame_id: string | null
  /** Exames previstos no BRNET e se vieram no documento (a comparação da Checagem). */
  exames: { exame: string; encontrado: boolean }[]
  /** Exames que vieram além do previsto: entram na revisão se tiverem valor alterado. */
  extras: string[]
  /** A decisão do médico gravada no banco (de qualquer médico); null = aguardando. */
  decisao: SituacaoAso | null
  /** Observação do revisor para o médico, escrita ao aprovar na Checagem; null = sem observação. */
  observacao_revisor: string | null
}

/** Corpo do `POST /v1/analises/{analise_id}/decisao`. Não leva nome, CPF nem CRM. */
export interface DecisaoMedico {
  sugestao_exibida: boolean
  concordou_com_sugestao: boolean | null
  conduta_final: { situacao_aso: SituacaoAso | null; observacao: string | null }
  normalidade_final: { exame_id: string; classificacao: string }[]
  decidido_em: string
}
