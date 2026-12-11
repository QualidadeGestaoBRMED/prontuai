"use client"

import { Fragment } from "react"
import { AlertTriangleIcon } from "lucide-react"

import { cn } from "@/lib/utils"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { DivergenciaPagina } from "@/types/localizacao"

/**
 * Em que página o CPF ou o nome do paciente não bate (11/12/2026). Na Checklist
 * de Campos da Checagem e do Histórico/Pendentes, é um ícone ao lado do campo com
 * a mensagem ao passar o mouse (`AvisoDivergencia`); no cabeçalho da tela do
 * médico, a linha inteira. É aviso: não muda status nem decisão.
 */
export type GrupoDivergencia = { frase: string; paginas: DivergenciaPagina[] }

const FRASE_DO_CAMPO: Record<DivergenciaPagina["campo"], Record<DivergenciaPagina["tipo"], string>> = {
  cpf: { diferente: "CPF de outra pessoa", ausente: "Laudo sem nome e sem CPF" },
  nome_paciente: { diferente: "Nome de outra pessoa", ausente: "Laudo sem o nome" },
}

function agrupar(lista: DivergenciaPagina[], frase: (d: DivergenciaPagina) => string): GrupoDivergencia[] {
  const grupos = new Map<string, DivergenciaPagina[]>()
  for (const d of lista) {
    const chave = frase(d)
    const paginas = grupos.get(chave) ?? []
    if (!paginas.some((p) => p.pagina === d.pagina)) paginas.push(d)
    grupos.set(chave, paginas)
  }
  return Array.from(grupos, ([texto, paginas]) => ({
    frase: texto,
    paginas: paginas.sort((a, b) => a.pagina - b.pagina),
  }))
}

/** Os avisos de um campo da Checklist de Campos (cpf ou nome_paciente). */
export function divergenciasDoCampo(lista: DivergenciaPagina[], campo: string): GrupoDivergencia[] {
  return agrupar(
    lista.filter((d) => d.campo === campo),
    (d) => FRASE_DO_CAMPO[d.campo][d.tipo],
  )
}

/**
 * Resumo para quem não vê a Checklist (tela do médico): outra pessoa, venha do
 * CPF ou do nome, e laudo sem o nome. "Sem nome e sem CPF" já está dentro de
 * "sem o nome".
 */
export function divergenciasDoDocumento(lista: DivergenciaPagina[]): GrupoDivergencia[] {
  return agrupar(
    lista.filter((d) => d.tipo === "diferente" || d.campo === "nome_paciente"),
    (d) => (d.tipo === "diferente" ? "Dados de outra pessoa" : "Laudo sem o nome do paciente"),
  )
}

/**
 * "⚠ Laudo sem o nome nas págs. 3 e 4 · Nome de outra pessoa na pág. 5". Com
 * `onPagina`, cada número leva o documento à página.
 */
export function PaginasDivergentes({
  grupos,
  onPagina,
  className,
}: {
  grupos: GrupoDivergencia[]
  onPagina?: (d: DivergenciaPagina) => void
  className?: string
}) {
  if (!grupos.length) return null
  return (
    <p className={cn("flex items-start gap-1.5 text-xs text-amber-800", className)}>
      <AlertTriangleIcon className="mt-px size-3.5 shrink-0" aria-hidden />
      <span>
        {grupos.map((g, i) => (
          <Fragment key={g.frase}>
            {i > 0 && " · "}
            {g.frase} {g.paginas.length === 1 ? "na pág." : "nas págs."}{" "}
            {g.paginas.map((d, j) => (
              <Fragment key={d.pagina}>
                {j > 0 && (j === g.paginas.length - 1 ? " e " : ", ")}
                {onPagina ? (
                  <button
                    type="button"
                    className="font-medium underline underline-offset-2 hover:text-amber-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/50 rounded-sm"
                    onClick={(e) => {
                      // Dentro do campo da Checklist, que tem clique próprio (o React propaga pelo portal da dica).
                      e.stopPropagation()
                      onPagina(d)
                    }}
                    aria-label={`Ver a página ${d.pagina} no documento`}
                  >
                    {d.pagina}
                  </button>
                ) : (
                  d.pagina
                )}
              </Fragment>
            ))}
          </Fragment>
        ))}
      </span>
    </p>
  )
}

/**
 * Só o ícone de aviso, ao lado do campo da Checklist; a mensagem ("Laudo sem
 * nome e sem CPF na pág. 5") vem numa caixa ao passar o mouse. Com `onPagina`,
 * os números da caixa continuam levando o documento à página.
 */
export function AvisoDivergencia({
  grupos,
  onPagina,
}: {
  grupos: GrupoDivergencia[]
  onPagina?: (d: DivergenciaPagina) => void
}) {
  if (!grupos.length) return null
  const texto = grupos
    .map((g) => `${g.frase} ${g.paginas.length === 1 ? "na pág." : "nas págs."} ${g.paginas.map((d) => d.pagina).join(", ")}`)
    .join(" · ")
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex shrink-0 text-amber-600" aria-label={texto} onClick={(e) => e.stopPropagation()}>
          <AlertTriangleIcon className="size-4" aria-hidden />
        </span>
      </TooltipTrigger>
      <TooltipContent side="top" className="max-w-80">
        <PaginasDivergentes grupos={grupos} onPagina={onPagina} />
      </TooltipContent>
    </Tooltip>
  )
}
