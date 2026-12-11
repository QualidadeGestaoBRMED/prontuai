import { ProcessResult } from "@/types/process"
import { DocumentApi } from "@/types/document"

const toDate = (value?: string | null) => {
  if (!value) return new Date()
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? new Date() : date
}

const mapStatus = (validationStatus?: string | null): ProcessResult["status"] => {
  if (validationStatus === "validated") return "approved"
  if (validationStatus === "rejected") return "rejected"
  // Reenvio de prontuário já liberado (migration 015): sem este caso caía em
  // "pendente", e a clínica via como pendente o que já estava aprovado.
  if (validationStatus === "reenvio") return "resubmission"
  return "pending_review"
}

const isPresentString = (value: unknown): value is string =>
  typeof value === "string" && value.trim() !== "" && value !== "Não encontrado"

const asStringArray = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : []

export const documentToProcessResult = (doc: DocumentApi): ProcessResult => {
  const payload = doc.result_payload || {}
  const validation = payload.validation_result || {}
  const cpfPersistido = isPresentString(doc.cpf) ? doc.cpf : null
  const cpfProcessado = isPresentString(payload.cpf_processado) ? payload.cpf_processado : null
  const identificadorConsulta = isPresentString(payload.identificador_consulta) ? payload.identificador_consulta : null
  const displayIdentifier = cpfPersistido || cpfProcessado || identificadorConsulta || "N/A"
  const examesOcr =
    asStringArray(payload.ocr_result?.exames_extraidos).length > 0
      ? asStringArray(payload.ocr_result?.exames_extraidos)
      : asStringArray(payload.exames_ocr).length > 0
        ? asStringArray(payload.exames_ocr)
        : asStringArray(doc.exams_ocr).length > 0
          ? asStringArray(doc.exams_ocr)
          : asStringArray(doc.exams_found)
  const examesBrnet =
    asStringArray(payload.brmed_result?.exames_obrigatorios).length > 0
      ? asStringArray(payload.brmed_result?.exames_obrigatorios)
      : asStringArray(payload.exames_brnet).length > 0
        ? asStringArray(payload.exames_brnet)
        : asStringArray(doc.exams_brnet)
  const patientName =
    isPresentString(payload.patient_name)
      ? payload.patient_name
      : isPresentString(payload.patientName)
        ? payload.patientName
        : "Não identificado"
  const tabelaComparacao = Array.isArray(payload.tabela_comparacao)
    ? (payload.tabela_comparacao as Array<{ status?: string }>)
    : []
  const examesFaltantes = Array.isArray(validation.exames_faltantes)
    ? validation.exames_faltantes.length
    : tabelaComparacao.length > 0
      ? tabelaComparacao.filter((e) => e.status === "faltante").length
      : 0

  const examesExtras = Array.isArray(validation.exames_extras)
    ? validation.exames_extras.length
    : tabelaComparacao.length > 0
      ? tabelaComparacao.filter((e) => e.status === "extra_no_ocr").length
      : 0
  const normalizedPayload = {
    ...payload,
    cpf: isPresentString(payload.cpf) ? payload.cpf : displayIdentifier,
    cpf_processado: cpfProcessado || displayIdentifier,
    identificador_consulta: identificadorConsulta || displayIdentifier,
    patient_name: patientName,
    ocr_result: {
      ...(payload.ocr_result || {}),
      text: payload.ocr_result?.text || "",
      exames_extraidos: examesOcr,
    },
    brmed_result: {
      ...(payload.brmed_result || {}),
      exames_obrigatorios: examesBrnet,
    },
  }

  return {
    id: doc.id,
    batchId: doc.id,
    filename: doc.filename,
    clinicId: doc.clinic_id ?? undefined,
    clinicName: doc.clinic_name || undefined,
    cpf: displayIdentifier,
    patientName,
    uploadedAt: toDate(doc.uploaded_at),
    processedAt: toDate(doc.updated_at || doc.uploaded_at),
    status: mapStatus(doc.validation_status),
    // Só razões de REJEIÇÃO entram aqui, e nesta ordem: o que o revisor escreveu,
    // o que ficou gravado na coluna, e o erro de processamento quando a própria
    // IA rejeitou. `validation.analysis` e `decisao_final` saíram da cadeia: são
    // texto da IA, não motivo do revisor, e a análise já tem seção própria na
    // tela ("Análise de Validação"). Com o campo "Motivo da rejeição" removido
    // do modal, a cadeia antiga faria TODA rejeição nova exibir a análise da IA
    // sob o título "Motivo da Rejeição" — medido: 620 de 620 rejeitados no dev
    // têm `analysis` preenchido, ou seja, aconteceria sempre.
    rejectionReason: payload.rejectionReason || doc.rejection_reason || payload.erro,
    approvalReason: payload.approvalReason || doc.approval_reason,
    examesFaltantes,
    examesExtras,
    result: normalizedPayload,
    submittedBy: doc.uploaded_by_user_email || "-",
    // Sem toDate aqui de propósito: ele devolve a data de HOJE quando o valor
    // é nulo (é o comportamento que os outros campos querem), e isso faria
    // todo documento não arquivado parecer arquivado.
    archivedAt: doc.archived_at ? toDate(doc.archived_at) : undefined,
    storageFilename: doc.storage_filename || undefined,
    liberadoPeloMl: doc.liberado_pelo_ml === true,
    reviewedBy: payload.reviewed_by || doc.reviewed_by || undefined,
    reviewedAt: payload.reviewed_at
      ? toDate(payload.reviewed_at)
      : doc.reviewed_at
        ? toDate(doc.reviewed_at)
        : undefined,
  }
}
