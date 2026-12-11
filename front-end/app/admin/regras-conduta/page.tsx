import { redirect } from "next/navigation"

/**
 * Endereço antigo da tela, que passou a se chamar Critérios de Aptidão (11/12/2026). Fica só para os links
 * já salvos ou compartilhados: leva ao endereço novo com a mesma empresa escolhida (`?empresa=`).
 */
export default async function RegrasCondutaAntiga({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>
}) {
  const parametros = new URLSearchParams()
  for (const [chave, valor] of Object.entries(await searchParams)) {
    for (const v of Array.isArray(valor) ? valor : valor === undefined ? [] : [valor]) parametros.append(chave, v)
  }
  const busca = parametros.toString()
  redirect(`/admin/criterios-aptidao${busca ? `?${busca}` : ""}`)
}
