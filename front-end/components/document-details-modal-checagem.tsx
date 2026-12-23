"use client"

import { ReactNode, useEffect, useRef, useState } from "react"
import { format } from "date-fns"
import { ptBR } from "date-fns/locale"
import { AlertTriangleIcon, CheckIcon, UserXIcon, ChevronLeftIcon, ChevronRightIcon, XIcon, Download, Loader2, MessageSquareIcon } from "lucide-react"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogPortal,
  DialogTitle,
} from "@/components/ui/dialog"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"
import { Button } from "@/components/ui/button"
import { BotaoCopiarLink } from "@/components/botao-copiar-link"
import { Separator } from "@/components/ui/separator"
import { ScrollArea } from "@/components/ui/scroll-area"
import { FieldCheck, OutraPessoa, ProcessResult, TabelaComparacaoItem } from "@/types/process"
import type { ConferenciaDivergencia, DivergenciaPagina } from "@/types/localizacao"
import { ParametroLido } from "@/types/normalidade"
import { motivoDataAntiga, motivoDataDivergente, ordenarComparativo, soNaListaComoNaoEncontrado } from "@/components/exames-comparativo-table"
import { ComparacaoDetalhada, useNormalidade } from "@/components/comparacao-detalhada"
import { ControleNavegacao, Destaque, VisualizadorPdf } from "@/components/visualizador-pdf"
import { AvisoOrdemNaoAplicada, OrdemDasPaginas } from "@/components/ordem-das-paginas"
import { carregarTextoDocumento, useDivergenciasPagina, useLocalizacoes } from "@/hooks/use-localizacoes"
import {
  AvisoDivergencia,
  divergenciasAusentes,
  divergenciasDoCampo,
  nomesLidos,
  paginasDeOutraPessoa,
  rotuloPaginas,
  SeloOutraPessoa,
} from "@/components/divergencias-pagina"
import { Checkbox } from "@/components/ui/checkbox"
import { cn } from "@/lib/utils"
import { authFetch } from "@/lib/auth-fetch"
import { API_ENDPOINTS } from "@/lib/config"
import { AvisoDeReenvio, EnviosDoColaborador } from "@/components/envios-do-colaborador"
import { TagReenvio } from "@/components/tag-reenvio"
import { centralizarDepoisDoPdf } from "@/lib/rolagem"

// O que o destaque no PDF aponta: um exame (previsto no BRNET ou além do
// previsto) ou um campo da Checklist de Campos.
type Alvo = { tipo: "exame" | "campo"; nome: string }

/**
 * Item da Checklist de Campos. Com ocorrência no PDF, o item inteiro é o atalho
 * até ela — como a linha do exame na lista de exames; clicar de novo passa
 * para a próxima. Sem ocorrência (documento antigo, campo não encontrado), fica
 * como era.
 */
function ItemChecklist({
  children,
  localizavel,
  selecionado,
  onLocalizar,
  tom,
  extra,
}: {
  children: ReactNode
  localizavel: boolean
  selecionado: boolean
  onLocalizar: () => void
  /**
   * Fica à direita, fora do atalho do item: o selo de outra pessoa, que tem botões próprios (os números das
   * páginas) e não pode morar dentro de outro botão.
   */
  extra?: ReactNode
  /** Página de outra pessoa ainda não conferida: âmbar (nome) ou vermelho (CPF). */
  tom?: "ambar" | "vermelho"
}) {
  const corDoTom = tom === "vermelho" ? "border-red-300 bg-red-50/70" : tom === "ambar" ? "border-amber-300 bg-amber-50/70" : ""
  // Como a lista de exames: ao passar de campo em campo pelo botão do PDF, a
  // checklist rola até o campo em foco; o clique no próprio campo não rola.
  const botao = useRef<HTMLButtonElement>(null)
  const clicado = useRef(false)
  useEffect(() => {
    const doClique = clicado.current
    clicado.current = false
    if (!selecionado || doClique) return
    centralizarDepoisDoPdf(() => botao.current)
  }, [selecionado])
  if (!localizavel) {
    return (
      <div className={cn("flex items-center justify-between gap-2 rounded border px-3 py-2", corDoTom)}>
        {children}
        {extra}
      </div>
    )
  }
  if (extra) {
    return (
      <div
        className={cn(
          "flex items-center gap-2 rounded border pr-3 transition-colors",
          corDoTom,
          selecionado && "bg-cyan-50/70 text-primary shadow-[inset_2px_0_0_0_var(--primary)]",
        )}
      >
        <button
          ref={botao}
          type="button"
          onClick={() => {
            clicado.current = true
            onLocalizar()
          }}
          aria-pressed={selecionado}
          title="Ver no documento"
          className="flex min-w-0 flex-1 items-center justify-between gap-2 self-stretch rounded px-3 py-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
        >
          {children}
        </button>
        {extra}
      </div>
    )
  }
  return (
    <button
      ref={botao}
      type="button"
      onClick={() => {
        clicado.current = true
        onLocalizar()
      }}
      aria-pressed={selecionado}
      title="Ver no documento"
      className={cn(
        "flex items-center justify-between gap-2 rounded border px-3 py-2 text-left transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30",
        corDoTom,
        selecionado && "bg-cyan-50/70 text-primary shadow-[inset_2px_0_0_0_var(--primary)] hover:bg-cyan-50/70",
      )}
    >
      {children}
    </button>
  )
}

function ConteudoCampo({
  item,
  aviso,
  selo,
  detalhe,
}: {
  item: FieldCheck
  aviso?: ReactNode
  /** false: sem selo aqui (o item o mostra fora do botão, em `extra`). */
  selo?: ReactNode | false
  /** Segunda linha, embaixo do rótulo (o nome lido da outra pessoa). */
  detalhe?: ReactNode
}) {
  // ASO não encontrado é aviso (âmbar), não só um campo vazio: sem o ASO a conduta não se lê do documento.
  // Não muda o status nem a decisão; quem decide é o revisor.
  const avisoAso = item.field === "aso" && !item.found
  return (
    <>
      <span className="flex min-w-0 flex-col">
        <span className={cn("flex items-center gap-1.5 text-sm", avisoAso && "font-medium text-amber-800")}>
          {item.label}
          {aviso}
        </span>
        {detalhe}
      </span>
      {selo === false ? null : selo ?? (
      <Badge
        variant="secondary"
        title={avisoAso ? "O título do ASO (Atestado de Saúde Ocupacional) não foi encontrado no documento" : undefined}
        className={
          item.found
            ? "bg-emerald-100 text-emerald-700"
            : avisoAso
              ? "bg-amber-100 text-amber-800"
              : "bg-slate-100 text-slate-600"
        }
      >
        {item.found ? "Encontrado" : "Não encontrado"}
      </Badge>
      )}
    </>
  )
}

/**
 * Pessoa que não é o paciente, identificada no documento fora do laudo de
 * qualquer exame da tabela (STC-947) — título que o catálogo não conhece, ou
 * documento sem tabela. Quem está no laudo de um exame aparece na própria linha
 * do exame, como "Laudo de outra pessoa". Sem CPF (só o nome é diferente), o
 * aviso é o mais fraco "Nome diferente no documento": pode ser nome mal lido.
 */
function ConteudoOutraPessoa({ pessoa, comTabela }: { pessoa: OutraPessoa; comTabela: boolean }) {
  // Com a tabela de exames, o laudo de exame já tem aviso na linha do exame:
  // aqui ficam só as páginas fora dele. Sem tabela (consulta ao BRNET falhou),
  // vale tudo: os exames do laudo e as páginas.
  const paginas = comTabela && pessoa.exames?.length ? paginasForaDeExame(pessoa) : todasAsPaginas(pessoa)
  return (
    <>
      <span className="flex min-w-0 flex-col">
        <span className="text-sm">{pessoa.cpf ? "Dados de outra pessoa" : "Nome diferente no documento"}</span>
        <span className="text-xs text-yellow-600">
          {pessoa.nome}
          {pessoa.cpf ? ` · CPF ${pessoa.cpf}` : ""}
          {!comTabela && pessoa.exames?.length ? ` · laudo de ${pessoa.exames.join(", ")}` : ""}
          {paginas.length ? ` · ${paginas.length === 1 ? "página" : "páginas"} ${paginas.join(", ")}` : ""}
        </span>
      </span>
      <Badge variant="secondary" className="shrink-0 gap-1 bg-yellow-100 text-yellow-700">
        <AlertTriangleIcon className="size-3" />
        Conferir
      </Badge>
    </>
  )
}

function paginasForaDeExame(pessoa: OutraPessoa): number[] {
  return (pessoa.paginas_sem_exame ?? []).filter((p): p is number => typeof p === "number")
}

// Payload anterior a 06/11 não tem `paginas_sem_exame`: fica a primeira página.
function todasAsPaginas(pessoa: OutraPessoa): number[] {
  const paginas = paginasForaDeExame(pessoa)
  if (pessoa.pagina && !paginas.includes(pessoa.pagina)) paginas.unshift(pessoa.pagina)
  return paginas.sort((a, b) => a - b)
}

interface DocumentDetailsModalChecagemProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  result: ProcessResult | null
  /**
   * Pede à página que abra o diálogo de decisão. A confirmação (e o parecer
   * sobre a IA) mora lá: o parecer precisa aparecer ANTES da aprovação, e
   * empilhar mais um diálogo em cima deste daria três telas em sequência.
   */
  /**
   * `conferencia`: as páginas de outra pessoa que o revisor conferiu antes de aprovar (21/12/2026). Só vem na
   * aprovação de documento com página de outra pessoa; vai para a trilha, não muda a decisão.
   */
  onSolicitarDecisao?: (decisao: "aprovado" | "rejeitado", conferencia?: ConferenciaDivergencia[]) => void
  onViewDocument?: () => void
  /**
   * Anterior e próximo na ordem da lista. Sem isto (documento aberto por link, fora
   * da lista) as setas não aparecem. `onAnterior`/`onProximo` ausentes = ponta da lista.
   */
  entreDocumentos?: { posicao: number; total: number; onAnterior?: () => void; onProximo?: () => void }
  documentUrl?: string | null
  /**
   * O PDF já baixado. O visualizador lê os bytes daqui; a URL fica para o
   * "Abrir em nova aba". Ver `VisualizadorPdf`.
   */
  documentBlob?: Blob | null
  /** Avisa o cronômetro de revisão que o PDF foi aberto fora da aba. */
  onAbrirPdfExterno?: () => void
  documentLoading?: boolean
  /**
   * Abre o parecer sobre o acerto da IA de um documento JÁ decidido. Documento
   * pendente não recebe o botão: ali o parecer entra sozinho, logo depois da
   * decisão. Aqui é a segunda chance — para quem pulou na hora, ou mudou de
   * ideia depois de ver o documento de novo.
   */
  onAvaliarIA?: () => void
  /**
   * Papéis que acompanham a checagem sem decidir (hoje o CURATOR). Só esconde
   * os botões; o PATCH da decisão é barrado no back-end por `require_checker`.
   */
  somenteLeitura?: boolean
  /**
   * Auditor (STC-1374): mesmo em somente leitura, Aprovar, Rejeitar e Avaliar IA
   * aparecem e abrem o diálogo de feedback, que não deixa prosseguir.
   */
  verDecisao?: boolean
}

export function DocumentDetailsModalChecagem({
  open,
  onOpenChange,
  result,
  onSolicitarDecisao,
  onViewDocument,
  entreDocumentos,
  documentUrl,
  documentBlob,
  onAbrirPdfExterno,
  documentLoading,
  onAvaliarIA,
  somenteLeitura = false,
  verDecisao = false,
}: DocumentDetailsModalChecagemProps) {
  // Atalho "clicar no exame e ir até ele no PDF". Os hooks vêm antes do
  // `return null` abaixo: a ordem deles não pode depender de haver documento.
  const localizacoes = useLocalizacoes(open ? result?.id : null)
  // Em que página o CPF ou o nome não bate (11/12/2026): embaixo do campo, na Checklist.
  const divergencias = useDivergenciasPagina(open ? result?.id : null)
  // Conferência antes de aprovar (21/12/2026): com página de CPF ou nome de outra pessoa, o "Aprovar" abre um
  // cartão que pede para o revisor abrir a página e confirmar que é o mesmo paciente. Continua aviso: a IA não
  // decide, e rejeitar não pede nada. A conferência vale para o documento aberto e vai para a trilha na aprovação.
  const outraPessoa = paginasDeOutraPessoa(divergencias)
  const [conferindo, setConferindo] = useState(false)
  const [marcado, setMarcado] = useState(false)
  const [conferidoEm, setConferidoEm] = useState<string | null>(null)
  // Sobe a cada correção do revisor: a coluna Normalidade relê o documento com o valor corrigido.
  const [versaoNormalidade, setVersaoNormalidade] = useState(0)
  const normalidade = useNormalidade(open ? result?.id : null, versaoNormalidade)
  // O revisor corrige o valor que o OCR leu errado (10/12/2026). Vale na Checagem, na tela do médico e na conduta.
  const corrigirValor = async (
    parametro: ParametroLido,
    mudanca: { valor?: number | null; situacao?: "normal" | null },
  ): Promise<string | null> => {
    if (!result?.id) return "Documento indisponível."
    try {
      const resposta = await authFetch(API_ENDPOINTS.DOCUMENT_NORMALIDADE_CORRECAO(result.id), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ parametro: parametro.chave, ...mudanca }),
      })
      if (!resposta.ok) {
        const corpo = await resposta.json().catch(() => null)
        return typeof corpo?.detail === "string" ? corpo.detail : "Não foi possível salvar a correção."
      }
      setVersaoNormalidade((v) => v + 1)
      return null
    } catch {
      return "Não foi possível salvar a correção."
    }
  }
  // `parametro` quando o destaque é um valor da coluna Normalidade.
  const [destaque, setDestaque] = useState<
    (Destaque & { alvo: Alvo; indice: number; parametro?: string }) | null
  >(null)
  useEffect(() => {
    setDestaque(null)
    setConferindo(false)
    setMarcado(false)
  }, [result?.id])
  // Aba "Ordem das páginas" (STC-1347, só staging): aparece quando o envio reordenou o PDF. Ir a um
  // exame, campo ou página volta para o documento.
  const [vistaDocumento, setVistaDocumento] = useState<"documento" | "ordem">("documento")
  useEffect(() => setVistaDocumento("documento"), [result?.id])
  useEffect(() => {
    if (destaque) setVistaDocumento("documento")
  }, [destaque])

  // Ao passar de um documento para outro (setas), mostra um esqueleto por um instante: a
  // troca é imediata e, sem sinal, a revisora não percebe que a página mudou. O tempo é
  // curto de propósito: o esqueleto avisa a troca, não espera nenhum carregamento real.
  const [trocando, setTrocando] = useState(false)
  const idAnterior = useRef<string | undefined>(undefined)
  const conteudoRef = useRef<HTMLDivElement | null>(null)
  const idAtual = result?.id
  useEffect(() => {
    if (!open) {
      idAnterior.current = undefined
      setTrocando(false)
      return
    }
    const anterior = idAnterior.current
    idAnterior.current = idAtual
    if (!anterior || !idAtual || anterior === idAtual) return
    conteudoRef.current?.scrollTo({ top: 0 })
    setTrocando(true)
    const t = window.setTimeout(() => setTrocando(false), TROCA_MS)
    return () => window.clearTimeout(t)
  }, [open, idAtual])

  // Setas do teclado vão ao documento anterior e ao próximo. Não valem enquanto o
  // revisor digita, com outro diálogo aberto (decisão, parecer) ou com tecla de apoio.
  const entreDocumentosRef = useRef(entreDocumentos)
  entreDocumentosRef.current = entreDocumentos
  useEffect(() => {
    if (!open) return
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
  }, [open])

  if (!result) return null
  const showPreview = Boolean(documentUrl || documentLoading)

  const ocorrenciasDe = (alvo: Alvo) =>
    (alvo.tipo === "exame" ? localizacoes.porExame : localizacoes.porCampo)[alvo.nome]
  const ehOAlvo = (alvo: Alvo) => destaque?.alvo.tipo === alvo.tipo && destaque.alvo.nome === alvo.nome
  // Vai à ocorrência `indice` do exame ou campo (dá a volta nas pontas). Sem o PDF
  // na tela, abre: o visualizador aplica o destaque quando o documento carregar.
  const mostrarOcorrencia = (alvo: Alvo, indice: number) => {
    const ocorrencias = ocorrenciasDe(alvo)
    if (!ocorrencias?.length) return
    const i = (indice + ocorrencias.length) % ocorrencias.length
    setDestaque({ ...ocorrencias[i], alvo, indice: i, chave: Date.now() })
    if (!documentUrl && !documentLoading) onViewDocument?.()
  }
  // Clicar de novo no mesmo exame (ou campo) passa para a próxima ocorrência.
  const irPara = (alvo: Alvo) =>
    mostrarOcorrencia(alvo, destaque && ehOAlvo(alvo) && !destaque.parametro ? destaque.indice + 1 : 0)
  // A página do aviso de divergência: leva à página, com o trecho (outra pessoa) ou o título do laudo marcado. O
  // alvo é próprio, para o botão flutuante não oferecer as ocorrências do campo.
  const irParaDivergencia = (d: DivergenciaPagina) => {
    setDestaque({ pagina: d.pagina, caixas: d.caixas, alvo: { tipo: "campo", nome: `divergencia:${d.campo}` }, indice: -1, chave: Date.now() })
    if (!documentUrl && !documentLoading) onViewDocument?.()
  }
  // Outra pessoa tem um alerta só, no "Nome do paciente" (21/12/2026): o CPF da outra pessoa entra nele também.
  // O ícone dos campos fica para o laudo sem nome (ausente).
  const itemDoCampo = (item: FieldCheck) => {
    const daPessoa = item.field === "nome_paciente" ? outraPessoa : []
    return (
      <ItemChecklist
        key={item.field}
        localizavel={Boolean(localizacoes.porCampo[item.field]?.length)}
        selecionado={ehOAlvo({ tipo: "campo", nome: item.field })}
        onLocalizar={() => irPara({ tipo: "campo", nome: item.field })}
        extra={
          daPessoa.length ? (
            <SeloOutraPessoa divergencias={daPessoa} conferido={conferido} onPagina={irParaDivergencia} />
          ) : undefined
        }
        tom={
          daPessoa.length && !conferido
            ? daPessoa.some((d) => d.campo === "cpf")
              ? "vermelho"
              : "ambar"
            : undefined
        }
      >
        <ConteudoCampo
          item={item}
          aviso={
            <AvisoDivergencia
              grupos={divergenciasDoCampo(divergenciasAusentes(divergencias), item.field)}
              onPagina={irParaDivergencia}
            />
          }
          selo={daPessoa.length ? false : undefined}
          detalhe={
            daPessoa.length ? (
              <>
                {!conferido && (
                  <span
                    className={cn(
                      "text-xs font-medium",
                      daPessoa.some((d) => d.campo === "cpf") ? "text-red-700" : "text-amber-700",
                    )}
                  >
                    Clique no número destacado para ir à página.
                  </span>
                )}
              </>
            ) : undefined
          }
        />
      </ItemChecklist>
    )
  }
  // O valor lido na coluna Normalidade: leva ao número no laudo, com o nome do
  // parâmetro marcado junto.
  const irParaValor = (exame: string, parametro: ParametroLido) => {
    if (!parametro.localizacao) return
    setDestaque({
      ...parametro.localizacao,
      alvo: { tipo: "exame", nome: exame },
      indice: -1,
      parametro: parametro.chave,
      chave: Date.now(),
    })
    if (!documentUrl && !documentLoading) onViewDocument?.()
  }
  // O botão flutuante do visualizador: à esquerda, o exame (ou campo) entre os
  // que têm ocorrência no PDF, na mesma sequência da tela — exames na ordem da
  // lista (previstos no BRNET, depois os além do previsto, com os de valor fora
  // da faixa subindo como na tabela), campos na da Checklist; à direita, as
  // ocorrências do trecho, quando há mais de uma (não no valor lido, que é um só).
  const fieldChecks = result.result.analysis_details?.field_checks ?? []
  const tabela = soNaListaComoNaoEncontrado(
    Array.isArray(result.result.tabela_comparacao) ? result.result.tabela_comparacao : [],
    normalidade.fase === "pronta" ? normalidade.porExame : undefined,
    result.result.brmed_result?.exames_obrigatorios,
  )
  // A pessoa achada no laudo de um exame aparece na linha do exame; as demais,
  // como item da Checklist de Campos.
  // Também a que está num exame e aparece em outra página, e, sem tabela de
  // exames (a consulta ao BRNET falhou), todas.
  const comTabela = Array.isArray(result.result.tabela_comparacao) && result.result.tabela_comparacao.length > 0
  // A pessoa que a divergência por página já aponta fica só no alerta do "Nome do paciente" (21/12/2026). A linha
  // própria continua só sem a divergência (documento sem layout), para o aviso não sumir.
  const nomesNoAlerta = new Set(nomesLidos(outraPessoa).map((n) => n.toLocaleUpperCase("pt-BR")))
  const pessoasSemExame = (result.result.analysis_details?.outra_pessoa ?? []).filter(
    (p) =>
      (!comTabela || !p.exames?.length || paginasForaDeExame(p).length > 0 || p.paginas_sem_exame?.includes(null)) &&
      !(p.nome && nomesNoAlerta.has(p.nome.trim().toLocaleUpperCase("pt-BR"))),
  )
  const sequencia = (tipo: Alvo["tipo"]) =>
    tipo === "exame"
      ? [...new Set(ordenarComparativo(tabela, true, normalidade.fase === "pronta" ? normalidade.porExame : undefined).map((i) => i.exame))]
          .filter((exame) => localizacoes.porExame[exame]?.length)
      : [...fieldChecks.map((c) => c.field), ...pessoasSemExame.map((p) => p.chave)].filter(
          (campo) => localizacoes.porCampo[campo]?.length,
        )
  const navegacao: ControleNavegacao[] = []
  if (destaque) {
    const { tipo, nome } = destaque.alvo
    const itens = sequencia(tipo)
    const posicao = itens.indexOf(nome)
    if (posicao >= 0 && itens.length > 1) {
      const vizinho = (passo: number) => ({ tipo, nome: itens[(posicao + passo + itens.length) % itens.length] })
      navegacao.push({
        rotulo: `${tipo} ${posicao + 1} de ${itens.length}`,
        // O nome fica no tooltip: o rótulo mostra só a posição, como a ocorrência.
        dica:
          tipo === "exame"
            ? nome
            : fieldChecks.find((c) => c.field === nome)?.label ??
              pessoasSemExame.find((p) => p.chave === nome)?.nome ??
              nome,
        rotuloAnterior: tipo === "exame" ? "Exame anterior" : "Campo anterior",
        rotuloProximo: tipo === "exame" ? "Próximo exame" : "Próximo campo",
        onAnterior: () => mostrarOcorrencia(vizinho(-1), 0),
        onProximo: () => mostrarOcorrencia(vizinho(1), 0),
      })
    }
    const total = destaque.parametro ? 0 : ocorrenciasDe(destaque.alvo)?.length ?? 0
    if (total > 1) {
      navegacao.push({
        rotulo: `ocorrência ${destaque.indice + 1} de ${total}`,
        rotuloAnterior: "Ocorrência anterior",
        rotuloProximo: "Próxima ocorrência",
        onAnterior: () => mostrarOcorrencia(destaque.alvo, destaque.indice - 1),
        onProximo: () => mostrarOcorrencia(destaque.alvo, destaque.indice + 1),
      })
    }
  }
  // Sempre ligado: o valor lido pode ter posição mesmo sem exame localizado; a
  // dica "Clique no exame..." só aparece quando há o que clicar.
  const localizar = {
    porExame: Object.fromEntries(Object.entries(localizacoes.porExame).map(([exame, o]) => [exame, o.length])),
    ativo:
      destaque?.alvo.tipo === "exame"
        ? { exame: destaque.alvo.nome, indice: destaque.indice, parametro: destaque.parametro }
        : null,
    onLocalizar: (exame: string) => irPara({ tipo: "exame", nome: exame }),
    onLocalizarValor: irParaValor,
  }
  const camposLocalizaveis = Object.keys(localizacoes.porCampo).length > 0
  const highlightLiberacao = (text?: string | null) => {
    if (!text) return null
    const phrase = "Liberação concedida"
    const lower = text.toLowerCase()
    const idx = lower.indexOf(phrase.toLowerCase())
    if (idx === -1) return text
    const before = text.slice(0, idx)
    const match = text.slice(idx, idx + phrase.length)
    const after = text.slice(idx + phrase.length)
    return (
      <>
        {before}
        <span className="font-semibold text-emerald-700">{match}</span>
        {after}
      </>
    )
  }

  const getStatusBadge = (result: ProcessResult) => {
    const { status, reviewedBy } = result

    // Approved by human (final approval)
    if (status === "approved" && reviewedBy) {
      return (
        <Badge variant="default" className="bg-green-500 hover:bg-green-600">
          Aprovado por Revisor
        </Badge>
      )
    }

    // Approved by AI, awaiting human validation
    if (status === "approved" && !reviewedBy) {
      return (
        <Badge variant="secondary" className="bg-amber-100 text-amber-700 hover:bg-amber-200">
          Aprovado pela IA - Aguardando Validação Humana
        </Badge>
      )
    }

    // Rejected by AI, awaiting human review
    if (status === "pending_review") {
      return (
        <Badge variant="secondary" className="bg-orange-100 text-orange-700 hover:bg-orange-200">
          Rejeitado pela IA - Aguardando Revisão Humana
        </Badge>
      )
    }

    // Rejected by human (final rejection)
    if (status === "rejected" && reviewedBy) {
      return (
        <Badge variant="destructive">
          Rejeitado pelo Revisor
        </Badge>
      )
    }

    // Fallback
    return <Badge variant="secondary">{status}</Badge>
  }

  const isPending = !result.reviewedBy

  // Este modal FICA ABERTO atrás do diálogo de decisão. Empilhar é o que já
  // acontecia com os AlertDialogs que o diálogo substituiu, então o Radix dá
  // conta; e fechar aqui tirava da vista a comparação de exames justamente
  // quando o parecer pergunta "em quais exames?".
  //
  // Quem fecha os dois é a página, e só depois da decisão gravada.
  const conferido = Boolean(result.id) && conferidoEm === result.id
  const conferencia: ConferenciaDivergencia[] = outraPessoa.map((d) => ({ campo: d.campo, pagina: d.pagina }))
  const pedirDecisao = (decisao: "aprovado" | "rejeitado") => {
    // O Auditor (STC-1374) não confere páginas: não vai aprovar, então vai direto ao diálogo de feedback.
    if (decisao === "aprovado" && outraPessoa.length && !somenteLeitura) {
      if (!conferido) {
        setConferindo(true)
        return
      }
      onSolicitarDecisao?.(decisao, conferencia)
      return
    }
    setConferindo(false)
    onSolicitarDecisao?.(decisao)
  }
  const confirmarConferencia = () => {
    if (!marcado) return
    setConferidoEm(result.id)
    setConferindo(false)
    onSolicitarDecisao?.("aprovado", conferencia)
  }
  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent
          ref={conteudoRef}
          aria-busy={trocando}
          className={cn(
            "p-4",
            // Com as setas, sobra sempre uma faixa livre de 4rem de cada lado (no escuro) para elas.
            // O `sm:max-w-[1600px]` do DialogContent vence o `max-w-4xl`, daí o `sm:!`.
            // Com o documento, em tela larga, o modal é uma coluna: o meio (detalhes e documento) ocupa o que sobra
            // entre o cabeçalho e o rodapé. Com 70vh fixos, em tela baixa (notebook com a barra do navegador) o
            // documento empurrava Aprovar/Rejeitar para fora do modal (STC-1282).
            showPreview
              ? cn(
                  "lg:flex lg:flex-col",
                  entreDocumentos
                    ? "!w-[calc(100vw-8rem)] !h-[94svh] !max-w-[calc(100vw-8rem)] !max-h-[94svh] rounded-2xl"
                    : "!w-[96vw] !h-[94svh] !max-w-[96vw] !max-h-[94svh] rounded-2xl",
                )
              : cn("max-h-[90vh] max-w-4xl", entreDocumentos && "sm:!max-w-[min(1600px,calc(100vw-8rem))]")
          )}
          // As setas ficam FORA do modal, no escuro dos lados: clicar nelas conta como clicar
          // fora e fecharia o diálogo, então este caso é barrado aqui.
          onInteractOutside={(e) => {
            if ((e.target as HTMLElement | null)?.closest?.("[data-nav-documento]")) e.preventDefault()
          }}
        >
          {trocando && <EsqueletoDeTroca />}
          <DialogHeader className="pr-8">
            <div className="space-y-1">
              <DialogTitle className="text-2xl">
                Detalhes do Documento
              </DialogTitle>
              <DialogDescription>{result.filename}</DialogDescription>
            </div>
            <div className="absolute top-4 right-12 flex items-center gap-2">
              {entreDocumentos && (
                <span className="text-xs tabular-nums text-muted-foreground" aria-live="polite">
                  {entreDocumentos.posicao} de {entreDocumentos.total}
                </span>
              )}
              <BotaoCopiarLink documentoId={result.id} />
              <TagReenvio reenvio={result.result.reenvio} />
              {getStatusBadge(result)}
            </div>
          </DialogHeader>

          {showPreview ? (
            <div className="flex flex-col gap-4 lg:grid lg:min-h-0 lg:flex-1 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)] lg:grid-rows-[minmax(0,1fr)]">
              <ScrollArea className="h-[70vh] pr-2 lg:h-full">
                <div className="space-y-6">
              {/* Basic Information */}
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <p className="text-sm text-muted-foreground">CPF</p>
                  <p className="font-medium font-mono">{result.cpf}</p>
                </div>
                <div>
                  <p className="text-sm text-muted-foreground">Paciente</p>
                  <p className="font-medium">{result.patientName}</p>
                </div>
                <div>
                  <p className="text-sm text-muted-foreground">Data de Upload</p>
                  <p className="text-sm">
                    {format(result.uploadedAt, "dd/MM/yyyy 'às' HH:mm", {
                      locale: ptBR,
                    })}
                  </p>
                </div>
                <div>
                  <p className="text-sm text-muted-foreground">
                    Data de Processamento
                  </p>
                  <p className="text-sm">
                    {format(result.processedAt, "dd/MM/yyyy 'às' HH:mm", {
                      locale: ptBR,
                    })}
                  </p>
                </div>
                <div>
                  <p className="text-sm text-muted-foreground">Enviado por</p>
                  <p className="text-sm">{result.submittedBy}</p>
                </div>
                {result.reviewedBy && (
                  <div>
                    <p className="text-sm text-muted-foreground">Revisado por</p>
                    <p className="text-sm">{result.reviewedBy}</p>
                    {result.reviewedAt && (
                      <p className="text-xs text-muted-foreground">
                        {format(result.reviewedAt, "dd/MM/yyyy 'às' HH:mm", {
                          locale: ptBR,
                        })}
                      </p>
                    )}
                  </div>
                )}
              </div>

              <Separator />

              {/* Summary Counters */}
              <div className="grid grid-cols-3 gap-4">
                <div className="text-center p-4 border rounded-lg bg-muted/30">
                  <p className="text-2xl font-bold">
                    {Array.isArray(result.result.ocr_result?.exames_extraidos) ? result.result.ocr_result.exames_extraidos.length : 0}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    Exames no Documento
                  </p>
                </div>
                <div className="text-center p-4 border rounded-lg bg-muted/30">
                  <p className="text-2xl font-bold">
                    {Array.isArray(result.result.brmed_result?.exames_obrigatorios) ? result.result.brmed_result.exames_obrigatorios.length : 0}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    Exames Obrigatórios
                  </p>
                </div>
                <div className="text-center p-4 border rounded-lg bg-muted/30">
                  <p className="text-2xl font-bold text-red-600">
                    {result.examesFaltantes}
                  </p>
                  <p className="text-sm text-muted-foreground">
                    Exames Faltantes
                  </p>
                </div>
              </div>

              {/* Rejection Reason (if rejected) */}
              {result.status === "rejected" && result.rejectionReason && (
                <div className="p-4 border border-red-200 rounded-lg bg-red-50">
                  <h4 className="font-semibold text-red-900 mb-2">
                    Motivo da Rejeição
                  </h4>
                  <p className="text-sm text-red-700">{result.rejectionReason}</p>
                </div>
              )}

              {/* Analysis */}
              {(result.result.validation_result?.analysis || result.result.reenvio) && (
                <>
                  <Separator />
                  <div>
                    <h4 className="font-semibold mb-3">Análise de Validação</h4>
                    {result.result.validation_result?.analysis && (
                      <p className="text-sm text-muted-foreground leading-relaxed">
                        {highlightLiberacao(result.result.validation_result?.analysis)}
                      </p>
                    )}
                    <AvisoDeReenvio documentId={result.id} reenvio={result.result.reenvio} />
                  </div>
                </>
              )}

              {/* Os outros envios do colaborador */}
              <EnviosDoColaborador documentId={result.id} />

              {/* Checklist de Campos */}
              {fieldChecks.length || pessoasSemExame.length ? (
                <>
                  <Separator />
                  <div>
                    <h4 className={cn("font-semibold", camposLocalizaveis ? "mb-1" : "mb-3")}>Checklist de Campos</h4>
                    {camposLocalizaveis && (
                      <p className="mb-3 flex items-center gap-2 text-xs text-muted-foreground">
                        Clique no campo para vê-lo no documento.
                      </p>
                    )}
                    <div className="grid grid-cols-2 gap-2">
                      {fieldChecks.map(itemDoCampo)}
                      {pessoasSemExame.map((pessoa) => (
                        <ItemChecklist
                          key={pessoa.chave}
                          localizavel={Boolean(localizacoes.porCampo[pessoa.chave]?.length)}
                          selecionado={ehOAlvo({ tipo: "campo", nome: pessoa.chave })}
                          onLocalizar={() => irPara({ tipo: "campo", nome: pessoa.chave })}
                        >
                          <ConteudoOutraPessoa pessoa={pessoa} comTabela={comTabela} />
                        </ItemChecklist>
                      ))}
                    </div>

                    <details className="mt-3">
                      <summary className="text-sm text-muted-foreground cursor-pointer">
                        Evidências (trechos do OCR onde o campo aparece)
                      </summary>
                      <div className="mt-2 space-y-2">
                        {fieldChecks.map((item) => (
                          item.evidence?.length ? (
                            <div key={`${item.field}-evidence`} className="text-sm">
                              <p className="font-medium">{item.label}</p>
                              <ul className="text-muted-foreground list-disc ml-5">
                                {item.evidence.map((line, idx) => (
                                  <li key={`${item.field}-${idx}`}>{line}</li>
                                ))}
                              </ul>
                            </div>
                          ) : null
                        ))}
                        <EvidenciasExames tabela={tabela} />
                      </div>
                    </details>
                  </div>
                </>
              ) : null}

              <Separator />

              {/* Exames previstos no BR NET e, à parte, os além do previsto, com a coluna de normalidade */}
              <ComparacaoDetalhada
                tabela={tabela}
                estado={normalidade}
                localizar={localizar}
                corrigir={somenteLeitura ? undefined : corrigirValor}
              />
                </div>
              </ScrollArea>

              <div className="flex flex-col gap-3 lg:min-h-0">
                <div className="flex items-center justify-between">
                  {result.result.reordenacao_paginas ? (
                    <div className="inline-flex rounded-md border p-0.5 text-sm" role="tablist" aria-label="Documento">
                      {([
                        { valor: "documento", rotulo: "Documento" },
                        { valor: "ordem", rotulo: "Ordem das páginas" },
                      ] as const).map((aba) => (
                        <button
                          key={aba.valor}
                          type="button"
                          role="tab"
                          aria-selected={vistaDocumento === aba.valor}
                          onClick={() => setVistaDocumento(aba.valor)}
                          className={cn(
                            "rounded px-3 py-1 font-semibold",
                            vistaDocumento === aba.valor ? "bg-[#0f2a44] text-white" : "text-gray-600 hover:bg-gray-100",
                          )}
                        >
                          {aba.rotulo}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <h4 className="font-semibold">Documento</h4>
                  )}
                  {documentUrl && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        onAbrirPdfExterno?.()
                        window.open(documentUrl, "_blank", "noopener,noreferrer")
                      }}
                    >
                      Abrir em nova aba
                    </Button>
                  )}
                </div>
                <AvisoOrdemNaoAplicada reordenacao={result.result.reordenacao_paginas} />
                <div className="h-[70vh] rounded-lg border bg-muted/20 overflow-hidden lg:h-auto lg:min-h-0 lg:flex-1">
                  {documentUrl && vistaDocumento === "ordem" && result.result.reordenacao_paginas ? (
                    <OrdemDasPaginas
                      arquivo={documentBlob ?? null}
                      reordenacao={result.result.reordenacao_paginas}
                      onAbrirPagina={(pagina) =>
                        setDestaque({
                          pagina,
                          caixas: [],
                          alvo: { tipo: "campo", nome: "ordem-das-paginas" },
                          indice: -1,
                          chave: Date.now(),
                        })
                      }
                    />
                  ) : documentUrl ? (
                    <VisualizadorPdf
                      arquivo={documentBlob ?? null}
                      url={documentUrl}
                      titulo={`Documento ${result.filename}`}
                      destaque={destaque}
                      navegacao={navegacao}
                      carregarTexto={() => carregarTextoDocumento(result.id)}
                    />
                  ) : (
                    <div className="h-full flex items-center justify-center text-sm text-muted-foreground px-6 text-center">
                      <div className="flex items-center gap-2">
                        <Loader2 className="size-4 animate-spin" />
                        Carregando documento...
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          ) : (
            <ScrollArea className="max-h-[calc(90vh-12rem)] pr-2">
              <div className="space-y-6">
                {/* Basic Information */}
                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <p className="text-sm text-muted-foreground">CPF</p>
                    <p className="font-medium font-mono">{result.cpf}</p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">Paciente</p>
                    <p className="font-medium">{result.patientName}</p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">Data de Upload</p>
                    <p className="text-sm">
                      {format(result.uploadedAt, "dd/MM/yyyy 'às' HH:mm", {
                        locale: ptBR,
                      })}
                    </p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">
                      Data de Processamento
                    </p>
                    <p className="text-sm">
                      {format(result.processedAt, "dd/MM/yyyy 'às' HH:mm", {
                        locale: ptBR,
                      })}
                    </p>
                  </div>
                  <div>
                    <p className="text-sm text-muted-foreground">Enviado por</p>
                    <p className="text-sm">{result.submittedBy}</p>
                  </div>
                  {result.reviewedBy && (
                    <div>
                      <p className="text-sm text-muted-foreground">Revisado por</p>
                      <p className="text-sm">{result.reviewedBy}</p>
                      {result.reviewedAt && (
                        <p className="text-xs text-muted-foreground">
                          {format(result.reviewedAt, "dd/MM/yyyy 'às' HH:mm", {
                            locale: ptBR,
                          })}
                        </p>
                      )}
                    </div>
                  )}
                </div>

                <Separator />

                {/* Summary Counters */}
                <div className="grid grid-cols-3 gap-4">
                  <div className="text-center p-4 border rounded-lg bg-muted/30">
                    <p className="text-2xl font-bold">
                      {Array.isArray(result.result.ocr_result?.exames_extraidos) ? result.result.ocr_result.exames_extraidos.length : 0}
                    </p>
                    <p className="text-sm text-muted-foreground">
                      Exames no Documento
                    </p>
                  </div>
                  <div className="text-center p-4 border rounded-lg bg-muted/30">
                    <p className="text-2xl font-bold">
                      {Array.isArray(result.result.brmed_result?.exames_obrigatorios) ? result.result.brmed_result.exames_obrigatorios.length : 0}
                    </p>
                    <p className="text-sm text-muted-foreground">
                      Exames Obrigatórios
                    </p>
                  </div>
                  <div className="text-center p-4 border rounded-lg bg-muted/30">
                    <p className="text-2xl font-bold text-red-600">
                      {result.examesFaltantes}
                    </p>
                    <p className="text-sm text-muted-foreground">
                      Exames Faltantes
                    </p>
                  </div>
                </div>

                {/* Rejection Reason (if rejected) */}
                {result.status === "rejected" && result.rejectionReason && (
                  <div className="p-4 border border-red-200 rounded-lg bg-red-50">
                    <h4 className="font-semibold text-red-900 mb-2">
                      Motivo da Rejeição
                    </h4>
                    <p className="text-sm text-red-700">{result.rejectionReason}</p>
                  </div>
                )}

                {/* Analysis */}
                {(result.result.validation_result?.analysis || result.result.reenvio) && (
                  <>
                    <Separator />
                      <div>
                        <h4 className="font-semibold mb-3">Análise de Validação</h4>
                        {result.result.validation_result?.analysis && (
                          <p className="text-sm text-muted-foreground leading-relaxed">
                            {highlightLiberacao(result.result.validation_result?.analysis)}
                          </p>
                        )}
                        <AvisoDeReenvio documentId={result.id} reenvio={result.result.reenvio} />
                      </div>
                    </>
                  )}

                {/* Os outros envios do colaborador */}
                <EnviosDoColaborador documentId={result.id} />

                {/* Checklist de Campos */}
                {fieldChecks.length || pessoasSemExame.length ? (
                  <>
                    <Separator />
                    <div>
                      <h4 className={cn("font-semibold", camposLocalizaveis ? "mb-1" : "mb-3")}>Checklist de Campos</h4>
                      {camposLocalizaveis && (
                        <p className="mb-3 flex items-center gap-2 text-xs text-muted-foreground">
                          Clique no campo para vê-lo no documento.
                        </p>
                      )}
                      <div className="grid grid-cols-2 gap-2">
                        {fieldChecks.map(itemDoCampo)}
                        {pessoasSemExame.map((pessoa) => (
                          <ItemChecklist
                            key={pessoa.chave}
                            localizavel={Boolean(localizacoes.porCampo[pessoa.chave]?.length)}
                            selecionado={ehOAlvo({ tipo: "campo", nome: pessoa.chave })}
                            onLocalizar={() => irPara({ tipo: "campo", nome: pessoa.chave })}
                          >
                            <ConteudoOutraPessoa pessoa={pessoa} comTabela={comTabela} />
                          </ItemChecklist>
                        ))}
                      </div>

                      <details className="mt-3">
                        <summary className="text-sm text-muted-foreground cursor-pointer">
                          Evidências (trechos do OCR onde o campo aparece)
                        </summary>
                        <div className="mt-2 space-y-2">
                          {fieldChecks.map((item) => (
                            item.evidence?.length ? (
                              <div key={`${item.field}-evidence`} className="text-sm">
                                <p className="font-medium">{item.label}</p>
                                <ul className="text-muted-foreground list-disc ml-5">
                                  {item.evidence.map((line, idx) => (
                                    <li key={`${item.field}-${idx}`}>{line}</li>
                                  ))}
                                </ul>
                              </div>
                            ) : null
                          ))}
                          <EvidenciasExames tabela={tabela} />
                        </div>
                      </details>
                    </div>
                  </>
                ) : null}

                <Separator />

                {/* Exames previstos no BR NET e, à parte, os além do previsto, com a coluna de normalidade */}
                <ComparacaoDetalhada
                tabela={tabela}
                estado={normalidade}
                localizar={localizar}
                corrigir={somenteLeitura ? undefined : corrigirValor}
              />
              </div>
            </ScrollArea>
          )}

          {conferindo && isPending && !somenteLeitura && outraPessoa.length > 0 && (
            <CartaoConferencia
              paciente={result.patientName}
              paginas={outraPessoa}
              marcado={marcado}
              onMarcar={setMarcado}
              onVerPagina={irParaDivergencia}
              onVoltar={() => {
                setConferindo(false)
                setMarcado(false)
              }}
              onConfirmar={confirmarConferencia}
            />
          )}

          {/* Footer Actions */}
          <div className="flex shrink-0 items-center justify-between pt-4 border-t">
            {onViewDocument && (
              <div className="flex gap-2">
                {onViewDocument && (
                  <Button variant="outline" size="sm" onClick={onViewDocument} disabled={documentLoading}>
                    {documentLoading ? (
                      <Loader2 className="size-4 mr-2 animate-spin" />
                    ) : (
                      <Download className="size-4 mr-2" />
                    )}
                    {documentUrl ? "Recarregar documento" : "Visualizar documento"}
                  </Button>
                )}
              </div>
            )}
            <div className="flex gap-2 ml-auto">
              {isPending && somenteLeitura && (
                <span className="self-center text-sm text-muted-foreground">
                  Somente leitura
                </span>
              )}
              {!isPending && (!somenteLeitura || verDecisao) && onAvaliarIA && (
                <Button
                  variant="outline"
                  onClick={() => {
                    // Fecha este modal antes de abrir o de parecer: dois Dialogs
                    // empilhados brigam pelo foco.
                    onOpenChange(false)
                    onAvaliarIA()
                  }}
                  className="text-blue-600 hover:text-blue-700 hover:bg-blue-50"
                >
                  <MessageSquareIcon className="size-4 mr-2" />
                  Avaliar IA
                </Button>
              )}
              {isPending && (!somenteLeitura || verDecisao) && (
                <>
                  <Button
                    variant="outline"
                    onClick={() => pedirDecisao("rejeitado")}
                    className="text-red-600 hover:text-red-700 hover:bg-red-50"
                  >
                    <XIcon className="size-4 mr-2" />
                    Rejeitar
                  </Button>
                  <Button
                    onClick={() => pedirDecisao("aprovado")}
                    className="bg-green-600 hover:bg-green-700"
                  >
                    <CheckIcon className="size-4 mr-2" />
                    Aprovar
                  </Button>
                </>
              )}
              <Button variant="ghost" onClick={() => onOpenChange(false)}>
                Fechar
              </Button>
            </div>
          </div>
        </DialogContent>
      {open && entreDocumentos && (
        <DialogPortal>
          {/* Fora do conteúdo do diálogo, no escuro dos lados. O `pointer-events-auto` é
              necessário porque o Radix desliga o clique no <body> enquanto o modal está aberto. */}
          {[
            { lado: "esquerda" as const, Icone: ChevronLeftIcon, acao: entreDocumentos.onAnterior, rotulo: "Documento anterior", dica: "Documento anterior (←)" },
            { lado: "direita" as const, Icone: ChevronRightIcon, acao: entreDocumentos.onProximo, rotulo: "Próximo documento", dica: "Próximo documento (→)" },
          ].map(({ lado, Icone, acao, rotulo, dica }) => (
            <Button
              key={lado}
              data-nav-documento
              type="button"
              variant="secondary"
              size="icon"
              className="pointer-events-auto fixed top-1/2 z-[60] size-11 -translate-y-1/2 rounded-full shadow-lg disabled:opacity-30"
              style={{
                // Meio da faixa livre: 4rem de cada lado, ou mais quando a tela passa de 1600px.
                [lado === "esquerda" ? "left" : "right"]: showPreview
                  ? "0.625rem"
                  : "calc(max(4rem, (100vw - 1600px) / 2) / 2 - 1.375rem)",
              }}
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

    </>
  )
}

/**
 * Linha do documento de onde o nome de cada exame foi lido. O exame não
 * encontrado fica fora, assim como o documento antigo, sem `linha_origem`.
 */
function EvidenciasExames({ tabela }: { tabela?: TabelaComparacaoItem[] }) {
  const itens = (Array.isArray(tabela) ? tabela : [])
    .filter((item) => item.status !== "faltante" && item.linha_origem?.trim())
  if (!itens.length) return null
  return (
    <div className="text-sm">
      <p className="font-medium">Exames</p>
      <ul className="list-disc ml-5">
        {itens.map((item, idx) =>
          item.data_antiga ? (
            <li key={`exame-${idx}`} className="text-yellow-500">
              {item.exame} · Linha de origem:{" "}
              <span className="font-mono break-words">{item.linha_origem?.trim()}</span>.{" "}
              {motivoDataAntiga(item.data_antiga)}
            </li>
          ) : item.data_divergente ? (
            <li key={`exame-${idx}`} className="text-yellow-500">
              {item.exame} · Linha de origem:{" "}
              <span className="font-mono break-words">{item.linha_origem?.trim()}</span>.{" "}
              {motivoDataDivergente(item.data_divergente)}
            </li>
          ) : (
            <li key={`exame-${idx}`} className="text-muted-foreground">
              {item.exame} · Linha de origem:{" "}
              <span className="font-mono break-words">{item.linha_origem?.trim()}</span>
            </li>
          ),
        )}
      </ul>
    </div>
  )
}

/**
 * Conferência antes de aprovar (21/12/2026): o nome do pedido ao lado do que foi lido em cada página de outra
 * pessoa, com o atalho para a página. "Confirmar aprovação" só libera com a caixa marcada e segue para o diálogo
 * de decisão de sempre.
 */
function CartaoConferencia({
  paciente,
  paginas,
  marcado,
  onMarcar,
  onVerPagina,
  onVoltar,
  onConfirmar,
}: {
  paciente?: string
  paginas: DivergenciaPagina[]
  marcado: boolean
  onMarcar: (marcado: boolean) => void
  onVerPagina: (d: DivergenciaPagina) => void
  onVoltar: () => void
  onConfirmar: () => void
}) {
  // Sem o PDF aberto o modal rola, e o cartão nasceria abaixo da dobra: leva-o (e o rodapé logo abaixo) à vista.
  const cartao = useRef<HTMLElement>(null)
  useEffect(() => {
    cartao.current?.scrollIntoView({ block: "start" })
  }, [])
  const cpf = paginas.some((d) => d.campo === "cpf")
  const rotulo = rotuloPaginas(paginas.map((d) => d.pagina))
  const varias = new Set(paginas.map((d) => d.pagina)).size > 1
  return (
    <section
      ref={cartao}
      aria-label="Conferência antes de aprovar"
      className={cn(
        "mt-3 shrink-0 rounded-lg border p-4",
        cpf ? "border-red-300 bg-red-50 text-red-950" : "border-amber-300 bg-amber-50 text-amber-950",
      )}
    >
      <p className="flex items-center gap-2 text-sm font-semibold">
        <UserXIcon className={cn("size-4 shrink-0", cpf ? "text-red-700" : "text-amber-700")} aria-hidden />
        Antes de aprovar: {varias ? `as ${rotulo} têm` : `a ${rotulo} tem`} {cpf ? "dados" : "o nome"} de outra pessoa
      </p>
      <dl className="mt-3 grid grid-cols-[max-content_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 text-sm">
        <dt className="opacity-80">Paciente do pedido</dt>
        <dd className="col-span-2 font-semibold">{paciente || "—"}</dd>
        {paginas.map((d) => (
          <div key={`${d.campo}-${d.pagina}`} className="contents">
            <dt className="opacity-80">
              Lido na pág. {d.pagina}
            </dt>
            <dd className={cn("font-semibold", cpf ? "text-red-800" : "text-amber-800")}>
              {d.nome || (d.campo === "cpf" ? "CPF de outra pessoa" : "nome diferente do paciente")}
            </dd>
            <dd>
              <Button type="button" variant="outline" size="sm" className="h-7 bg-white" onClick={() => onVerPagina(d)}>
                Ver pág. {d.pagina}
              </Button>
            </dd>
          </div>
        ))}
      </dl>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <label className="flex cursor-pointer items-center gap-2 text-sm font-medium">
          <Checkbox checked={marcado} onCheckedChange={(v) => onMarcar(v === true)} />
          Abri {varias ? "as páginas" : "a página"} e é o mesmo paciente
        </label>
        <div className="flex gap-2">
          <Button type="button" variant="outline" size="sm" className="bg-white" onClick={onVoltar}>
            Voltar
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={!marcado}
            onClick={onConfirmar}
            className="bg-green-600 hover:bg-green-700"
          >
            <CheckIcon className="size-4 mr-1.5" />
            Confirmar aprovação
          </Button>
        </div>
      </div>
    </section>
  )
}

/** Quanto o esqueleto fica na tela ao trocar de documento. */
const TROCA_MS = 450

/** Esqueleto do modal, no lugar do conteúdo durante a troca de documento. */
function EsqueletoDeTroca() {
  return (
    <div
      role="status"
      aria-label="Carregando documento"
      className="absolute inset-0 z-20 grid content-start gap-6 rounded-[inherit] bg-background p-4"
    >
      <div className="space-y-2">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <div className="grid grid-cols-2 gap-4">
        <Skeleton className="h-12" />
        <Skeleton className="h-12" />
        <Skeleton className="h-12" />
        <Skeleton className="h-12" />
      </div>
      <div className="grid grid-cols-3 gap-4">
        <Skeleton className="h-20" />
        <Skeleton className="h-20" />
        <Skeleton className="h-20" />
      </div>
      <Skeleton className="h-24" />
      <div className="grid grid-cols-2 gap-3">
        <Skeleton className="h-9" />
        <Skeleton className="h-9" />
        <Skeleton className="h-9" />
        <Skeleton className="h-9" />
      </div>
    </div>
  )
}
