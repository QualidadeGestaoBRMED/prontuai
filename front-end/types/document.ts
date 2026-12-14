export type DocumentApi = {
  id: string
  /** null só no documento enviado pelo médico (`origem: "medico"`). */
  clinic_id: string | null
  clinic_name?: string | null
  /** "medico": enviado pelo médico na Conduta Médica, sem Checagem. null = envio de clínica. */
  origem?: string | null
  /** Só na fila `medico`: a conduta da última decisão do médico gravada no banco; null = aguardando. */
  conduta_decisao?: string | null
  /** Observação do revisor para o médico, escrita ao aprovar na Checagem; null = sem observação. */
  observacao_encaminhamento?: string | null
  /** Só na fila `checagem` e no documento aberto por link: a conduta que o ML sugeriu logo após o envio. */
  conduta_ml?: string | null
  /** O ML liberou (LIBERADO, sem regra que exija reter): o revisor pode aprovar sem encaminhar ao médico. */
  liberado_pelo_ml?: boolean | null
  uploaded_by_user_id: string
  uploaded_by_user_email?: string | null
  filename: string
  cpf?: string | null
  uploaded_at?: string | null
  exams_found?: string[] | null
  exams_ocr?: string[] | null
  exams_brnet?: string[] | null
  validation_status?: "pending" | "validated" | "rejected" | string
  ocr_markdown?: string | null
  run_id?: string | null
  result_payload?: any
  reviewed_by?: string | null
  reviewed_at?: string | null
  approval_reason?: string | null
  rejection_reason?: string | null
  confidence_score?: number | null
  quality_score?: number | null
  mandatory_coverage?: number | null
  archived_at?: string | null
  storage_filename?: string | null
  created_at?: string | null
  updated_at?: string | null
}

/** `medico`: só o que um revisor aprovou na Checagem (tela do médico). */
export type DocumentQueue = "pendentes" | "checagem" | "historico" | "medico"

export type DocumentSummaryCounts = {
  approved: number
  rejected: number
  pending_review: number
  total: number
}

export type PaginatedDocumentsResponse = {
  items: DocumentApi[]
  page: number
  page_size: number
  total_items: number
  total_pages: number
  has_next: boolean
  summary_counts: DocumentSummaryCounts
}
