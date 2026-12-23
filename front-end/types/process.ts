// Tipos para processamento de documentos e resultados

export type ProcessStatus = 'processing' | 'completed' | 'error'
export type ProcessStep = 'upload' | 'ocr' | 'brmed' | 'validation' | 'completed'
export type DocumentStatus = 'pending' | 'processing' | 'completed' | 'error'
// 'resubmission': reenvio de um prontuário já liberado ou ainda em revisão
// (validation_status 'reenvio' no back-end, migration 015). Não vai para a
// Checagem; a clínica vê a data em que o original foi liberado ou enviado.
export type ResultStatus = 'approved' | 'rejected' | 'pending_review' | 'resubmission'

/** O original de um reenvio, como o back-end grava em `result_payload.reenvio`. */
export type ReenvioLiberado = {
  documento_id: string
  /** Data da liberação; null quando o original ainda está em revisão. */
  liberado_em: string | null
  /** Data do envio do original. Reenvio gravado antes de out/2026 não traz. */
  enviado_em?: string | null
  criterio: 'arquivo' | 'pedido' | 'cpf_empresa'
  /** "em_revisao": o original ainda espera o revisor. Ausente = "liberado". */
  situacao?: 'liberado' | 'em_revisao'
}

/** Reenvio devolvido à Checagem (`result_payload.reenvio_desfeito`): pelo botão
 * "É um complemento", ou sozinho, quando o revisor rejeitou o original. */
export type ReenvioDesfeito = ReenvioLiberado & { por: string; em: string }

/** Um envio do mesmo colaborador (`GET /documents/{id}/envios`). */
export type EnvioDoColaborador = {
  documento_id: string
  filename: string
  enviado_em: string | null
  validation_status: string
  revisado: boolean
  revisado_em: string | null
  /** E-mail e nome de quem revisou. Só para a BR MED; a clínica não recebe. */
  revisado_por?: string | null
  revisado_por_nome?: string | null
  papel: 'este' | 'original' | 'reenvio' | 'complemento' | 'outro_envio'
}
export type TabelaComparacaoItem = {
  exame: string
  status: "encontrado" | "faltante" | "parcialmente_encontrado" | "extra_no_ocr"
  justificativa: string
  /**
   * Só em exame de laboratório "encontrado". "so_lista" só vem em documento
   * gravado até 23/12/2026: o nome só aparecia na lista do ASO, sem resultado no
   * PDF. A tela o mostra como "Não encontrado"; o envio novo já chega "faltante".
   */
  evidencia?: "so_lista" | "com_resultado"
  /** Linha do documento de onde o nome do exame foi lido (até 160 caracteres). */
  linha_origem?: string
  /**
   * No item "so_lista" de documento antigo, a justificativa original da
   * comparação, que volta quando o valor do exame foi lido no laudo.
   */
  justificativa_comparacao?: string
  /**
   * Pessoas que não são o paciente identificadas no laudo deste exame (nome e
   * CPF de outro colaborador). Só aviso: não muda status. Ver `OutraPessoa`.
   */
  outra_pessoa?: PessoaNoLaudo[]
  /**
   * Só em exame de laboratório com resultado no PDF: a coleta é muito anterior ao
   * ASO. Só aviso: não muda status. Documento antigo não traz o campo.
   */
  data_antiga?: DataAntiga
  /**
   * A data do laudo está a mais de 7 dias da data do exame na lista do ASO: o laudo pode ser de outro atendimento.
   * Só aviso: não muda status. Documento antigo não traz o campo.
   */
  data_divergente?: DataDivergente
}

export interface DataDivergente {
  /** dd/mm/aaaa: a data ao lado do exame na lista do ASO. */
  data_lista: string
  /** dd/mm/aaaa: a data do laudo do exame. */
  data_laudo: string
  /** Positivo: o laudo é de antes da data da lista. */
  dias: number
  /** Página do PDF onde está a data do laudo. */
  pagina?: number
}

export interface DataAntiga {
  /** dd/mm/aaaa */
  data_exame: string
  /** dd/mm/aaaa */
  data_referencia: string
  /** "aso", ou "processamento" quando a data do ASO não foi lida. */
  referencia: "aso" | "processamento"
  dias: number
}

export type FieldCheck = {
  field: string
  label: string
  found: boolean
  evidence: string[]
}

export type MatchConfidence = {
  exame: string
  status: "encontrado" | "faltante" | "parcialmente_encontrado" | "extra_no_ocr"
  match_type: "exato" | "similar" | "parcial" | "inferido" | "ausente" | "extra" | "invalido"
  ocr_match: string | null
  evidence: string[]
  justificativa?: string
}

export type AnalysisDetails = {
  quality: {
    score: number
    total_chars: number
    total_lines: number
    alpha_ratio: number
    digit_ratio: number
    unique_line_ratio: number
  }
  field_checks: FieldCheck[]
  match_confidence: MatchConfidence[]
  /**
   * Dados de outra pessoa no documento (STC-947). Só vem quando há achado; o
   * aviso aparece no exame (`TabelaComparacaoItem.outra_pessoa`), e na Checklist
   * de Campos para a pessoa sem exame.
   */
  outra_pessoa?: OutraPessoa[]
}

/**
 * Bloco "Nome/Paciente" + CPF de alguém que não é o paciente do pedido — em
 * geral um laudo de outro colaborador anexado ao prontuário. É só alerta: não
 * muda status nem faltantes.
 */
export type PessoaNoLaudo = {
  /** Chave do campo em `/localizacoes`, para o clique levar ao trecho no PDF. */
  chave: string
  /** Como o OCR leu o nome. */
  nome: string
  /** Mascarado: ***.***.***-35. Null no aviso só pelo nome. */
  cpf: string | null
  /** Página da primeira ocorrência; null em documento sem marcador de página. */
  pagina: number | null
  /**
   * "nome_e_cpf": nome e CPF de outra pessoa no laudo. "so_nome": só o nome é
   * diferente, sem CPF para confirmar — aviso mais fraco (pode ser nome mal lido
   * pelo OCR).
   */
  tipo?: "nome_e_cpf" | "so_nome"
}

export type OutraPessoa = PessoaNoLaudo & {
  /** Linhas de origem no texto do OCR, com o CPF mascarado. */
  linhas: string[]
  /** Exames da tabela em cujo laudo a pessoa aparece; vazio quando nenhum. */
  exames?: string[]
  /**
   * Páginas em que a pessoa aparece fora do laudo de um exame da tabela; null
   * em documento sem marcador de página. Ausente em payload anterior a 06/11.
   */
  paginas_sem_exame?: (number | null)[]
}

// Documento individual dentro de um lote
export interface ProcessDocument {
  filename: string
  status: DocumentStatus
  progress: number  // 0-100
  error?: string
}

// Notificação de processo ativo (mostra na barra de progresso e centro de notificações)
export interface ProcessNotification {
  id: string
  batchId: string
  filename: string  // Se único documento, ou nome do lote
  documentCount: number
  originPath?: string
  status: ProcessStatus
  progress: number  // 0-100
  currentStep: ProcessStep
  stepMessage: string  // Ex: "Validando exames..."
  startedAt: Date
  completedAt?: Date
  documents: ProcessDocument[]
  error?: string
}

// Resultado de um processo concluído
export interface ProcessResult {
  id: string
  batchId: string  // Agrupa documentos do mesmo upload
  filename: string
  clinicId?: string
  clinicName?: string
  cpf: string
  patientName: string
  uploadedAt: Date
  processedAt: Date
  status: ResultStatus
  rejectionReason?: string
  approvalReason?: string  // Justificativa para aprovação manual (quando IA rejeitou)
  examesFaltantes: number
  examesExtras: number
  result: DocumentProcessingResult  // Do backend
  submittedBy: string  // Email do usuário (vem do NextAuth)
  reviewedBy?: string
  reviewedAt?: Date
  // Quando o PDF saiu do disco para o arquivo morto no Drive.
  archivedAt?: Date
  // Nome do arquivo no Drive. É por ele que se recupera um documento
  // arquivado — o `id` acima não serve, porque o prefixo do arquivo é o
  // job_id do upload, e não o id do documento.
  storageFilename?: string
}

/** Ordem que o envio deu às páginas (`result_payload.reordenacao_paginas`, STC-1347, só staging). */
export type ReordenacaoPaginas = {
  versao: number
  estrategia: string
  alterada: boolean
  /** Nº da página original que ficou em cada posição nova: `ordem[0]` é a original que virou a página 1. */
  ordem: number[]
  /** Tipo de cada página original: `tipos[0]` é o da original 1. */
  tipos: string[]
  /** False quando o OCR foi renumerado mas o PDF não se deixa reordenar. Falha só de gravação não chega aqui: o back-end entrega o PDF já na ordem nova. */
  arquivo_reordenado?: boolean
}

// Estrutura de resposta do backend (da API existente)
export interface DocumentProcessingResult {
  reordenacao_paginas?: ReordenacaoPaginas | null
  reenvio?: ReenvioLiberado | null
  reenvio_desfeito?: ReenvioDesfeito | null
  cpf: string
  cpf_processado?: string
  passaporte_processado?: string | null
  cnpj_processado?: string | null
  tipo_identificador_consulta?: "cpf" | "passaporte" | string
  identificador_consulta?: string | null
  fonte_exames_obrigatorios?: string | null
  patient_name?: string
  document_id?: string
  ocr_result?: {
    text: string
    exames_extraidos: string[]
  }
  brmed_result?: {
    exames_obrigatorios: string[]
    empresa?: string
    source?: string | null
    pedido_exame_id?: number | string | null
    tipo_pedido_exame?: string | null
    data_previsao_liberacao?: string | null
    atendimento_realizado_em?: string | null
  }
  tabela_comparacao?: TabelaComparacaoItem[]
  analysis_details?: AnalysisDetails
  /** O motivo da IA em texto (`mensagem` da validação). */
  decisao_final?: string
  validation_result?: {
    exames_faltantes: string[]
    exames_extras: string[]
    // Laudo de outra pessoa no documento: rejeitado pela IA sem exame faltante.
    outra_pessoa?: boolean
    // Coleta 180 dias ou mais antes do ASO, e sinais vitais impossíveis na ficha: também rejeitam sem faltante.
    data_antiga?: boolean
    sinais_vitais?: unknown
    analysis?: string
    similarity_scores?: Record<string, number>
  }
  status: 'success' | 'partial' | 'error'
  error?: string
  erro?: string
  error_type?: string
  error_code?: string
  error_source?: string | null
  error_http_status?: number | null
  business_error?: {
    code?: string
    type?: string
    message?: string
    source?: string | null
    http_status?: number | null
    retryable?: boolean
    trace_id?: string
  } | null
}

// Estado para UI da barra de progresso
export interface ProgressBarState {
  minimized: boolean
  processId: string | null
}

// Tipo auxiliar para criar novo processo
export type CreateProcessInput = Pick<
  ProcessNotification,
  'batchId' | 'filename' | 'documentCount' | 'originPath'
>
