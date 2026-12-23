"use client"

import { useEffect, useRef, useState } from "react"
import type { PDFDocumentLoadingTask, PDFDocumentProxy, RenderTask } from "pdfjs-dist"
import { ArrowRightIcon, Loader2Icon, TriangleAlertIcon } from "lucide-react"

import { carregarPdfjs } from "@/components/visualizador-pdf"
import { cn } from "@/lib/utils"
import type { ReordenacaoPaginas } from "@/types/process"

/**
 * Aba "Ordem das páginas" do modal da Checagem (STC-1347, só staging): como o
 * envio reordenou o PDF. As miniaturas são do arquivo guardado, que já está na
 * ordem nova; "Como chegou" só mostra as mesmas páginas na ordem original.
 */

const ROTULO_TIPO: Record<string, string> = {
  aso: "ASO",
  ficha_clinica: "Ficha clínica",
  audiometria: "Audiometria",
  acuidade_visual: "Acuidade visual",
  espirometria: "Espirometria",
  eletrocardiograma: "ECG",
  eletroencefalograma: "EEG",
  imagem: "Imagem",
  laboratorio: "Laboratório",
  toxicologico: "Toxicológico",
  psicologico: "Psicológico",
  outro: "Outro",
  encaminhamento: "Encaminhamento",
  em_branco: "Em branco",
  voucher: "Voucher",
}

const LARGURA_MINIATURA = 132

type Cartao = { novaPosicao: number; original: number; tipo: string }

function Miniatura({ documento, numero }: { documento: PDFDocumentProxy; numero: number }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const c = canvas.current
    if (!c) return
    let ativo = true
    let tarefa: RenderTask | null = null
    documento
      .getPage(numero)
      .then((pagina) => {
        if (!ativo) return
        const densidade = Math.min(window.devicePixelRatio || 1, 2)
        const escala = LARGURA_MINIATURA / pagina.getViewport({ scale: 1 }).width
        const vp = pagina.getViewport({ scale: escala * densidade })
        c.width = Math.floor(vp.width)
        c.height = Math.floor(vp.height)
        const contexto = c.getContext("2d")
        if (!contexto) return
        tarefa = pagina.render({ canvasContext: contexto, viewport: vp })
        return tarefa.promise
      })
      .catch(() => {
        // Render cancelado ao trocar de documento: nada a fazer.
      })
    return () => {
      ativo = false
      tarefa?.cancel()
    }
  }, [documento, numero])
  return <canvas ref={canvas} className="block w-full bg-white" style={{ width: LARGURA_MINIATURA }} />
}

/** Aparece nas duas abas: é na do documento que o clique no exame cairia na página errada. */
export function AvisoOrdemNaoAplicada({ reordenacao }: { reordenacao?: ReordenacaoPaginas | null }) {
  if (reordenacao?.arquivo_reordenado !== false) return null
  return (
    <div className="mb-2 flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
      <TriangleAlertIcon className="size-4 shrink-0" />
      O PDF não pôde ser regravado na ordem nova: o destaque dos exames pode cair na página errada.
    </div>
  )
}

export function OrdemDasPaginas({
  arquivo,
  reordenacao,
  onAbrirPagina,
}: {
  arquivo: Blob | null
  reordenacao: ReordenacaoPaginas
  /** Abre o documento na página (numeração do arquivo guardado, a nova). */
  onAbrirPagina?: (pagina: number) => void
}) {
  const [documento, setDocumento] = useState<PDFDocumentProxy | null>(null)
  const [falhou, setFalhou] = useState(false)
  const [comoChegou, setComoChegou] = useState(false)

  useEffect(() => {
    if (!arquivo) return
    let cancelado = false
    let tarefa: PDFDocumentLoadingTask | null = null
    setDocumento(null)
    setFalhou(false)
    ;(async () => {
      try {
        const lib = await carregarPdfjs()
        const dados = new Uint8Array(await arquivo.arrayBuffer())
        if (cancelado) return
        tarefa = lib.getDocument({ data: dados, isEvalSupported: false, verbosity: 0 })
        const pdf = await tarefa.promise
        if (!cancelado) setDocumento(pdf)
      } catch (erro) {
        const mensagem = erro instanceof Error ? erro.message : String(erro)
        if (cancelado || /loading aborted/i.test(mensagem)) return
        setFalhou(true)
      }
    })()
    return () => {
      cancelado = true
      void tarefa?.destroy()
    }
  }, [arquivo])

  const cartoes: Cartao[] = reordenacao.ordem.map((original, i) => ({
    novaPosicao: i + 1,
    original,
    tipo: reordenacao.tipos[original - 1] ?? "outro",
  }))
  const exibidos = comoChegou ? [...cartoes].sort((a, b) => a.original - b.original) : cartoes
  // O PDF que não foi regravado continua na ordem em que chegou: a miniatura e o clique usam a posição original.
  const paginaNoArquivo = (c: Cartao) => (reordenacao.arquivo_reordenado === false ? c.original : c.novaPosicao)
  const mudaram = cartoes.filter((c) => c.novaPosicao !== c.original).length

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-white px-3 py-2">
        <p className="text-sm">
          {reordenacao.alterada ? (
            <>
              <span className="font-medium">Ordem alterada:</span> {mudaram} de {cartoes.length} páginas mudaram de lugar
            </>
          ) : (
            <>
              <span className="font-medium">Ordem mantida:</span> as {cartoes.length} páginas já chegaram na ordem
            </>
          )}
        </p>
        <div className="inline-flex rounded-md border p-0.5 text-xs" role="radiogroup" aria-label="Ordem exibida">
          {[
            { valor: false, rotulo: "Ordem nova" },
            { valor: true, rotulo: "Como chegou" },
          ].map((opcao) => (
            <button
              key={opcao.rotulo}
              type="button"
              role="radio"
              aria-checked={comoChegou === opcao.valor}
              onClick={() => setComoChegou(opcao.valor)}
              className={cn(
                "rounded px-2.5 py-1",
                comoChegou === opcao.valor ? "bg-[#0f2a44] text-white" : "text-gray-600 hover:bg-gray-100",
              )}
            >
              {opcao.rotulo}
            </button>
          ))}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto p-3">
        {falhou ? (
          <p className="p-6 text-center text-sm text-muted-foreground">Não foi possível abrir o PDF para as miniaturas.</p>
        ) : !documento ? (
          <div className="flex items-center justify-center gap-2 p-6 text-sm text-muted-foreground">
            <Loader2Icon className="size-4 animate-spin" />
            Carregando páginas...
          </div>
        ) : (
          <ol className="grid gap-3" style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${LARGURA_MINIATURA + 16}px, 1fr))` }}>
            {exibidos.map((c, i) => {
              const mudou = c.novaPosicao !== c.original
              return (
                <li key={c.novaPosicao}>
                  <button
                    type="button"
                    onClick={() => onAbrirPagina?.(paginaNoArquivo(c))}
                    title="Abrir esta página no documento"
                    className={cn(
                      "flex w-full flex-col items-center gap-1.5 rounded-md border bg-white p-2 text-left hover:border-[#0f2a44]",
                      mudou && "border-amber-300 bg-amber-50/40",
                    )}
                  >
                    <div className="overflow-hidden rounded-sm border shadow-sm">
                      {paginaNoArquivo(c) <= documento.numPages && (
                        <Miniatura documento={documento} numero={paginaNoArquivo(c)} />
                      )}
                    </div>
                    <span className="w-full text-xs font-medium">
                      {i + 1}. {ROTULO_TIPO[c.tipo] ?? c.tipo}
                    </span>
                    <span className="flex w-full items-center gap-1 text-[11px] text-gray-500">
                      {mudou ? (
                        <>
                          chegou na {c.original}
                          <ArrowRightIcon className="size-3" />
                          ficou na {c.novaPosicao}
                        </>
                      ) : (
                        <>mesma posição</>
                      )}
                    </span>
                  </button>
                </li>
              )
            })}
          </ol>
        )}
      </div>
    </div>
  )
}
