"use client"

import { Fragment } from "react"
import { AlertTriangleIcon } from "lucide-react"

import { cn } from "@/lib/utils"
import { Badge } from "@/components/ui/badge"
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

/**
 * As páginas com CPF ou nome de outra pessoa (21/12/2026). São as que a Checagem
 * pede para conferir antes de aprovar, e o único alerta de outra pessoa da
 * Checklist fica no campo "Nome do paciente". Uma por página: com o CPF da outra
 * pessoa na página, vale o CPF (a prova mais forte); o nome vem de qualquer uma.
 * O laudo sem nome (ausente) continua só aviso, no ícone do campo.
 */
export function paginasDeOutraPessoa(lista: DivergenciaPagina[]): DivergenciaPagina[] {
  const porPagina = new Map<number, DivergenciaPagina>()
  for (const d of lista) {
    if (d.tipo !== "diferente") continue
    const atual = porPagina.get(d.pagina)
    if (!atual) {
      porPagina.set(d.pagina, d)
      continue
    }
    porPagina.set(d.pagina, {
      ...(d.campo === "cpf" ? d : atual),
      nome: atual.nome || d.nome,
    })
  }
  return Array.from(porPagina.values()).sort((a, b) => a.pagina - b.pagina)
}

/** Só o laudo sem nome (ausente): o aviso que continua no ícone do campo. */
export function divergenciasAusentes(lista: DivergenciaPagina[]): DivergenciaPagina[] {
  return lista.filter((d) => d.tipo === "ausente")
}

/** Os nomes lidos das outras pessoas, sem repetir. */
export function nomesLidos(paginas: DivergenciaPagina[]): string[] {
  return Array.from(new Set(paginas.map((d) => d.nome?.trim()).filter((n): n is string => Boolean(n))))
}

/** "pág. 13", "págs. 13 e 14", "págs. 3, 5 e 9". */
export function rotuloPaginas(paginas: number[]): string {
  const unicas = Array.from(new Set(paginas)).sort((a, b) => a - b)
  if (unicas.length === 1) return `pág. ${unicas[0]}`
  return `págs. ${unicas.slice(0, -1).join(", ")} e ${unicas[unicas.length - 1]}`
}

/**
 * O selo do campo "Nome do paciente" quando há página de outra pessoa: no lugar
 * do "Encontrado" verde, que dizia o contrário do aviso. Com o CPF da outra pessoa
 * é vermelho (outra pessoa de fato); só o nome, âmbar (pode ser nome mal lido).
 * Depois da conferência do revisor, "Conferido pelo revisor".
 */
export function SeloOutraPessoa({
  divergencias,
  conferido,
  onPagina,
}: {
  divergencias: DivergenciaPagina[]
  conferido: boolean
  /** Com ele, cada número leva o documento à página, como os da dica de antes. */
  onPagina?: (d: DivergenciaPagina) => void
}) {
  if (!divergencias.length) return null
  if (conferido) {
    return (
      <Badge variant="secondary" className="shrink-0 bg-sky-100 text-sky-800">
        Conferido pelo revisor
      </Badge>
    )
  }
  const cpf = divergencias.some((d) => d.campo === "cpf")
  const paginas = divergencias.filter((d, i) => divergencias.findIndex((o) => o.pagina === d.pagina) === i)
  return (
    <Badge
      variant="secondary"
      className={cn("shrink-0", cpf ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-900")}
    >
      {cpf ? "Dados de outra pessoa" : "Outro nome"} · {paginas.length === 1 ? "pág." : "págs."}{" "}
      {paginas.map((d, j) => (
        <Fragment key={d.pagina}>
          {j > 0 && (j === paginas.length - 1 ? " e " : ", ")}
          {onPagina ? (
            <button
              type="button"
              className={cn(
                "rounded-sm font-semibold underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2",
                cpf ? "hover:text-red-950 focus-visible:ring-red-400/50" : "hover:text-amber-950 focus-visible:ring-amber-400/50",
              )}
              onClick={(e) => {
                e.stopPropagation()
                onPagina(d)
              }}
              aria-label={`Ver a página ${d.pagina} no documento`}
              title={`Ver a página ${d.pagina} no documento`}
            >
              {d.pagina}
            </button>
          ) : (
            d.pagina
          )}
        </Fragment>
      ))}
    </Badge>
  )
}
