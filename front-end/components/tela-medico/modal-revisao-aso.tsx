"use client"

import { usePermissions } from "@/hooks/usePermissions"
import { useEffect, useMemo, useRef, useState } from "react"
import { ChevronLeftIcon, ChevronRightIcon, Loader2 } from "lucide-react"
import { useNormalidade, type EstadoNormalidade } from "@/components/comparacao-detalhada"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogPortal, DialogTitle } from "@/components/ui/dialog"
import { carregarTextoDocumento, useLocalizacoes } from "@/hooks/use-localizacoes"
import { authFetch } from "@/lib/auth-fetch"
import { API_ENDPOINTS } from "@/lib/config"
import { montarAnalise } from "./documento-medico"
import { TelaMedico, type PdfDocumento } from "./tela-medico"
import { normalidadeJaLida } from "./use-normalidades-da-pagina"
import type {
  AcaoObrigatoria,
  Analise,
  ContextoTrabalhador,
  DecisaoMedico,
  DocumentoAprovado,
  ReferenciasCliente,
  SituacaoAso,
} from "./tipos"

type Sugestao = Pick<
  Analise,
  | "conduta_sugerida"
  | "motivo_sem_sugestao"
  | "versao_modelo"
  | "confianca_calibrada"
  | "prob_encaminhamento"
  | "caso_id"
  | "sugestao_id"
  | "regras_disparadas"
  | "especialidades_sugeridas"
  | "regras_manuais_do_caso"
  | "restricao_examinador"
  | "alteracoes_laudo"
> & {
  /** Trabalhador e ficha médica lidos pela conduta; null sem a resposta. */
  contexto_trabalhador: ContextoTrabalhador | null
  /** A exibição registrada no back-end: a decisão aponta para ela (o que o médico viu). */
  exibicao_id: number | null
  /** A última decisão gravada para o documento, para reabrir com o selo "Registrado". */
  decisao_registrada: SituacaoAso | null
  /** Empresa com regra própria de que o documento foi tomado (pelo CNPJ ou nome do ASO); null = Protocolo BR MED. */
  empresa: string | null
  /** O que não libera pelas regras da empresa ou pelo Protocolo BR MED (contrato v2 do ml-exams), em texto. */
  particularidades: string[]
  /** Exigência de regra (reter o ASO, inapto): mudar pede justificativa. */
  acao_obrigatoria: AcaoObrigatoria | null
  /** A referência da empresa ao lado da faixa do laudo; null no Protocolo BR MED. */
  referencias_cliente: ReferenciasCliente | null
  /** Auditor (STC-1374) num documento sem cálculo guardado: a abertura dele não calcula. */
  nao_calculada?: boolean
}

interface Particularidade {
  origem: "empresa" | "protocolo_brmed"
  exame: string
  motivo: string
  acoes: string[]
}

const ACAO: Record<string, string> = {
  inapto: "inapto",
  reter_aso: "reter o ASO",
  encaminhar: "encaminhar",
  avaliar_individualmente: "avaliar individualmente",
  comunicado: "comunicar a empresa",
}

function textoParticularidade(p: Particularidade): string {
  const origem = p.origem === "protocolo_brmed" ? "Protocolo BR MED · " : ""
  return `${origem}${p.exame}: ${p.motivo} (${p.acoes.map((a) => ACAO[a] ?? a).join(", ")})`
}

const SEM_SUGESTAO_CARREGADA: Sugestao = {
  conduta_sugerida: null,
  motivo_sem_sugestao: null,
  versao_modelo: "",
  confianca_calibrada: false,
  prob_encaminhamento: null,
  caso_id: null,
  sugestao_id: null,
  exibicao_id: null,
  decisao_registrada: null,
  empresa: null,
  particularidades: [],
  acao_obrigatoria: null,
  referencias_cliente: null,
  regras_disparadas: [],
  especialidades_sugeridas: [],
  regras_manuais_do_caso: [],
  restricao_examinador: null,
  alteracoes_laudo: [],
  contexto_trabalhador: null,
}

/** Quanto o médico fica no documento antes de a sugestão ser pedida (passar pelas setas não pede). */
const ESPERA_ANTES_DA_CONDUTA_MS = 350

/**
 * As condutas já trazidas (prévia da lista ou abertura), para o modal abrir com elas na hora em vez de "Calculando a
 * sugestão...". Valem enquanto a página está aberta; a abertura ainda pede a atual por trás (10/12/2026).
 */
const condutasJaCarregadas = new Map<string, Sugestao>()
const previasPedidas = new Set<string>()
// Prévias ao mesmo tempo: a página tem ~10 documentos e cada prévia lê só o que está guardado.
const PREVIAS_EM_PARALELO = 3

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function paraSugestao(dados: any): Sugestao {
  return {
    conduta_sugerida: dados.conduta_sugerida ?? null,
    motivo_sem_sugestao: dados.motivo_sem_sugestao ?? null,
    versao_modelo: dados.versao_modelo ?? "",
    confianca_calibrada: !!dados.confianca_calibrada,
    prob_encaminhamento: typeof dados.prob_encaminhamento === "number" ? dados.prob_encaminhamento : null,
    caso_id: typeof dados.caso_id === "string" ? dados.caso_id : null,
    sugestao_id: typeof dados.sugestao_id === "number" ? dados.sugestao_id : null,
    exibicao_id: typeof dados.exibicao_id === "number" ? dados.exibicao_id : null,
    decisao_registrada: dados.decisao_registrada?.situacao_aso ?? null,
    empresa: dados.empresa?.nome ?? dados.empresa?.id ?? null,
    particularidades: Array.isArray(dados.particularidades)
      ? (dados.particularidades as Particularidade[]).map(textoParticularidade)
      : [],
    acao_obrigatoria: dados.acao_obrigatoria?.situacao_aso ? (dados.acao_obrigatoria as AcaoObrigatoria) : null,
    referencias_cliente:
      dados.referencias_cliente?.empresa && Array.isArray(dados.referencias_cliente.regras)
        ? (dados.referencias_cliente as ReferenciasCliente)
        : null,
    regras_disparadas: Array.isArray(dados.regras_disparadas) ? dados.regras_disparadas : [],
    especialidades_sugeridas: Array.isArray(dados.especialidades_sugeridas) ? dados.especialidades_sugeridas : [],
    regras_manuais_do_caso: Array.isArray(dados.regras_manuais_do_caso) ? dados.regras_manuais_do_caso : [],
    restricao_examinador: typeof dados.restricao_examinador === "string" ? dados.restricao_examinador : null,
    alteracoes_laudo: Array.isArray(dados.alteracoes_laudo) ? dados.alteracoes_laudo : [],
    contexto_trabalhador: dados.contexto && Array.isArray(dados.contexto.ficha_medica)
      ? (dados.contexto as ContextoTrabalhador)
      : null,
  }
}

/**
 * A lista do médico pede a conduta já guardada dos documentos da página (`?previa=true`): sem calcular nada e sem
 * registrar exibição. Documento sem cálculo fica de fora e mostra "Calculando" na primeira abertura, como antes.
 */
export function preCarregarCondutas(ids: string[]): void {
  const faltam = ids.filter((id) => !condutasJaCarregadas.has(id) && !previasPedidas.has(id))
  faltam.forEach((id) => previasPedidas.add(id))
  let proxima = 0
  const seguir = (): Promise<void> => {
    if (proxima >= faltam.length) return Promise.resolve()
    const id = faltam[proxima++]
    return authFetch(`${API_ENDPOINTS.DOCUMENT_CONDUTA_SUGERIDA(id)}?previa=true`)
      .then(async (resposta) => {
        if (!resposta.ok) return
        const dados = await resposta.json()
        // A abertura pode ter chegado antes: a dela é a atual e vale mais que a prévia.
        if (dados?.guardado !== false && !condutasJaCarregadas.has(id)) condutasJaCarregadas.set(id, paraSugestao(dados))
      })
      .catch(() => undefined)
      .finally(() => previasPedidas.delete(id))
      .then(seguir)
  }
  for (let k = 0; k < PREVIAS_EM_PARALELO; k++) void seguir()
}

/**
 * A conduta sugerida pelo modelo (`GET /v1/documents/{id}/conduta-sugerida`). Com a prévia da lista (ou de uma
 * abertura anterior), a tela abre com ela na hora; a chamada normal, pedida depois de o médico parar no documento,
 * registra a exibição e traz a atual. null só quando não há nada guardado ainda.
 */
function useCondutaSugerida(documentoId: string | null): Sugestao | null {
  const [sugestao, setSugestao] = useState<Sugestao | null>(() =>
    documentoId ? condutasJaCarregadas.get(documentoId) ?? null : null,
  )
  useEffect(() => {
    const jaCarregada = documentoId ? condutasJaCarregadas.get(documentoId) ?? null : null
    setSugestao(jaCarregada)
    if (!documentoId) return
    let ativo = true
    const controle = new AbortController()
    // Pedido só depois de o médico parar no documento: passando pelas setas, cada GET gravava uma exibição na
    // trilha e podia disparar o cálculo da conduta de um documento que ele nem olhou.
    const buscar = () => authFetch(API_ENDPOINTS.DOCUMENT_CONDUTA_SUGERIDA(documentoId), { signal: controle.signal })
      .then(async (resposta) => {
        if (!resposta.ok) throw new Error(String(resposta.status))
        const dados = await resposta.json()
        if (!ativo) return
        // Só o Auditor recebe isto na abertura. Fora do cache: na próxima, o cálculo já pode existir.
        if (dados?.guardado === false) {
          setSugestao({
            ...SEM_SUGESTAO_CARREGADA,
            nao_calculada: true,
            decisao_registrada: dados.decisao_registrada?.situacao_aso ?? null,
          })
          return
        }
        const atual = paraSugestao(dados)
        condutasJaCarregadas.set(documentoId, atual)
        setSugestao(atual)
      })
      .catch(() => {
        // Rota ou modelo fora do ar: fica a que já estava na tela; sem ela, a mensagem de indisponível.
        if (ativo) setSugestao(jaCarregada ?? SEM_SUGESTAO_CARREGADA)
      })
    const espera = window.setTimeout(() => buscar(), ESPERA_ANTES_DA_CONDUTA_MS)
    return () => {
      ativo = false
      window.clearTimeout(espera)
      controle.abort()
    }
  }, [documentoId])
  return sugestao
}

/** Anterior e próximo na ordem da lista; `onAnterior`/`onProximo` ausentes = ponta da lista. */
export interface EntreDocumentos {
  posicao: number
  total: number
  onAnterior?: () => void
  onProximo?: () => void
}

interface ModalRevisaoAsoProps {
  documento: DocumentoAprovado | null
  onOpenChange: (open: boolean) => void
  /** Setas para o documento anterior e o próximo da lista. Sem isto (aberto por link), não aparecem. */
  entreDocumentos?: EntreDocumentos
  decisaoRegistrada?: SituacaoAso | null
  onRegistrar?: (decisao: DecisaoMedico) => void
}

/** O PDF do documento, baixado uma vez por abertura do modal. */
function usePdf(documentoId: string | null): PdfDocumento | null {
  const [pdf, setPdf] = useState<PdfDocumento | null>(null)
  useEffect(() => {
    setPdf(null)
    if (!documentoId) return
    let ativo = true
    let url: string | null = null
    const controle = new AbortController()
    // O PDF (alguns passam de 9 MB) só desce quando o médico para no documento, como a conduta: passando pelas
    // setas, cada documento baixava o arquivo inteiro e os downloads disputavam a banda com a sugestão do próximo.
    // Trocar de documento cancela o que ainda está descendo.
    const baixar = () => authFetch(API_ENDPOINTS.DOCUMENT_VIEW(documentoId), { signal: controle.signal })
      .then(async (resposta) => {
        if (!resposta.ok) throw new Error(String(resposta.status))
        const blob = await resposta.blob()
        if (!ativo) return
        url = URL.createObjectURL(blob)
        setPdf({ blob, url, carregarTexto: () => carregarTextoDocumento(documentoId) })
      })
      .catch(() => {
        // Arquivado ou fora do ar: a tela avisa no lugar do documento.
        if (ativo) setPdf({ blob: null, url: null, carregarTexto: async () => null })
      })
    const espera = window.setTimeout(() => void baixar(), ESPERA_ANTES_DA_CONDUTA_MS)
    return () => {
      ativo = false
      window.clearTimeout(espera)
      controle.abort()
      if (url) URL.revokeObjectURL(url)
    }
  }, [documentoId])
  return pdf
}

/**
 * Abre a Revisão do ASO por cima da lista, como o modal de detalhes da
 * Checagem. Usa o `DialogContent` do app (que solta o clique ao fechar), mas
 * sem a caixa dele: quem desenha o cartão, o espaço em volta e o X é a tela do
 * protótipo. Por isso o X padrão do Dialog fica escondido.
 *
 * Monta a análise com o que já existe: o documento aprovado, a leitura de
 * normalidade pela faixa do laudo, a posição dos exames no PDF e a conduta
 * sugerida pelo modelo.
 */
export function ModalRevisaoAso({
  documento,
  onOpenChange,
  entreDocumentos,
  decisaoRegistrada,
  onRegistrar,
}: ModalRevisaoAsoProps) {
  const id = documento?.documento_id ?? null
  const aberto = !!documento
  // O documento aberto alarga o cartão: as setas de fora vão para a nova borda.
  const [documentoAberto, setDocumentoAberto] = useState(false)

  // ← e → vão ao documento anterior e ao próximo, como na Checagem. Não valem enquanto o médico digita ou escolhe
  // a conduta (as setas andam entre as opções), com outro diálogo aberto ou com tecla de apoio.
  const entreDocumentosRef = useRef(entreDocumentos)
  entreDocumentosRef.current = entreDocumentos
  useEffect(() => {
    if (!aberto) return
    const aoTeclar = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return
      const alvo = e.target as HTMLElement | null
      if (alvo?.closest("input, textarea, select, [contenteditable='true'], [role='slider']")) return
      if (document.querySelectorAll("[role='dialog']").length > 1) return
      const nav = entreDocumentosRef.current
      const ir = e.key === "ArrowLeft" ? nav?.onAnterior : nav?.onProximo
      if (!ir) return
      e.preventDefault()
      ir()
    }
    window.addEventListener("keydown", aoTeclar)
    return () => window.removeEventListener("keydown", aoTeclar)
  }, [aberto])
  // A leitura que a lista já trouxe abre o modal na hora; sem ela (link direto), a rota.
  const lida = id ? normalidadeJaLida(id) : undefined
  const normalidadeDaRota = useNormalidade(lida === undefined ? id : null)
  const normalidade: EstadoNormalidade = useMemo(
    () =>
      lida === undefined
        ? normalidadeDaRota
        : lida
          ? { fase: "pronta", porExame: lida.porExame, encontrados: lida.encontrados }
          : { fase: "indisponivel" },
    [lida, normalidadeDaRota],
  )
  const localizacoes = useLocalizacoes(id)
  const pdf = usePdf(id)
  const sugestaoCarregada = useCondutaSugerida(id)
  // A tela não espera a sugestão: logo depois da aprovação a fila ainda a calcula (até ~30 s, com a ficha e o
  // ml-exams), e os exames já estão prontos. O bloco da sugestão mostra "Calculando" até ela chegar.
  const condutaCarregando = sugestaoCarregada === null
  const sugestao = sugestaoCarregada ?? SEM_SUGESTAO_CARREGADA

  const analise = useMemo(() => {
    if (!documento || normalidade.fase === "carregando") return null
    const pronta = normalidade.fase === "pronta" ? normalidade : null
    const base = montarAnalise(documento, pronta?.porExame ?? null, localizacoes.porExame, pronta?.encontrados)
    return {
      ...base,
      contexto: {
        ...base.contexto,
        empresa: base.contexto.empresa ?? sugestao.empresa,
        particularidades: sugestao.particularidades,
        // Trabalhador e ficha médica: lidos pela conduta no próprio documento (09/12/2026).
        ...(sugestao.contexto_trabalhador
          ? {
              funcao: base.contexto.funcao ?? sugestao.contexto_trabalhador.funcao,
              tipo_exame: base.contexto.tipo_exame ?? sugestao.contexto_trabalhador.tipo_exame,
              atividades_criticas: sugestao.contexto_trabalhador.atividades_criticas,
              riscos: sugestao.contexto_trabalhador.riscos,
              ficha_medica: sugestao.contexto_trabalhador.ficha_medica,
            }
          : {}),
      },
      contexto_disponivel: sugestao.contexto_trabalhador ? true : base.contexto_disponivel,
      conduta_sugerida: sugestao.conduta_sugerida,
      motivo_sem_sugestao: sugestao.motivo_sem_sugestao,
      acao_obrigatoria: sugestao.acao_obrigatoria,
      referencias_cliente: sugestao.referencias_cliente,
      regras_disparadas: sugestao.regras_disparadas,
      especialidades_sugeridas: sugestao.especialidades_sugeridas,
      regras_manuais_do_caso: sugestao.regras_manuais_do_caso,
      restricao_examinador: sugestao.restricao_examinador,
      alteracoes_laudo: sugestao.alteracoes_laudo,
      versao_modelo: sugestao.versao_modelo,
      confianca_calibrada: sugestao.confianca_calibrada,
      prob_encaminhamento: sugestao.prob_encaminhamento,
      caso_id: sugestao.caso_id,
      sugestao_id: sugestao.sugestao_id,
    }
  }, [documento, normalidade, localizacoes.porExame, sugestao])

  // Auditor (STC-1374): abre a revisão do ASO sem registrar a decisão.
  const { somenteLeitura } = usePermissions()

  /** Grava a decisão no back-end (trilha de auditoria) antes de marcar como registrada. */
  const registrar = async (decisao: DecisaoMedico): Promise<boolean> => {
    if (!documento) return false
    const resposta = await authFetch(API_ENDPOINTS.DOCUMENT_CONDUTA_DECISAO(documento.documento_id), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...decisao, exibicao_id: sugestao.exibicao_id ?? null }),
    })
    if (!resposta.ok) return false
    onRegistrar?.(decisao)
    return true
  }

  return (
    <Dialog open={!!documento} onOpenChange={onOpenChange}>
      <DialogContent
        aria-describedby={undefined}
        className="block !w-screen !h-svh !max-w-none !max-h-none p-0 gap-0 border-0 rounded-none bg-transparent shadow-none overflow-hidden [&>button:last-child]:hidden"
        // As setas ficam fora do conteúdo, por cima da margem escura: clicar nelas não fecha a revisão.
        onInteractOutside={(e) => {
          if ((e.target as HTMLElement | null)?.closest?.("[data-nav-documento]")) e.preventDefault()
        }}
      >
        {documento && analise ? (
          <TelaMedico
            key={documento.documento_id}
            analise={analise}
            paciente={documento.paciente_nome}
            pdf={pdf}
            onFechar={() => onOpenChange(false)}
            decisaoRegistrada={decisaoRegistrada ?? sugestao.decisao_registrada ?? null}
            posicaoNaLista={entreDocumentos ? `${entreDocumentos.posicao} de ${entreDocumentos.total}` : undefined}
            condutaCarregando={condutaCarregando}
            condutaFalhou={sugestaoCarregada === SEM_SUGESTAO_CARREGADA}
            condutaNaoCalculada={!!sugestaoCarregada?.nao_calculada}
            onRegistrar={registrar}
            somenteLeitura={somenteLeitura}
            onDocumentoAberto={setDocumentoAberto}
          />
        ) : (
          // Enquanto a leitura de normalidade chega: a tela abriria sem os
          // valores e mudaria os "Pontos de atenção" na frente do médico. A
          // sugestão não segura a tela: ela carrega à parte.
          <div
            className="flex h-full items-center justify-center"
            onClick={(e) => {
              if (e.target === e.currentTarget) onOpenChange(false)
            }}
          >
            <DialogTitle className="sr-only">Revisão do ASO</DialogTitle>
            <div className="flex items-center gap-2 rounded-lg bg-white px-5 py-4 text-sm text-muted-foreground shadow">
              <Loader2 className="size-4 animate-spin" />
              Lendo os exames do documento...
            </div>
          </div>
        )}
      </DialogContent>
      {documento && entreDocumentos && (
        <DialogPortal>
          {/* Fora do conteúdo, na faixa dos lados. Em tela estreita (até 1100 px) o cartão ocupa tudo: ficam só as
              teclas ← e →. O `pointer-events-auto` porque o Radix desliga o clique no <body> com o modal aberto. */}
          {[
            { lado: "left" as const, Icone: ChevronLeftIcon, acao: entreDocumentos.onAnterior, rotulo: "Documento anterior", dica: "Documento anterior (←)" },
            { lado: "right" as const, Icone: ChevronRightIcon, acao: entreDocumentos.onProximo, rotulo: "Próximo documento", dica: "Próximo documento (→)" },
          ].map(({ lado, Icone, acao, rotulo, dica }) => (
            <Button
              key={lado}
              data-nav-documento
              type="button"
              variant="secondary"
              size="icon"
              className="pointer-events-auto fixed top-1/2 z-[60] size-11 -translate-y-1/2 rounded-full shadow-lg transition-[left,right] duration-[250ms] disabled:opacity-30 max-[1100px]:!hidden"
              // Na faixa de 76px ao lado do cartão (`.tm.com-setas .shell`), que alarga com o documento aberto.
              style={{ [lado]: `max(18px, calc((100vw - ${documentoAberto ? 1952 : 1432}px) / 2 + 18px))` }}
              disabled={!acao}
              onClick={acao}
              aria-label={rotulo}
              title={dica}
            >
              <Icone className="size-6" />
            </Button>
          ))}
        </DialogPortal>
      )}
    </Dialog>
  )
}
