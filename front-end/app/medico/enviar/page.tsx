"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { ArrowLeft, Bell } from "lucide-react"
import { useSession } from "next-auth/react"
import { toast } from "sonner"
import { AppSidebar } from "@/components/app-sidebar"
import { DocumentBatchProcessor } from "@/components/document-batch-processor"
import { DocumentUploadZone } from "@/components/document-upload-zone"
import { NotificationBell } from "@/components/notification-bell"
import { NotificationCenter } from "@/components/notification-center"
import { ProcessProgressBar } from "@/components/process-progress-bar"
import { CONDUTA_ROLES, usePermissions } from "@/hooks/usePermissions";
import { RequireRole } from "@/components/require-role"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar"
import UserDropdown from "@/components/user-dropdown"
import type { FileWithPreview } from "@/hooks/use-file-upload"
import { useNotifications } from "@/hooks/use-notifications"
import { cn } from "@/lib/utils"
import type { DocumentProcessingResult } from "@/types/document-processing"

type Etapa = "envio" | "processando"

/**
 * "Enviar documento para conduta" (Anexar Prontuário do médico), no mesmo desenho do Anexar Prontuário: o médico envia o PDF e ele passa
 * pela mesma leitura e comparação do envio da clínica, mas não vai para a Checagem. Terminado o processamento, o
 * médico volta para a Conduta Médica filtrada nos enviados por médico, com o documento aberto para decidir
 * (`/medico?origem=medico&viewId=...`). O documento fica sem clínica e fora dos números das clínicas
 * (`origem: "medico"`; ver `_origem_do_envio` no back-end). ADMIN e MEDICO (`CONDUTA_ROLES`).
 */
export default function Page() {
  const router = useRouter()
  const { data: session } = useSession()
  const { somenteLeitura } = usePermissions()
  const {
    unreadCount,
    activeProcess,
    processingDocuments,
    setNotificationCenterOpen,
    progressBarMinimized,
    showProgressBar,
    clearProcessingState,
  } = useNotifications()
  const [etapa, setEtapa] = useState<Etapa>("envio")
  const [arquivos, setArquivos] = useState<FileWithPreview[]>([])
  const travaEnvioRef = useRef(false)

  const emAndamento = processingDocuments.some((doc) => !doc.error && doc.stage !== "completed")
  const falhou = etapa === "processando" && !emAndamento && processingDocuments.some((doc) => doc.error)

  // Envio em andamento (voltou para a página no meio dele): mostra o processamento.
  useEffect(() => {
    if (emAndamento) setEtapa("processando")
  }, [emAndamento])

  const enviar = (files: FileWithPreview[]) => {
    const devAuthBypass =
      process.env.NODE_ENV !== "production" && process.env.NEXT_PUBLIC_DEV_AUTH_BYPASS === "true"
    if (!session?.user?.email && !devAuthBypass) {
      toast.error("Sessão inválida. Faça login novamente para enviar documentos.")
      return
    }
    if (files.length === 0 || travaEnvioRef.current || emAndamento) return
    travaEnvioRef.current = true
    // Sem limpar, o processador veria o envio anterior já concluído e daria este por terminado antes de começar.
    clearProcessingState()
    setArquivos(files)
    setEtapa("processando")
  }

  const aoConcluir = useCallback(
    (resultados: DocumentProcessingResult[]) => {
      travaEnvioRef.current = false
      const documentoId = resultados.find((r) => r.document_id)?.document_id
      // Sem documento gravado é falha: fica aqui, com o erro do processamento e a opção de enviar de novo.
      if (!documentoId) return
      clearProcessingState()
      router.push(`/medico?origem=medico&viewId=${encodeURIComponent(documentoId)}`)
    },
    [clearProcessingState, router],
  )

  const recomecar = () => {
    clearProcessingState()
    setArquivos([])
    setEtapa("envio")
    travaEnvioRef.current = false
  }

  return (
    // Tela só de envio: o Auditor (STC-1374) não envia, então não entra nela.
    <RequireRole allowedRoles={CONDUTA_ROLES} permitido={!somenteLeitura}>
      <SidebarProvider>
        {activeProcess && <ProcessProgressBar process={activeProcess} />}
        <AppSidebar />
        <SidebarInset className="bg-sidebar group/sidebar-inset">
          <header className="flex h-16 shrink-0 items-center gap-2 px-4 md:px-6 lg:px-8 bg-sidebar text-sidebar-foreground relative before:absolute before:inset-y-3 before:-left-px before:w-px before:bg-gradient-to-b before:from-white/5 before:via-white/15 before:to-white/5 before:z-50">
            <SidebarTrigger className="-ms-2 text-sidebar-foreground hover:text-sidebar-foreground/70" />
            <h1 className="text-lg font-semibold">Enviar documento para conduta</h1>
            <div className="flex items-center gap-2 ml-auto">
              <NotificationBell
                unreadCount={unreadCount}
                hasActiveProcess={!!activeProcess}
                onClick={() => setNotificationCenterOpen(true)}
              />
              <UserDropdown />
            </div>
          </header>

          <div className="flex h-[calc(100svh-4rem)] bg-[hsl(240_5%_92.16%)] md:rounded-s-3xl md:group-peer-data-[state=collapsed]/sidebar-inset:rounded-s-none transition-all ease-in-out duration-300">
            <div className="flex-1 overflow-auto">
              <div
                className={cn(
                  "relative h-full p-6 md:p-8 lg:p-12 transition-all duration-500",
                  etapa === "envio" && "flex items-center justify-center",
                )}
              >
                {etapa === "envio" && (
                  // No canto superior esquerdo da área, no mesmo lugar do "Voltar" durante o processamento.
                  <Button
                    asChild
                    variant="ghost"
                    size="sm"
                    className="absolute top-6 left-6 md:top-8 md:left-8 lg:top-12 lg:left-12 gap-2"
                  >
                    <Link href="/medico">
                      <ArrowLeft className="size-4" />
                      Voltar para a Conduta Médica
                    </Link>
                  </Button>
                )}

                {etapa === "envio" && (
                  <div className="w-full max-w-4xl mx-auto space-y-6 animate-in fade-in slide-in-from-bottom-4 duration-500">
                    <div className="text-center space-y-2 mb-8">
                      <h2 className="text-3xl font-bold">Enviar documento para conduta</h2>
                      <p className="text-muted-foreground">
                        Envie o prontuário para receber a sugestão de conduta
                      </p>
                    </div>
                    <DocumentUploadZone onProcessFiles={enviar} disabled={emAndamento} />
                  </div>
                )}

                {etapa === "processando" && (
                  <div className="space-y-6 animate-in fade-in slide-in-from-right-4 duration-500">
                    <div className="flex items-center justify-between">
                      {/* O processamento segue em segundo plano (sino); o documento aparece na lista quando terminar. */}
                      <Button asChild variant="ghost" size="sm" className="gap-2">
                        <Link href="/medico">
                          <ArrowLeft className="size-4" />
                          Voltar para a Conduta Médica
                        </Link>
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={recomecar}
                        className="gap-2 text-destructive border-destructive/30 hover:border-primary hover:bg-primary hover:text-white"
                      >
                        Encerrar processo
                      </Button>
                    </div>

                    {progressBarMinimized && activeProcess && (
                      <Card className="p-6 border-2 border-dashed">
                        <div className="flex flex-col items-center text-center space-y-4">
                          <div className="size-12 rounded-full bg-primary/10 flex items-center justify-center">
                            <Bell className="size-6 text-primary animate-pulse" />
                          </div>
                          <div>
                            <h3 className="font-semibold text-lg mb-2">Processamento em Andamento</h3>
                            <p className="text-sm text-muted-foreground mb-4">
                              Ao terminar, o documento abre na Conduta Médica para você decidir.
                            </p>
                            <Button onClick={showProgressBar} variant="outline" size="sm">
                              Ver Progresso Aqui
                            </Button>
                          </div>
                        </div>
                      </Card>
                    )}

                    {falhou && (
                      <Card className="p-5 border border-red-200 bg-red-50 text-red-900">
                        <div className="space-y-2 text-sm">
                          <p className="font-semibold">Não foi possível validar o documento</p>
                          <p>O processamento falhou antes de o documento chegar à Conduta Médica. Envie de novo.</p>
                          <Button size="sm" variant="outline" onClick={recomecar}>
                            Enviar de novo
                          </Button>
                        </div>
                      </Card>
                    )}

                    <DocumentBatchProcessor
                      files={arquivos}
                      onComplete={aoConcluir}
                      submittedBy={session?.user?.email || undefined}
                      origem="medico"
                    />
                  </div>
                )}
              </div>
            </div>
          </div>
        </SidebarInset>
        <NotificationCenter />
      </SidebarProvider>
    </RequireRole>
  )
}
