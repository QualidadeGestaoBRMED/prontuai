"use client"

import { Suspense, useEffect, useMemo, useRef, useState } from "react"
import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { UploadIcon } from "lucide-react"
import { toast } from "sonner"
import { AppSidebar } from "@/components/app-sidebar"
import { NotificationBell } from "@/components/notification-bell"
import { NotificationCenter } from "@/components/notification-center"
import { RequireRole } from "@/components/require-role"
import { paraDocumentoAprovado } from "@/components/tela-medico/documento-medico"
import { ListaAnalises } from "@/components/tela-medico/lista-analises"
import { ModalRevisaoAso } from "@/components/tela-medico/modal-revisao-aso"
import type { DocumentoAprovado, SituacaoAso } from "@/components/tela-medico/tipos"
import type { DocumentApi } from "@/types/document"
import { Button } from "@/components/ui/button"
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar"
import UserDropdown from "@/components/user-dropdown"
import { useClinicOptions } from "@/hooks/use-clinic-options"
import { type FiltroOrigem, useDocumentsPaged } from "@/hooks/use-documents-paged"
import { useDocumentoDoLink } from "@/hooks/use-documento-do-link"
import { useNotifications } from "@/hooks/use-notifications"

/**
 * Tela do médico: a lista dos documentos que um revisor aprovou na Checagem
 * (fila `medico`) e, ao clicar, a Revisão do ASO em modal, como na Checagem. O
 * fluxo é clínica envia → revisor aprova → médico decide; rejeitado e o
 * aprovado só pela IA não chegam aqui. O documento que o próprio médico envia
 * ("Enviar documento para conduta", `/medico/enviar`) entra direto, sem Checagem. A normalidade é a leitura que já existe;
 * a sugestão de conduta ainda não (a API não existe), e a decisão fica só na
 * memória da página. ADMIN, MANAGER e MEDICO (`CONDUTA_ROLES`).
 */
/**
 * `?viewId=<id>` (o "Copiar link" da Revisão do ASO) abre o documento. À parte,
 * dentro de um `<Suspense>`, por causa do `useSearchParams`. Só abre o que está
 * na fila do médico: um documento ainda não aprovado pelo revisor não chega
 * aqui por link também; o enviado pelo médico, sim.
 */
function AbrirDoLink({
  documentos,
  carregando,
  onAbrir,
}: {
  documentos: DocumentApi[]
  carregando: boolean
  onAbrir: (documento: DocumentoAprovado) => void
}) {
  useDocumentoDoLink({
    carregando,
    naPagina: (id) => documentos.find((d) => d.id === id),
    abrir: (doc) => {
      const aprovadoPeloRevisor = doc.validation_status === "validated" && !!doc.reviewed_by
      if (!aprovadoPeloRevisor && doc.origem !== "medico") {
        toast.error("Este documento não está na Conduta Médica: ele ainda não foi aprovado por um revisor.")
        return
      }
      onAbrir(paraDocumentoAprovado(doc))
    },
  })
  return null
}

/**
 * `?origem=medico` (o fim do envio em "Enviar documento para conduta") abre a lista já filtrada nos enviados pelo médico,
 * junto com o `?viewId=` do documento enviado. Aplicado uma vez: depois o filtro é do médico.
 */
function OrigemDoLink({ onOrigem }: { onOrigem: (origem: FiltroOrigem) => void }) {
  const origem = useSearchParams().get("origem")
  const aplicadoRef = useRef(false)
  useEffect(() => {
    if (aplicadoRef.current) return
    aplicadoRef.current = true
    if (origem === "medico" || origem === "checagem") onOrigem(origem)
  }, [origem, onOrigem])
  return null
}

export default function Page() {
  const { unreadCount, activeProcess, setNotificationCenterOpen } = useNotifications()
  const [selecionada, setSelecionada] = useState<DocumentoAprovado | null>(null)
  const [decisoes, setDecisoes] = useState<Record<string, SituacaoAso>>({})
  // Tamanho da página = linhas que cabem no bloco da tabela (medido pela lista); 10 até a primeira medida.
  // null até a lista medir quantas linhas cabem: a primeira busca já sai com o tamanho certo.
  const [linhasPorPagina, setLinhasPorPagina] = useState<number | null>(null)
  // 30 s, não os 7 s padrão: a lista só muda quando chega aprovado novo, e a decisão do próprio médico já aparece
  // na hora (estado `decisoes` + refresh ao registrar). Pendentes e Histórico nem atualizam sozinhos.
  const fila = useDocumentsPaged({ queue: "medico", pageSize: linhasPorPagina, refreshIntervalMs: 30000 })
  const clinicas = useClinicOptions()
  const documentos = useMemo(() => fila.documents.map(paraDocumentoAprovado), [fila.documents])
  // Anterior e próximo na ordem da lista (a página carregada, com busca e filtros), como na Checagem. Aberto por
  // link, fora da lista, o documento fica sem setas.
  const [ordemVisivel, setOrdemVisivel] = useState<string[]>([])
  const indiceAtual = selecionada ? ordemVisivel.indexOf(selecionada.documento_id) : -1
  const irPara = (indice: number) => {
    const doc = documentos.find((d) => d.documento_id === ordemVisivel[indice])
    if (doc) setSelecionada(doc)
  }
  const entreDocumentos =
    indiceAtual >= 0
      ? {
          posicao: indiceAtual + 1,
          total: ordemVisivel.length,
          onAnterior: indiceAtual > 0 ? () => irPara(indiceAtual - 1) : undefined,
          onProximo: indiceAtual < ordemVisivel.length - 1 ? () => irPara(indiceAtual + 1) : undefined,
        }
      : undefined

  return (
    <RequireRole allowedRoles={["ADMIN", "MANAGER", "MEDICO"]}>
      <SidebarProvider>
        <AppSidebar />
        <SidebarInset className="bg-sidebar group/sidebar-inset min-w-0">
          <header className="flex h-16 shrink-0 items-center gap-2 px-4 md:px-6 lg:px-8 bg-sidebar text-sidebar-foreground relative before:absolute before:inset-y-3 before:-left-px before:w-px before:bg-gradient-to-b before:from-white/5 before:via-white/15 before:to-white/5 before:z-50">
            <SidebarTrigger className="-ms-2 text-sidebar-foreground hover:text-sidebar-foreground/70" />
            <h1 className="text-lg font-semibold">Conduta Médica</h1>
            <div className="flex items-center gap-2 ml-auto">
              <NotificationBell
                unreadCount={unreadCount}
                hasActiveProcess={!!activeProcess}
                onClick={() => setNotificationCenterOpen(true)}
              />
              <UserDropdown />
            </div>
          </header>

          <div className="flex flex-col h-[calc(100svh-4rem)] bg-[hsl(240_5%_92.16%)] md:rounded-s-3xl md:group-peer-data-[state=collapsed]/sidebar-inset:rounded-s-none transition-all ease-in-out duration-300">
            <div className="flex-1 min-h-0 flex flex-col gap-4 p-4 md:p-6 lg:p-8 overflow-hidden">
              {/* O médico envia um documento pelo mesmo fluxo da clínica, sem Checagem: ele cai direto nesta lista. */}
              <div className="flex shrink-0 justify-end">
                <Button asChild>
                  <Link href="/medico/enviar">
                    <UploadIcon aria-hidden="true" />
                    Validar outro documento
                  </Link>
                </Button>
              </div>
              <ListaAnalises
                documentos={documentos}
                carregando={fila.loading || linhasPorPagina === null}
                erro={fila.error}
                decisoes={decisoes}
                onAbrir={setSelecionada}
                onBuscar={fila.setSearch}
                data={{ value: fila.dataFilter, onChange: fila.setDataFilter }}
                origem={{ value: fila.origemFilter, onChange: fila.setOrigemFilter }}
                situacao={{ value: fila.situacaoFilter, onChange: fila.setSituacaoFilter }}
                clinica={{
                  value: fila.clinicFilter,
                  onChange: fila.setClinicFilter,
                  options: clinicas.options,
                  loading: clinicas.loading,
                  enabled: clinicas.enabled,
                }}
                paginacao={{ page: fila.page, totalPages: fila.totalPages, onPageChange: fila.setPage }}
                onLinhasPorPagina={setLinhasPorPagina}
                onOrdemVisivel={setOrdemVisivel}
              />
            </div>
          </div>
        </SidebarInset>
        <NotificationCenter />
      </SidebarProvider>

      <Suspense fallback={null}>
        <OrigemDoLink onOrigem={fila.setOrigemFilter} />
        <AbrirDoLink documentos={fila.documents} carregando={fila.loading || linhasPorPagina === null} onAbrir={setSelecionada} />
      </Suspense>
      <ModalRevisaoAso
        documento={selecionada}
        onOpenChange={(open) => {
          if (!open) setSelecionada(null)
        }}
        decisaoRegistrada={selecionada ? (decisoes[selecionada.documento_id] ?? selecionada.decisao) : null}
        entreDocumentos={entreDocumentos}
        onRegistrar={(decisao) => {
          const id = selecionada?.documento_id
          const conduta = decisao.conduta_final.situacao_aso
          if (id && conduta) setDecisoes((d) => ({ ...d, [id]: conduta }))
          // A lista relê a decisão gravada (e o filtro Aguardando tira o documento decidido).
          void fila.refresh(true)
        }}
      />
    </RequireRole>
  )
}
