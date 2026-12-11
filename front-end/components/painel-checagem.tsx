"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { CheckagemTable } from "@/components/checagem-table"
import type { DocumentoChecagem } from "@/types/checagem"
import { toast } from "sonner"
import { useNotifications } from "@/hooks/use-notifications"
import { useSession } from "next-auth/react"
import { ProcessResult } from "@/types/process"
import { lerDocumentoArquivado, mensagemDocumentoArquivado } from "@/lib/document-archive"
import { DocumentDetailsModalChecagem } from "@/components/document-details-modal-checagem"
import {
  FeedbackChecagemDialog,
  decisaoDaIA,
  examesDoResultado,
  type DecisaoConfirmada,
  type FeedbackAlvo,
} from "@/components/feedback-checagem-dialog"
import { useDocumentsPaged } from "@/hooks/use-documents-paged"
import { useDocumentoDoLink } from "@/hooks/use-documento-do-link"
import { useReviewTimer } from "@/hooks/use-review-timer"
import { usePermissions } from "@/hooks/usePermissions"
import { useClinicOptions } from "@/hooks/use-clinic-options"
import { documentToProcessResult } from "@/lib/document-mapper"
import { API_ENDPOINTS } from "@/lib/config"
import { Loader2 } from "lucide-react"
import { authFetch } from "@/lib/auth-fetch"
import { useSugestaoDoMl } from "@/hooks/use-sugestao-do-ml"

/**
 * Cards, lista, modal de detalhes e decisão da Checagem. Mora aqui, e não na
 * página, porque a tela da filial (`app/filial/page.tsx`) usa o mesmo fluxo: o
 * que muda entre as duas é só o que vem em volta e quais documentos o back-end
 * devolve para cada perfil.
 */
export function PainelChecagem({ atualizarACadaMs = 0 }: { atualizarACadaMs?: number }) {
  const [selectedResult, setSelectedResult] = useState<ProcessResult | null>(null)
  // Ordem dos documentos na tela, informada pela tabela: as setas do modal andam por ela.
  const [ordemVisivel, setOrdemVisivel] = useState<string[]>([])
  const [documentPreviewUrl, setDocumentPreviewUrl] = useState<string | null>(null)
  // Os bytes do mesmo PDF, para o visualizador do modal (ver `VisualizadorPdf`).
  const [documentPreviewBlob, setDocumentPreviewBlob] = useState<Blob | null>(null)
  const [documentPreviewLoading, setDocumentPreviewLoading] = useState(false)
  // Parecer sobre o acerto da IA, aberto pela decisão. Vive aqui, e não dentro
  // do modal de detalhes, porque quem decide é este componente: o modal só
  // dispara handleAprovar/handleRejeitar e se fecha.
  const [feedbackAlvo, setFeedbackAlvo] = useState<FeedbackAlvo | null>(null)
  const { updateProcessResultStatus, addNotification } = useNotifications()
  const {
    documents,
    loading,
    error,
    page,
    setPage,
    totalPages,
    search,
    setSearch,
    statusFilter,
    setStatusFilter,
    clinicFilter,
    setClinicFilter,
    dataFilter,
    setDataFilter,
    summaryCounts,
    refresh,
  } = useDocumentsPaged({
    queue: "checagem",
    pageSize: 10,
    refreshIntervalMs: atualizarACadaMs,
  })
  const sessionData = useSession()
  const session = sessionData?.data || null
  // Cronometragem da revisão: sobe junto do PATCH da decisão, sem UI e sem
  // requisição extra. Ver docs/tempo-de-revisao-desenho.md.
  const reviewTimer = useReviewTimer()
  // A sugestão do ML conferida no back-end ao abrir o documento: a lista pode ter sido carregada antes de o ML
  // responder, e ela não se atualiza sozinha.
  const sugestaoDoMl = useSugestaoDoMl(selectedResult?.id ?? null, !!selectedResult && !selectedResult.reviewedBy, selectedResult?.uploadedAt)
  // Só lê quem não tem cargo que decide: o CURATOR, sozinho ou junto de um
  // SENDER (que envia, mas não aprova). Com CHECKER na lista, decide. A filial
  // também decide: o back-end só devolve a ela os documentos que ela enviou.
  const { canValidateExams, isFilial } = usePermissions()
  const isReadOnly = !canValidateExams && !isFilial
  const {
    options: clinicOptions,
    loading: clinicOptionsLoading,
    error: clinicOptionsError,
    enabled: canFilterByClinic,
  } = useClinicOptions()

  useEffect(() => {
    if (!canFilterByClinic) setClinicFilter("all")
  }, [canFilterByClinic, setClinicFilter])

  useEffect(() => {
    if (clinicOptionsError) toast.error("Não foi possível carregar o filtro de clínicas.")
  }, [clinicOptionsError])

  // Spinner só no primeiro carregamento: desmontar a tabela em refetches de busca
  // perderia o texto digitado nos filtros (que vivem no estado interno da tabela).
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  useEffect(() => {
    if (!loading) setHasLoadedOnce(true)
  }, [loading])
  const dbResults = useMemo(() => documents.map(documentToProcessResult), [documents])

  /**
   * As linhas da tabela derivam de `dbResults` por `useMemo`, não por um
   * `useState` preenchido num `useEffect`.
   *
   * Com o estado intermediário, a tabela ficava um commit ATRÁS: logo depois de
   * um fetch havia um render pintado com as linhas antigas enquanto
   * `dbResults` já tinha as novas. Clicar nessa janela mandava um id que o
   * `find` abaixo não achava, e a tela simplesmente não abria — sem erro, sem
   * log. É a causa do "nem sempre abre" (STC-712). De quebra, some um render
   * inteiro da tabela a cada atualização.
   */
  const documentos = useMemo<DocumentoChecagem[]>(
    () =>
      dbResults.map((result) => ({
        id: result.id,
        clinicName: result.clinicName,
        cpf: result.cpf,
        paciente: result.patientName,
        dataUpload: new Date(result.uploadedAt).toISOString(),
        dataPrevisaoLiberacao: result.result.brmed_result?.data_previsao_liberacao || undefined,
        status:
          result.status === "pending_review"
            ? ("pendente" as const)
            : result.status === "rejected"
              ? ("rejeitado" as const)
              : ("aprovado" as const),
        dataProcessamento: result.reviewedAt ? new Date(result.reviewedAt).toISOString() : undefined,
        motivoRejeicao: result.rejectionReason,
        examesFaltantes: result.examesFaltantes,
        examesExtras: result.examesExtras,
        decisaoIA:
          result.reviewedBy
            ? undefined
            : (result.status as "approved" | "rejected" | "pending_review") === "pending_review"
              ? "rejected"
              : (result.status as "approved" | "rejected"),
        submittedBy: result.submittedBy,
        reenvio: result.result.reenvio,
        liberadoPeloMl: result.liberadoPeloMl,
      })),
    [dbResults],
  )

  // Espelho de `dbResults` para os handlers lerem sem entrar na lista de
  // dependências deles. É o que mantém `handleViewDetails` com identidade
  // estável mesmo quando a lista é recarregada — ver o comentário lá embaixo.
  const dbResultsRef = useRef(dbResults)
  dbResultsRef.current = dbResults

  const handleViewDocument = async (result: ProcessResult) => {
    if (documentPreviewLoading) return
    setDocumentPreviewLoading(true)
    try {
      const response = await authFetch(API_ENDPOINTS.DOCUMENT_VIEW(result.id))
      if (!response.ok) {
        const arquivado = await lerDocumentoArquivado(response)
        if (arquivado) {
          toast.info(mensagemDocumentoArquivado(arquivado), { duration: 10000 })
        } else {
          toast.error("Não foi possível abrir o documento.")
        }
        setDocumentPreviewLoading(false)
        return
      }
      const blob = await response.blob()
      const url = URL.createObjectURL(blob)
      setDocumentPreviewBlob(blob)
      setDocumentPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev)
        return url
      })
    } catch (error) {
      console.error("[CHECAGEM] Falha ao carregar o documento", error)
      toast.error("Falha ao carregar o documento.")
    } finally {
      setDocumentPreviewLoading(false)
    }
  }

  /**
   * Abre o diálogo que CONFIRMA a decisão e, de quebra, coleta o parecer.
   * Substitui os dois AlertDialogs que viviam dentro do modal de detalhes: o
   * parecer precisa aparecer ANTES da aprovação, e empilhar mais um diálogo
   * depois da confirmação daria três telas em sequência.
   *
   * Pausa o cronômetro de revisão. Sem isso, o tempo de preencher o parecer
   * entraria no `review_active_ms` e o painel de tempo de revisão daria um
   * salto sem explicação no dia do deploy — `fechar` guarda o acumulado, então
   * cancelar e voltar não perde nada (ver docs/tempo-de-revisao-desenho.md).
   */
  const solicitarDecisao = (decisao: "aprovado" | "rejeitado", encaminharMedico?: boolean) => {
    if (isReadOnly || !selectedResult) return
    const result = selectedResult
    reviewTimer.fechar(result.id)
    setFeedbackAlvo({
      documentId: result.id,
      paciente: result.patientName,
      cpf: result.cpf,
      modo: "decisao",
      decisao,
      ...(decisao === "aprovado" && encaminharMedico === false ? { encaminharMedico: false } : {}),
      ia: decisaoDaIA(result.result),
      exames: examesDoResultado(result.result),
    })
  }

  /** Avaliar a IA num documento JÁ decidido, pelo botão do modal de detalhes. */
  const abrirAvaliacao = (result: ProcessResult) => {
    if (isReadOnly) return
    setFeedbackAlvo({
      documentId: result.id,
      paciente: result.patientName,
      cpf: result.cpf,
      modo: "avaliacao",
      decisao: result.status === "approved" ? "aprovado" : "rejeitado",
      ia: decisaoDaIA(result.result),
      exames: examesDoResultado(result.result),
    })
  }

  /**
   * Fechar SEM decidir: devolve o cronômetro para onde estava e deixa o modal
   * de detalhes aberto atrás, para ele continuar de onde parou.
   */
  const fecharFeedback = () => {
    if (feedbackAlvo?.modo === "decisao") reviewTimer.abrir(feedbackAlvo.documentId)
    setFeedbackAlvo(null)
  }

  /**
   * Grava a decisão e o parecer — nesta ordem. O back-end recusa parecer de
   * documento sem decisão humana (409), então o parecer é coletado antes e
   * persistido depois. Lança se a decisão falhar: o diálogo continua aberto
   * com tudo marcado.
   */
  const confirmarDecisao = async ({ parecer, rejeicao, aprovacao }: DecisaoConfirmada) => {
    const alvo = feedbackAlvo
    if (!alvo) return
    if (alvo.decisao === "aprovado") await handleAprovar(alvo.documentId, aprovacao?.motivo, alvo.encaminharMedico)
    else await handleRejeitar(alvo.documentId, rejeicao)

    // Decisão gravada: fecha o diálogo e o modal de detalhes que ficou atrás.
    // Não passa por `fecharFeedback` de propósito — lá o cronômetro é religado,
    // o que aqui criaria um acumulador órfão num documento já decidido.
    setFeedbackAlvo(null)
    setSelectedResult(null)
    setDocumentPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev)
      return null
    })
    setDocumentPreviewBlob(null)

    // Sem toast de sucesso: o parecer agora vai em toda decisão, e o toast da
    // própria decisão já confirma o clique.
    try {
      const resposta = await authFetch(API_ENDPOINTS.DOCUMENT_FEEDBACK(alvo.documentId), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(parecer),
      })
      if (!resposta.ok) throw new Error(`HTTP ${resposta.status}`)
    } catch (error) {
      // A decisão já foi gravada: perder o parecer não pode desfazê-la nem
      // prender o revisor no diálogo.
      console.error("[CHECAGEM] Falha ao salvar o parecer", error)
      toast.error("A decisão foi registrada, mas o parecer não pôde ser salvo.")
    }
  }

  // `approvalReason` é opcional: o modal de decisão só manda texto quando o
  // revisor libera o que a IA rejeitou por motivo externo.
  // `encaminharMedico` false: aprovar sem encaminhar ao médico, só no documento que o ML liberou (11/12/2026). O
  // back-end confere de novo e recusa (422/409) se o ML não liberou ou se a sugestão está sendo recalculada.
  const handleAprovar = async (id: string, approvalReason?: string, encaminharMedico?: boolean) => {
    const reviewTiming = reviewTimer.encerrar(id)
    // Aberto pelo link fora da página carregada, o documento não está na lista: vale o que está no modal. Sem isto
    // a decisão ia só com quem revisou e quando, e o back-end substituía o payload inteiro (11/12/2026).
    const result = dbResults.find((r) => r.id === id) ?? (selectedResult?.id === id ? selectedResult : undefined)
    const approvalReasonValue = approvalReason?.trim() || ""
    const approvalReasonNormalized = approvalReasonValue.length ? approvalReasonValue : undefined

    updateProcessResultStatus(id, "approved", session?.user?.email || "revisor@grupobrmed.com.br", undefined, approvalReasonNormalized)

    const headers: Record<string, string> = { "Content-Type": "application/json" }

    try {
      const response = await authFetch(`${API_ENDPOINTS.DOCUMENTS}/${id}`, {
        method: "PATCH",
        headers,
        body: JSON.stringify({
          validation_status: "validated",
          approval_reason: approvalReasonNormalized,
          ...(encaminharMedico === false ? { encaminhar_medico: false } : {}),
          ...(reviewTiming ? { review_timing: reviewTiming } : {}),
          result_payload: {
            ...(result?.result || {}),
            reviewed_by: session?.user?.email || "revisor@grupobrmed.com.br",
            reviewed_at: new Date().toISOString(),
            approvalReason: approvalReasonNormalized,
          },
        }),
      })
      const text = await response.text().catch(() => "")
      console.info("[CHECAGEM] Resposta aprovação", { status: response.status, ok: response.ok, body: text })
      if (!response.ok && encaminharMedico === false) {
        // Recusado: nada foi gravado. O diálogo fica aberto, e o revisor pode aprovar encaminhando.
        let detalhe = "Não foi possível aprovar sem encaminhar ao médico."
        try {
          detalhe = JSON.parse(text)?.detail || detalhe
        } catch {}
        toast.error(detalhe)
        await refresh(true)
        throw new Error(detalhe)
      }
      await refresh(true)
    } catch (error) {
      console.error("[CHECAGEM] Falha ao aprovar documento", error)
      throw error
    }

    if (result) {
      const reviewerName = session?.user?.name || "um revisor"
      const mensagemJustificativa = approvalReasonNormalized ? ` Justificativa: ${approvalReasonNormalized}` : ""
      addNotification({
        type: "review_approved",
        title: "Documento Aprovado",
        message: `Seu documento do paciente ${result.patientName} foi aprovado por ${reviewerName}.${mensagemJustificativa}`,
        read: false,
        metadata: {
          documentId: id,
          cpf: result.cpf,
          reviewerEmail: session?.user?.email || "revisor@grupobrmed.com.br",
          approvalReason: approvalReasonNormalized,
        },
        variant: "success",
      })
    }

    toast.success("Documento aprovado")
  }

  /**
   * Rejeita sem motivo escrito: o campo "Motivo da rejeição" saiu do modal.
   * `rejection_reason` continua na tabela e segue sendo lido onde já existe —
   * o que foi gravado antes permanece como histórico —, mas rejeição nova não
   * grava mais texto ali.
   */
  /**
   * `rejeicao` é o motivo montado pelo modal: o texto que a clínica lê e os
   * códigos que o geraram. Vai também em `result_payload.rejectionReason`,
   * porque é dali que a tela lê primeiro (lib/document-mapper.ts).
   */
  const handleRejeitar = async (id: string, rejeicao?: DecisaoConfirmada["rejeicao"]) => {
    const reviewTiming = reviewTimer.encerrar(id)
    // Aberto pelo link fora da página carregada, o documento não está na lista: vale o que está no modal. Sem isto
    // a decisão ia só com quem revisou e quando, e o back-end substituía o payload inteiro (11/12/2026).
    const result = dbResults.find((r) => r.id === id) ?? (selectedResult?.id === id ? selectedResult : undefined)
    const motivo = rejeicao?.motivo.trim() || undefined
    updateProcessResultStatus(id, "rejected", session?.user?.email || "revisor@grupobrmed.com.br", motivo)

    const headers: Record<string, string> = { "Content-Type": "application/json" }

    try {
      const response = await authFetch(`${API_ENDPOINTS.DOCUMENTS}/${id}`, {
        method: "PATCH",
        headers,
        body: JSON.stringify({
          validation_status: "rejected",
          rejection_reason: motivo,
          rejection_codes: rejeicao?.codigos,
          ...(reviewTiming ? { review_timing: reviewTiming } : {}),
          result_payload: {
            ...(result?.result || {}),
            reviewed_by: session?.user?.email || "revisor@grupobrmed.com.br",
            reviewed_at: new Date().toISOString(),
            rejectionReason: motivo,
          },
        }),
      })
      const text = await response.text().catch(() => "")
      console.info("[CHECAGEM] Resposta rejeição", { status: response.status, ok: response.ok, body: text })
      await refresh(true)
    } catch (error) {
      console.error("[CHECAGEM] Falha ao rejeitar documento", error)
      throw error
    }

    if (result) {
      addNotification({
        type: "review_rejected",
        title: "Documento Rejeitado",
        message: `Seu documento do paciente ${result.patientName} foi rejeitado. Abra o documento para ver os exames apontados.`,
        read: false,
        metadata: {
          documentId: id,
          cpf: result.cpf,
          reviewerEmail: session?.user?.email || "revisor@grupobrmed.com.br",
        },
        variant: "error",
      })
    }

    toast.error("Documento rejeitado")
  }

  /**
   * Abre o prontuário clicado.
   *
   * `useCallback` com dependências vazias não é microotimização: a tabela monta
   * as colunas num `useMemo` que depende desta função
   * (`components/checagem-table.tsx`). Enquanto ela nascia nova a cada render,
   * as colunas eram refeitas a cada render e o TanStack recriava as células —
   * ou seja, o `<tr>` sob o cursor podia ser trocado ENTRE o `mousedown` e o
   * `mouseup`. O browser só emite `click` quando os dois caem no mesmo
   * elemento, então o clique sumia. (É a mesma falha que o botão "Ver" já
   * contornava usando `onPointerDown`.)
   *
   * Por isso a lista é lida de um ref: a função precisa enxergar sempre a
   * versão atual sem mudar de identidade quando a lista muda.
   */
  const handleViewDetails = useCallback((id: string) => {
    const result = dbResultsRef.current.find((r) => r.id === id)
    if (!result) {
      // Antes este caminho era um `return` mudo, e era ele que fazia a tela
      // "não abrir" sem deixar rastro. Se voltar a acontecer, agora aparece.
      console.warn("[CHECAGEM] Documento clicado não está mais na lista", { id })
      toast.error("Este documento saiu da lista. Atualize a página e tente de novo.")
      return
    }
    setDocumentPreviewUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev)
      return null
    })
    setDocumentPreviewBlob(null)
    setSelectedResult(result)
    reviewTimer.abrir(id)
  }, [reviewTimer])

  // Anterior e próximo na ordem da tabela. O cronômetro da revisão fecha o documento
  // que sai e abre o que entra, como se o revisor tivesse fechado e clicado no outro.
  const indiceAtual = selectedResult ? ordemVisivel.indexOf(selectedResult.id) : -1
  const irParaVizinho = useCallback(
    (delta: number) => {
      if (!selectedResult) return
      const id = ordemVisivel[ordemVisivel.indexOf(selectedResult.id) + delta]
      if (!id) return
      reviewTimer.fechar(selectedResult.id)
      handleViewDetails(id)
    },
    [selectedResult, ordemVisivel, reviewTimer, handleViewDetails],
  )

  // `?viewId=<id>` (o "Copiar link" do modal) abre o documento, esteja ele na
  // página carregada ou não. Fora da página, abre mesmo que ele não esteja na
  // fila da Checagem, como o Histórico faz.
  useDocumentoDoLink({
    carregando: loading,
    naPagina: (id) => documents.find((d) => d.id === id),
    abrir: (doc) => {
      setDocumentPreviewUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev)
        return null
      })
      setDocumentPreviewBlob(null)
      setSelectedResult(documentToProcessResult(doc))
      reviewTimer.abrir(doc.id)
    },
  })

  return (
    <>
      <div className="grid grid-cols-3 gap-4 mb-4">
        <div className="bg-gradient-to-br from-yellow-50 to-yellow-100 border border-yellow-200 rounded-lg p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <div>
              <div className="text-xs font-medium text-yellow-700 uppercase tracking-wide">Pendentes</div>
              <div className="text-3xl font-bold text-yellow-600 mt-1">{summaryCounts.pending_review}</div>
            </div>
            <div className="size-12 rounded-full bg-yellow-200 flex items-center justify-center">
              <svg className="size-6 text-yellow-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
          </div>
        </div>

        <div className="bg-gradient-to-br from-green-50 to-green-100 border border-green-200 rounded-lg p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <div>
              <div className="text-xs font-medium text-green-700 uppercase tracking-wide">Aprovados</div>
              <div className="text-3xl font-bold text-green-600 mt-1">{summaryCounts.approved}</div>
            </div>
            <div className="size-12 rounded-full bg-green-200 flex items-center justify-center">
              <svg className="size-6 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
          </div>
        </div>

        <div className="bg-gradient-to-br from-red-50 to-red-100 border border-red-200 rounded-lg p-4 shadow-sm">
          <div className="flex items-center justify-between">
            <div>
              <div className="text-xs font-medium text-red-700 uppercase tracking-wide">Rejeitados</div>
              <div className="text-3xl font-bold text-red-600 mt-1">{summaryCounts.rejected}</div>
            </div>
            <div className="size-12 rounded-full bg-red-200 flex items-center justify-center">
              <svg className="size-6 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10 14l2-2m0 0l2-2m-2 2l-2-2m2 2l2 2m7-2a9 9 0 11-18 0 9 9 0 0118 0z" />
              </svg>
            </div>
          </div>
        </div>
      </div>

      {!!error && (
        <div className="mb-4 border rounded-lg bg-red-50 border-red-200 p-3 text-red-700 text-sm">
          Falha ao carregar documentos da checagem: {error}
        </div>
      )}

      <div className="flex-1 min-h-0 bg-white rounded-lg p-6 shadow-sm overflow-hidden flex flex-col">
        {loading && !hasLoadedOnce ? (
          <div className="flex-1 flex items-center justify-center text-muted-foreground gap-3">
            <Loader2 className="size-4 animate-spin" />
            <span>Sincronizando documentos com o banco...</span>
          </div>
        ) : (
          <CheckagemTable
            documentos={documentos}
            onAprovar={handleAprovar}
            onRejeitar={(id) => handleRejeitar(id)}
            onViewDetails={handleViewDetails}
            onOrdemVisivel={setOrdemVisivel}
            serverPagination={{
              page,
              totalPages,
              onPageChange: setPage,
            }}
            serverSearch={{
              value: search,
              onChange: setSearch,
            }}
            serverStatus={{
              value: statusFilter,
              onChange: setStatusFilter,
            }}
            serverDate={{
              value: dataFilter,
              onChange: setDataFilter,
            }}
            serverClinic={
              canFilterByClinic
                ? {
                    value: clinicFilter,
                    onChange: setClinicFilter,
                    options: clinicOptions,
                    loading: clinicOptionsLoading,
                  }
                : undefined
            }
          />
        )}
      </div>
      <DocumentDetailsModalChecagem
        open={!!selectedResult}
        onOpenChange={(open) => {
          if (!open) {
            // Depois de uma decisão o encerrar() já levou o acumulador; aqui
            // só importa o caso de fechar a tela sem decidir.
            if (selectedResult) reviewTimer.fechar(selectedResult.id)
            setSelectedResult(null)
            setDocumentPreviewUrl((prev) => {
              if (prev) URL.revokeObjectURL(prev)
              return null
            })
            setDocumentPreviewBlob(null)
          }
        }}
        result={selectedResult}
        liberadoPeloMl={sugestaoDoMl.liberado}
        sugestaoMlCalculando={sugestaoDoMl.calculando}
        entreDocumentos={
          indiceAtual >= 0
            ? {
                posicao: indiceAtual + 1,
                total: ordemVisivel.length,
                onAnterior: indiceAtual > 0 ? () => irParaVizinho(-1) : undefined,
                onProximo: indiceAtual < ordemVisivel.length - 1 ? () => irParaVizinho(1) : undefined,
              }
            : undefined
        }
        onViewDocument={selectedResult ? () => handleViewDocument(selectedResult) : undefined}
        onAbrirPdfExterno={
          selectedResult ? () => reviewTimer.registrarPdfExterno(selectedResult.id) : undefined
        }
        // O documento da filial segue na Checagem central: se um checador decidiu
        // antes, o parecer é dele, e o back-end recusaria o da filial.
        onAvaliarIA={
          selectedResult &&
          !(isFilial && selectedResult.reviewedBy && selectedResult.reviewedBy !== session?.user?.email)
            ? () => abrirAvaliacao(selectedResult)
            : undefined
        }
        onSolicitarDecisao={solicitarDecisao}
        somenteLeitura={isReadOnly}
        documentUrl={documentPreviewUrl}
        documentBlob={documentPreviewBlob}
        documentLoading={documentPreviewLoading}
      />
      <FeedbackChecagemDialog
        alvo={feedbackAlvo}
        onClose={fecharFeedback}
        onConfirmarDecisao={confirmarDecisao}
      />
    </>
  )
}
