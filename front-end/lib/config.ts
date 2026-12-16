/**
 * Configuração centralizada da aplicação
 */

// URL base da API de backend (uso server-side)
export const API_URL = process.env.BACKEND_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

// URL pública da API para uploads diretos do browser (evita limite de body do proxy Next/Vercel).
// Não usa fallback para localhost em produção: se faltar NEXT_PUBLIC_API_URL, o upload deve falhar
// com mensagem explícita em vez de tentar enviar o PDF para a máquina do usuário.
export const API_DIRECT_URL = process.env.NEXT_PUBLIC_API_URL || "";

// Base do proxy interno (uso client-side para evitar expor token JWT no browser)
export const API_PROXY_BASE = process.env.NEXT_PUBLIC_API_PROXY_BASE || "/api/proxy";

// Endpoints da API
export const API_ENDPOINTS = {
  // Auth
  AUTH_GOOGLE: `${API_URL}/v1/auth/google`,

  // Users
  USERS: `${API_PROXY_BASE}/v1/users`,
  USER_BY_ID: (id: string) => `${API_PROXY_BASE}/v1/users/${id}`,

  // Clinics
  CLINICS: `${API_PROXY_BASE}/v1/clinics`,
  CLINIC_OPTIONS: `${API_PROXY_BASE}/v1/clinics/options`,
  CLINICS_CREDENCIADOS_BRNET: `${API_PROXY_BASE}/v1/clinics/credenciados-brnet`,
  CLINIC_BY_ID: (id: string) => `${API_PROXY_BASE}/v1/clinics/${id}`,
  /** Usuários vinculados à clínica. Só ADMIN — ver `clinics.py`. */
  CLINIC_USERS: (id: string) => `${API_PROXY_BASE}/v1/clinics/${id}/users`,

  // Catálogo de exames similares (painel de curadoria)
  EXAMS: `${API_PROXY_BASE}/v1/exams`,
  EXAM_BY_ID: (id: string) => `${API_PROXY_BASE}/v1/exams/${id}`,
  EXAM_STATS: `${API_PROXY_BASE}/v1/exams/stats`,
  EXAM_VARIATIONS: (parentId: string) => `${API_PROXY_BASE}/v1/exams/${parentId}/variations`,
  EXAM_VARIATION_BY_ID: (id: string) => `${API_PROXY_BASE}/v1/exams/variations/${id}`,
  EXAM_PENDENCIES: `${API_PROXY_BASE}/v1/exams/pendencies`,
  EXAM_CONFLICTS: `${API_PROXY_BASE}/v1/exams/conflicts`,
  EXAM_CONFLICT_RESOLVE: (id: string) => `${API_PROXY_BASE}/v1/exams/conflicts/${id}/resolve`,

  // Documents (Legacy - pode dar timeout)
  PROCESS_DOCUMENT_STREAM: `${API_PROXY_BASE}/v1/processar-documento-stream`,

  // Documents (Async - recomendado)
  PROCESS_DOCUMENT_ASYNC: `${API_PROXY_BASE}/v1/processar-documento-async`,
  PROCESS_DOCUMENT_ASYNC_DIRECT: API_DIRECT_URL
    ? `${API_DIRECT_URL}/v1/processar-documento-async`
    : "",
  UPLOAD_TOKEN: `${API_PROXY_BASE}/v1/upload-token`,

  // Documents list
  DOCUMENTS: `${API_PROXY_BASE}/v1/documents`,
  DOCUMENTS_PAGED: `${API_PROXY_BASE}/v1/documents/paged`,
  DOCUMENTS_REVISOES: `${API_PROXY_BASE}/v1/documents/revisoes`,
  DOCUMENT_VIEW: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/view`,
  // Parecer do revisor sobre o acerto da IA (GET devolve null se nunca avaliado).
  DOCUMENT_FEEDBACK: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/feedback`,
  DOCUMENT_COMPLEMENTO: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/complemento`,
  // Valores lidos no laudo e a situação de cada um (normal / acima / abaixo).
  DOCUMENT_NORMALIDADE: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/normalidade`,
  DOCUMENT_NORMALIDADE_CORRECAO: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/normalidade/correcoes`,
  DOCUMENT_CONDUTA_SUGERIDA: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/conduta-sugerida`,
  DOCUMENT_CONDUTA_DETALHES: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/conduta-sugerida/detalhes`,
  DOCUMENT_CONDUTA_REGRAS: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/conduta-sugerida/regras`,
  DOCUMENT_CONDUTA_DECISAO: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/conduta-decisao`,
  DOCUMENT_ENVIOS: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/envios`,
  DOCUMENTS_ENVIOS_ANTERIORES: `${API_PROXY_BASE}/v1/documents/envios-anteriores`,
  REENVIOS_POR_CLINICA: (dias: number) => `${API_PROXY_BASE}/v1/documents/reenvios/por-clinica?dias=${dias}`,
  // Onde cada exame e cada campo da checklist aparecem no PDF (página e caixa).
  DOCUMENT_LOCALIZACOES: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/localizacoes`,
  // Texto do OCR com a posição de cada linha, para a busca no documento.
  DOCUMENT_DIVERGENCIAS_PAGINA: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/divergencias-pagina`,
  DOCUMENT_TEXTO: (id: string) => `${API_PROXY_BASE}/v1/documents/${id}/texto`,


  // Regras de conduta por empresa (Administração › Regras de Conduta)
  CONDUTA_REGRAS_EMPRESAS: `${API_PROXY_BASE}/v1/conduta-regras/empresas`,
  CONDUTA_REGRAS_CRITERIO_CATALOGO: `${API_PROXY_BASE}/v1/conduta-regras/criterio/catalogo`,
  CONDUTA_REGRAS_EMPRESA: (id: string) => `${API_PROXY_BASE}/v1/conduta-regras/empresas/${encodeURIComponent(id)}`,
  CONDUTA_REGRAS_EMPRESA_ATIVO: (id: string) =>
    `${API_PROXY_BASE}/v1/conduta-regras/empresas/${encodeURIComponent(id)}/ativo`,
  CONDUTA_REGRAS_NOVA_REGRA: (empresaId: string) =>
    `${API_PROXY_BASE}/v1/conduta-regras/empresas/${encodeURIComponent(empresaId)}/regras`,
  CONDUTA_REGRAS_REGRA: (id: number) => `${API_PROXY_BASE}/v1/conduta-regras/regras/${id}`,
  CONDUTA_REGRAS_REGRA_ATIVO: (id: number) => `${API_PROXY_BASE}/v1/conduta-regras/regras/${id}/ativo`,
  CONDUTA_REGRAS_NOVA_OBS: (empresaId: string) =>
    `${API_PROXY_BASE}/v1/conduta-regras/empresas/${encodeURIComponent(empresaId)}/obs`,
  CONDUTA_REGRAS_OBS: (id: number) => `${API_PROXY_BASE}/v1/conduta-regras/obs/${id}`,
  CONDUTA_REGRAS_OBS_ATIVO: (id: number) => `${API_PROXY_BASE}/v1/conduta-regras/obs/${id}/ativo`,
  CONDUTA_REGRAS_HISTORICO: `${API_PROXY_BASE}/v1/conduta-regras/historico`,
  CONDUTA_REGRAS_PROTOCOLO: `${API_PROXY_BASE}/v1/conduta-regras/protocolo`,
  CONDUTA_REGRAS_PROTOCOLO_PARAMETRO: (chave: string) =>
    `${API_PROXY_BASE}/v1/conduta-regras/protocolo/parametros/${encodeURIComponent(chave)}`,
  CONDUTA_REGRAS_PROTOCOLO_PADRAO: (chave: string) =>
    `${API_PROXY_BASE}/v1/conduta-regras/protocolo/parametros/${encodeURIComponent(chave)}/padrao`,
  CONDUTA_REGRAS_PROTOCOLO_FLUXO: (id: string) =>
    `${API_PROXY_BASE}/v1/conduta-regras/protocolo/fluxos/${encodeURIComponent(id)}/ligado`,

  // Notifications
  NOTIFICATIONS: `${API_PROXY_BASE}/v1/notifications`,
  NOTIFICATION_READ: (id: string) => `${API_PROXY_BASE}/v1/notifications/${id}/read`,
  NOTIFICATIONS_READ_ALL: `${API_PROXY_BASE}/v1/notifications/read-all`,
  NOTIFICATIONS_CLEAR: `${API_PROXY_BASE}/v1/notifications`,

  // Jobs
  JOB_STATUS: (jobId: string) => `${API_PROXY_BASE}/v1/jobs/${jobId}`,
  JOBS_LIST: `${API_PROXY_BASE}/v1/jobs`,
  CANCEL_JOB: (jobId: string) => `${API_PROXY_BASE}/v1/jobs/${jobId}`,

  // Audit Logs
  AUDIT_LOGS: `${API_PROXY_BASE}/v1/audit-logs`,

  // Dashboard de indicadores
  DASHBOARD_INDICADORES: `${API_PROXY_BASE}/v1/dashboard/indicadores`,

  // Ferramenta só de staging (components/staging): fora de lá, 404.
  PEDIDOS_GUARDADOS: `${API_PROXY_BASE}/v1/testes-staging/pedidos-guardados`,

  // Maintenance
  MAINTENANCE_STATUS: "/api/maintenance-status",
  MAINTENANCE_WINDOWS: `${API_PROXY_BASE}/v1/maintenance/windows`,
  MAINTENANCE_ACTIVATE: (id: string) => `${API_PROXY_BASE}/v1/maintenance/windows/${id}/activate`,
  MAINTENANCE_CANCEL: (id: string) => `${API_PROXY_BASE}/v1/maintenance/windows/${id}/cancel`,
  MAINTENANCE_COMPLETE: (id: string) => `${API_PROXY_BASE}/v1/maintenance/windows/${id}/complete`,
} as const;
