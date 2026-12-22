import { useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react"
import { CheckIcon, XIcon, InfoIcon, AlertTriangleIcon, ChevronDownIcon } from "lucide-react"

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { DataAntiga, DataDivergente, PessoaNoLaudo, TabelaComparacaoItem } from "@/types/process"
import { ParametroLido, SituacaoParametro } from "@/types/normalidade"
import { cn } from "@/lib/utils"
import { centralizarDepoisDoPdf } from "@/lib/rolagem"

// Define as props do componente, que agora recebe a tabela de comparação
export interface ExamesComparativoTableProps {
  tabela: TabelaComparacaoItem[];
  /**
   * Mostra o status "Só na lista do ASO" no lugar de "Encontrado" quando o nome
   * do exame só aparece na lista de procedimentos do ASO, sem resultado no PDF.
   * É só exibição: a decisão da IA não muda. A linha de origem fica nas
   * Evidências do modal. Só a tela do revisor liga; a da clínica e o chat
   * seguem como antes. Documento antigo, sem os campos, renderiza igual.
   *
   * Liga também o status "Laudo de outra pessoa": o laudo do exame traz nome e
   * CPF de quem não é o paciente do pedido (STC-947). Só com o nome diferente,
   * sem CPF, o status é o mais fraco "Nome diferente no laudo". Vale para
   * encontrado e extra; o motivo, com o nome e o CPF mascarado, fica no tooltip
   * da justificativa ("Passe o mouse").
   */
  mostrarEvidencia?: boolean;
  /**
   * Liga a coluna "Normalidade": os valores lidos no laudo para cada exame, por
   * nome do exame. Sem a prop, a tabela fica como antes (chat, tela da clínica).
   * `carregando` mostra a coluna vazia enquanto a leitura não chega.
   */
  normalidade?: { carregando: boolean; porExame: Record<string, ParametroLido[]> };
  /**
   * Liga o atalho até o PDF, como a lista de registros da Triagem BR NET: a
   * linha do exame é o registro, e clicar nela destaca no documento onde ele
   * aparece. `porExame` diz quantas ocorrências cada exame tem; clicar de novo
   * na mesma linha passa para a próxima. Exame sem ocorrência não é clicável.
   * Com `onLocalizarValor`, o valor lido na coluna Normalidade leva ao número
   * no laudo. Sem a prop, a tabela fica como antes (chat, tela da clínica).
   */
  localizar?: {
    porExame: Record<string, number>;
    /** O destaque na tela: um exame (e a ocorrência) ou um valor dele. */
    ativo?: { exame: string; indice: number; parametro?: string } | null;
    onLocalizar: (exame: string) => void;
    onLocalizarValor?: (exame: string, parametro: ParametroLido) => void;
  };
  /**
   * Liga a correção do revisor na Checagem (10/12/2026): o `valor` lido errado (null volta ao lido) e a `situacao`
   * ajustada para normal (null desfaz). Só os campos enviados mudam. Resolve com a mensagem de erro, ou null quando
   * gravou. Sem a prop, a leitura é só leitura.
   */
  corrigir?: (parametro: ParametroLido, mudanca: { valor?: number | null; situacao?: "normal" | null }) => Promise<string | null>;
  /**
   * Para a tabela dos exames além do previsto no BRNET: o cabeçalho da primeira
   * coluna e o status no lugar de "Extra no OCR". Sem eles, fica como antes.
   */
  rotuloColunaExame?: string;
  rotuloExtra?: string;
}

const SITUACAO: Record<SituacaoParametro, { label: string; className: string }> = {
  acima: { label: "▲ Acima", className: "bg-red-100 text-red-700 border-red-300" },
  abaixo: { label: "▼ Abaixo", className: "bg-amber-100 text-amber-700 border-amber-300" },
  alterado: { label: "Alterado", className: "bg-red-100 text-red-700 border-red-300" },
  normal: { label: "Normal", className: "bg-emerald-100 text-emerald-700 border-emerald-300" },
  sem_resultado: { label: "Não lido", className: "bg-slate-100 text-slate-600 border-slate-300" },
  sem_referencia: { label: "Sem referência", className: "bg-slate-100 text-slate-600 border-slate-300" },
  depende_sexo: { label: "Confira o sexo", className: "bg-violet-100 text-violet-700 border-violet-300" },
};

/** Conclusão de laudo que não é de laboratório (audiometria, ECG, RX...): sem faixa e sem correção do valor. */
export const ehLaudo = (p: ParametroLido) => p.chave.startsWith("laudo_");

export const foraDaFaixa = (p: ParametroLido) =>
  p.situacao === "acima" || p.situacao === "abaixo" || p.situacao === "alterado";

/**
 * Tira o selo "Só na lista do ASO" do exame com o valor lido no laudo: o selo é gravado no envio, por busca do nome, e
 * o laudo às vezes imprime outro ("Hormônio Tireoestimulante" para o TSH). O envio novo já sai sem ele; aqui valem os
 * documentos gravados antes (22/12/2026). Mesma régua do back-end (`tirar_selo_com_valor_lido`): um terço dos parâmetros, para
 * um "Eritrócitos" da urina não valer como hemograma.
 */
export function semSeloComValorLido(
  tabela: TabelaComparacaoItem[],
  porExame?: Record<string, ParametroLido[]>,
): TabelaComparacaoItem[] {
  if (!porExame) return tabela;
  return tabela.map((item) => {
    if (item.evidencia !== "so_lista") return item;
    const parametros = porExame[item.exame]?.filter((p) => !ehLaudo(p)) ?? [];
    const lidos = parametros.filter((p) => p.situacao !== "sem_resultado").length;
    if (lidos === 0 || lidos * 3 < parametros.length) return item;
    return {
      ...item,
      evidencia: "com_resultado",
      justificativa: item.justificativa_comparacao ?? item.justificativa,
    };
  });
}

// O documento não diz o sexo e o valor só é normal pela faixa de um deles: não conta como alterado, mas vem junto
// dos alterados e pode ser marcado como normal pelo revisor.
const pedeConferencia = (p: ParametroLido) => foraDaFaixa(p) || p.situacao === "depende_sexo";

// Quantos parâmetros a célula mostra de início e a cada "Mostrar mais". O
// hemograma completo tem mais de 20 e o toxicológico uma linha por substância.
const PASSO_PARAMETROS = 3;
// Os de sempre do hemograma vêm logo depois dos alterados.
const PARAMETROS_PRINCIPAIS = new Set(["hemoglobina", "leucocitos", "plaquetas"]);

/** Fora da faixa primeiro, depois os principais; no resto, a ordem do laudo. */
function priorizarParametros(parametros: ParametroLido[]): ParametroLido[] {
  const peso = (p: ParametroLido) => (pedeConferencia(p) ? 0 : PARAMETROS_PRINCIPAIS.has(p.chave) ? 1 : 2);
  return [...parametros].sort((a, b) => peso(a) - peso(b));
}

/** "1,5" ou "1.5" → 1.5; "3.500" (milhar) → 3500. Vazio ou inválido → null. */
function lerNumero(texto: string): number | null {
  let t = texto.trim().replace(/\s/g, "");
  if (!t) return null;
  if (/^\d{1,3}(\.\d{3})+(,\d+)?$/.test(t)) t = t.replace(/\./g, "");
  t = t.replace(",", ".");
  return /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : null;
}

/**
 * Correção do revisor embaixo do valor: "Corrigir" abre o campo para digitar o valor certo do laudo (só valor
 * numérico), e "Marcar como normal" ajusta o que veio fora da faixa ou alterado, como o "Corrigir leitura" da tela do
 * médico. As duas valem também na conduta.
 */
function CorrecaoDoValor({ parametro, onCorrigir }: {
  parametro: ParametroLido;
  onCorrigir: NonNullable<ExamesComparativoTableProps["corrigir"]>;
}) {
  const [aberto, setAberto] = useState(false);
  const [texto, setTexto] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [gravando, setGravando] = useState(false);
  const parar = (e: MouseEvent | KeyboardEvent) => e.stopPropagation();
  const gravar = async (mudanca: { valor?: number | null; situacao?: "normal" | null }) => {
    setGravando(true);
    const falha = await onCorrigir(parametro, mudanca);
    setGravando(false);
    setErro(falha);
    if (!falha) setAberto(false);
  };
  const salvar = () => {
    const valor = lerNumero(texto);
    if (valor === null) return setErro("Digite um número.");
    void gravar({ valor });
  };
  const link = "text-[11px] font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30 disabled:opacity-50";
  if (!aberto) {
    const numerico = parametro.valor !== null;
    const ajustado = !!parametro.situacao_lida;
    return (
      <span className="flex flex-col gap-0.5" onClick={parar}>
        {(numerico || parametro.valor_lido) && (
          <span className="inline-flex flex-wrap items-center gap-2">
            {parametro.valor_lido && (
              <span className="text-[11px] text-muted-foreground">Corrigido · lido no laudo: {parametro.valor_lido}</span>
            )}
            <button
              type="button"
              className={link}
              onClick={() => {
                setTexto(parametro.valor_texto ?? "");
                setErro(null);
                setAberto(true);
              }}
            >
              {parametro.valor_lido ? "Alterar valor" : "Corrigir valor"}
            </button>
            {parametro.valor_lido && (
              <button type="button" className={cn(link, "text-muted-foreground")} disabled={gravando} onClick={() => void gravar({ valor: null })}>
                Desfazer
              </button>
            )}
          </span>
        )}
        {ajustado ? (
          <span className="inline-flex flex-wrap items-center gap-2">
            <span className="text-[11px] text-muted-foreground">
              Ajustado para normal · leitura: {SITUACAO[parametro.situacao_lida as SituacaoParametro]?.label ?? parametro.situacao_lida}
            </span>
            <button type="button" className={cn(link, "text-muted-foreground")} disabled={gravando} onClick={() => void gravar({ situacao: null })}>
              Desfazer ajuste
            </button>
          </span>
        ) : pedeConferencia(parametro) && (
          <span>
            <button type="button" className={link} disabled={gravando} onClick={() => void gravar({ situacao: "normal" })}>
              Marcar como normal
            </button>
          </span>
        )}
        {erro && <span className="text-[11px] text-red-700">{erro}</span>}
      </span>
    );
  }
  return (
    <span className="mt-1 inline-flex flex-wrap items-center gap-2" onClick={parar} onKeyDown={parar}>
      <label className="text-[11px] text-muted-foreground" htmlFor={`corrigir-${parametro.chave}`}>
        Valor no laudo
      </label>
      <input
        id={`corrigir-${parametro.chave}`}
        autoFocus
        inputMode="decimal"
        value={texto}
        onChange={(e) => setTexto(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") salvar();
          if (e.key === "Escape") setAberto(false);
        }}
        className="h-7 w-24 rounded border px-1.5 text-xs"
        aria-invalid={!!erro}
      />
      {parametro.unidade && <span className="text-[11px] text-muted-foreground">{parametro.unidade}</span>}
      <button type="button" className={link} disabled={gravando} onClick={salvar}>
        {gravando ? "Salvando…" : "Salvar"}
      </button>
      <button type="button" className={cn(link, "text-muted-foreground")} disabled={gravando} onClick={() => setAberto(false)}>
        Cancelar
      </button>
      {erro && <span className="w-full text-[11px] text-red-700">{erro}</span>}
    </span>
  );
}

/**
 * O quanto a célula de Normalidade mostra na Checagem (11/12/2026): fechada, só a etiqueta (Alterado, Normal);
 * no 1º clique no exame, só os valores fora da faixa; no 2º, todos. Exame sem valor alterado vai direto a todos.
 */
export type NivelNormalidade = "fechada" | "alterados" | "todos";

/** O próximo nível com o clique no exame. */
export function proximoNivel(nivel: NivelNormalidade, parametros?: ParametroLido[]): NivelNormalidade {
  if (nivel === "fechada" && parametros?.some(pedeConferencia)) return "alterados";
  return "todos";
}

/** A etiqueta da célula fechada: Alterado com algum valor fora da faixa, Confira o sexo com algum que depende do sexo,
 * Normal com algum normal e nenhum fora. */
function etiquetaDoExame(parametros: ParametroLido[]) {
  if (parametros.some(foraDaFaixa)) return SITUACAO.alterado;
  if (parametros.some((p) => p.situacao === "depende_sexo")) return SITUACAO.depende_sexo;
  if (parametros.some((p) => p.situacao === "normal")) return SITUACAO.normal;
  return SITUACAO[parametros[0].situacao];
}

export function CelulaNormalidade({ faltante = false, parametros, carregando, onLocalizar, ativo, onCorrigir, nivel = "todos", onNivel }: {
  /** Exame faltante não tem laudo para ler: a célula fica com "—". */
  faltante?: boolean; parametros?: ParametroLido[]; carregando: boolean;
  /** Leva ao valor no PDF. Sem ela, ou sem posição do valor, o valor é texto. */
  onLocalizar?: (parametro: ParametroLido) => void;
  /** `chave` do parâmetro destacado no PDF agora. */
  ativo?: string | null;
  /** Correção do valor lido; só aparece em valor numérico. */
  onCorrigir?: ExamesComparativoTableProps["corrigir"];
  /**
   * O que está à mostra. Quem controla é a tabela da Checagem: o clique em qualquer ponto da linha do exame avança
   * (`proximoNivel`). Sem `onNivel` (tabela dos valores lidos sem o BR NET), a célula mostra todos.
   */
  nivel?: NivelNormalidade;
  onNivel?: (nivel: NivelNormalidade) => void;
}) {
  const [visiveis, setVisiveis] = useState(PASSO_PARAMETROS);
  if (faltante) return <span className="text-muted-foreground">—</span>;
  if (carregando) return <span className="text-xs text-muted-foreground">Lendo…</span>;
  if (!parametros?.length) return <span className="text-xs text-muted-foreground">Não se aplica</span>;
  const ordenados = priorizarParametros(parametros);
  const restantes = ordenados.length - visiveis;
  // Os botões ficam dentro da linha da tabela, que localiza o exame no PDF ao
  // clicar: o clique para aqui.
  const mudar = (e: MouseEvent, quantos: number) => {
    e.stopPropagation();
    setVisiveis(quantos);
  };
  const classeLink =
    "rounded-sm underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30";
  if (nivel === "fechada" && onNivel) {
    const etiqueta = etiquetaDoExame(ordenados);
    // Botão só para o teclado: o clique é da linha inteira, que avança o nível (e abre o exame no documento).
    return (
      <button type="button" aria-expanded={false} title="Clique no exame para ver os valores" className={cn(classeLink, "block text-left text-xs leading-4")}>
        <span className={`rounded border px-1.5 py-px text-[11px] font-medium ${etiqueta.className}`}>{etiqueta.label}</span>
        <span className="ml-2 text-[11px] text-muted-foreground">Clique para detalhar</span>
      </button>
    );
  }
  const alterados = ordenados.filter(pedeConferencia);
  const soAlterados = nivel === "alterados" && onNivel && alterados.length > 0;
  const mostrados = soAlterados ? alterados : ordenados.slice(0, visiveis);
  return (
    <div className="flex flex-col gap-1.5">
      {onNivel && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onNivel("fechada");
          }}
          aria-expanded
          className="inline-flex w-fit items-center gap-1 rounded-sm text-[11px] font-medium text-muted-foreground underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
        >
          <ChevronDownIcon className="size-3.5" aria-hidden />
          Recolher
        </button>
      )}
      {mostrados.map((p) => {
        const sit = SITUACAO[p.situacao];
        // Conclusão de laudo achada no PDF sem frase própria (alterado sem achado escrito): o clique leva à linha dela.
        const rotulo = p.valor_texto || (ehLaudo(p) && p.localizacao ? "ver no PDF" : null);
        return (
          <div key={p.chave} className="text-xs leading-tight">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-muted-foreground">{p.nome}</span>
              {rotulo && (p.localizacao && onLocalizar ? (
                // O tooltip avisa que o valor leva ao PDF; o `title` nativo demorava e ninguém via (15/12/2026).
                <Tooltip>
                  <TooltipTrigger asChild>
                    <button
                      type="button"
                      onClick={(e) => {
                        // O valor tem destaque próprio; não deixa a linha tratar o clique.
                        e.stopPropagation()
                        onLocalizar(p)
                      }}
                      aria-label={`${rotulo}${p.unidade ? ` ${p.unidade}` : ""}: ver este valor no PDF`}
                      className={cn(
                        "rounded-sm px-0.5 font-semibold underline decoration-dotted underline-offset-4 hover:decoration-solid focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30",
                        // Mesmo marca-texto do trecho no PDF.
                        ativo === p.chave ? "bg-yellow-300/80 text-foreground" : "text-foreground hover:text-primary",
                      )}
                    >
                      {rotulo}{p.unidade ? ` ${p.unidade}` : ""}
                    </button>
                  </TooltipTrigger>
                  <TooltipContent className="text-xs">
                    {ativo === p.chave ? "Marcado em amarelo no PDF" : "Clique para ir a este valor no PDF"}
                  </TooltipContent>
                </Tooltip>
              ) : (
                <span className="font-semibold text-foreground">
                  {rotulo}{p.unidade ? ` ${p.unidade}` : ""}
                </span>
              ))}
              <span className={`rounded border px-1.5 py-px text-[11px] font-medium ${sit.className}`}>{sit.label}</span>
            </div>
            <div className="text-[11px] text-muted-foreground">
              {p.detalhe
                ? p.detalhe
                : p.situacao === "sem_resultado"
                ? "Valor não encontrado no PDF"
                : p.situacao === "sem_referencia"
                  ? "Faixa de referência não identificada no laudo"
                  : `Ref. do laudo: ${p.referencia}`}
            </div>
            {onCorrigir && !ehLaudo(p) && (p.valor !== null || pedeConferencia(p) || !!p.situacao_lida) && (
              <CorrecaoDoValor parametro={p} onCorrigir={onCorrigir} />
            )}
          </div>
        );
      })}
      {soAlterados && alterados.length < ordenados.length && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onNivel?.("todos");
          }}
          className={cn(classeLink, "w-fit text-[11px] font-medium text-primary")}
        >
          Ver todos ({ordenados.length})
        </button>
      )}
      {!soAlterados && ordenados.length > PASSO_PARAMETROS && (
        <div className="flex flex-wrap gap-3 text-[11px] font-medium">
          {restantes > 0 && (
            <button
              type="button"
              onClick={(e) => mudar(e, visiveis + PASSO_PARAMETROS)}
              className="text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
            >
              Mostrar mais {Math.min(PASSO_PARAMETROS, restantes)} ({restantes} {restantes === 1 ? "restante" : "restantes"})
            </button>
          )}
          {/* Com 3 ou menos faltando, "Mostrar mais" já abre tudo. */}
          {restantes > PASSO_PARAMETROS && (
            <button
              type="button"
              onClick={(e) => mudar(e, ordenados.length)}
              className="text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
            >
              Mostrar todos ({ordenados.length})
            </button>
          )}
          {visiveis > PASSO_PARAMETROS && (
            <button
              type="button"
              onClick={(e) => mudar(e, PASSO_PARAMETROS)}
              className="text-muted-foreground underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30"
            >
              Mostrar menos
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// Função auxiliar para obter o ícone e a cor com base no status do exame
function getConformidade(status: TabelaComparacaoItem['status'], rotuloExtra = "Extra no OCR") {
  switch (status) {
    case "encontrado":
      return { 
        label: "Encontrado", 
        icon: <CheckIcon className="inline-flex stroke-emerald-600" size={16} />, 
        color: "text-emerald-600" 
      };
    case "faltante":
      return { 
        label: "Faltante", 
        icon: <XIcon className="inline-flex stroke-red-600" size={16} />, 
        color: "text-red-600" 
      };
    case "extra_no_ocr":
      return { 
        label: rotuloExtra, 
        icon: <AlertTriangleIcon className="inline-flex stroke-yellow-500" size={16} />, 
        color: "text-yellow-500" 
      };
    // O status "parcialmente_encontrado" pode ser tratado visualmente aqui se necessário
    default:
      return { label: "-", icon: null, color: "text-muted-foreground" };
  }
}

// Status exibido para o exame encontrado só na lista do ASO. A IA continua
// dando o exame como encontrado; a tela avisa o revisor para conferir no PDF.
const SO_NA_LISTA = {
  label: "Só na lista do ASO",
  icon: <AlertTriangleIcon className="inline-flex stroke-yellow-500" size={16} />,
  color: "text-yellow-500",
};

// Status exibido para o exame cujo laudo traz nome e CPF de outra pessoa. É
// aviso, como o "Só na lista do ASO": a IA não muda a decisão, o revisor confere.
const OUTRA_PESSOA = {
  label: "Laudo de outra pessoa",
  icon: <AlertTriangleIcon className="inline-flex stroke-yellow-500" size={16} />,
  color: "text-yellow-500",
};

// O mesmo aviso quando só o nome é diferente, sem CPF para confirmar: pode ser
// laudo de outro colaborador, ou nome escrito à mão que o OCR leu mal.
const NOME_DIFERENTE = {
  ...OUTRA_PESSOA,
  label: "Nome diferente no laudo",
};

// Status exibido para o exame cuja coleta é muito anterior ao ASO. A IA rejeita o
// documento por isso (STC-991); o revisor libera quando o cliente autorizou.
const DATA_ANTIGA = {
  label: "Data antiga",
  icon: <AlertTriangleIcon className="inline-flex stroke-yellow-500" size={16} />,
  color: "text-yellow-500",
};

// Laudo com data longe da data do exame na lista do ASO (15/12/2026): só aviso.
const DATA_DIVERGENTE = {
  label: "Data diferente do ASO",
  icon: <AlertTriangleIcon className="inline-flex stroke-yellow-500" size={16} />,
  color: "text-yellow-500",
};

export function motivoDataDivergente(data: DataDivergente): string {
  const dias = Math.abs(data.dias);
  const quando = data.dias > 0 ? `${dias} dias antes` : `${dias} dias depois`;
  const pagina = data.pagina ? ` (página ${data.pagina})` : "";
  return `O laudo${pagina} é de ${data.data_laudo}, ${quando} da data do exame no ASO (${data.data_lista}). Confira se o laudo é deste atendimento.`;
}

// De onde vem o aviso, com as duas datas.
export function motivoDataAntiga(data: DataAntiga): string {
  const referencia = data.referencia === "aso" ? `do ASO (${data.data_referencia})` : "da análise do documento";
  return `Coleta em ${data.data_exame}, ${data.dias} dias antes ${referencia}. Libere só se o cliente autorizou o exame antigo.`;
}

export function temCpf(pessoa: PessoaNoLaudo): boolean {
  return Boolean(pessoa.cpf);
}

function descreverPessoa(pessoa: PessoaNoLaudo): string {
  const detalhes = [pessoa.cpf && `CPF ${pessoa.cpf}`, pessoa.pagina && `página ${pessoa.pagina}`].filter(Boolean);
  return detalhes.length ? `${pessoa.nome} (${detalhes.join(", ")})` : pessoa.nome;
}

// O motivo do aviso, com quem é a outra pessoa.
export function motivoOutraPessoa(pessoas: PessoaNoLaudo[]): string {
  const comCpf = pessoas.filter(temCpf);
  const soNome = pessoas.filter((p) => !temCpf(p));
  const frases = [];
  if (comCpf.length) {
    frases.push(
      `O laudo traz nome e CPF de quem não é o paciente do pedido: ${comCpf.map(descreverPessoa).join("; ")}. ` +
        "Confira se o laudo é de outro colaborador.",
    );
  }
  if (soNome.length) {
    frases.push(
      `O laudo traz um nome diferente do paciente do pedido, sem CPF para confirmar: ${soNome.map(descreverPessoa).join("; ")}. ` +
        "Pode ser laudo de outro colaborador ou o nome mal lido pelo OCR; confira no PDF.",
    );
  }
  return frases.join(" ");
}

// Componente da tabela de comparação de exames
/**
 * A ordem em que a tabela mostra os exames. Com a normalidade, primeiro os de
 * valor fora da faixa, depois os com valores lidos, depois o resto (11/12/2026).
 * Dentro de cada grupo: os "encontrados", os "faltantes", os "extras"; com a
 * evidência ligada, o laudo de outra pessoa e depois os "só na lista do ASO"
 * abrem o seu grupo (o status não muda, mas são os que o revisor precisa
 * conferir no PDF). O sort é estável: fora isso, a ordem do back-end se mantém. Exportada para quem precisa seguir a mesma sequência — o
 * botão que passa de exame em exame no PDF.
 */
export function ordenarComparativo(
  tabela: TabelaComparacaoItem[],
  mostrarEvidencia = false,
  normalidade?: Record<string, ParametroLido[]>,
): TabelaComparacaoItem[] {
  const ehSoLista = (item: TabelaComparacaoItem) =>
    mostrarEvidencia && item.evidencia === "so_lista";
  const temAlterado = (item: TabelaComparacaoItem) =>
    Boolean(normalidade?.[item.exame]?.some(foraDaFaixa));
  // Normalidade primeiro (11/12/2026): os exames com valor alterado, depois os com valores lidos, depois o resto.
  const pesoNormalidade = (item: TabelaComparacaoItem) =>
    temAlterado(item) ? 0 : item.status !== "faltante" && normalidade?.[item.exame]?.length ? 1 : 2;
  const ehDataAntiga = (item: TabelaComparacaoItem) =>
    mostrarEvidencia && Boolean(item.data_antiga || item.data_divergente);
  // Nome e CPF de outra pessoa primeiro, depois só o nome.
  const pesoOutraPessoa = (item: TabelaComparacaoItem) =>
    !mostrarEvidencia || !item.outra_pessoa?.length ? 0 : item.outra_pessoa.some(temCpf) ? 2 : 1;
  const getStatusOrder = (status: TabelaComparacaoItem['status']) => {
    switch (status) {
      case "encontrado":
        return 1;
      case "faltante":
        return 2;
      case "extra_no_ocr":
        return 3;
      default:
        return 4;
    }
  };
  return [...tabela].sort((a, b) => {
    const porNormalidade = pesoNormalidade(a) - pesoNormalidade(b);
    if (porNormalidade !== 0) return porNormalidade;
    const porStatus = getStatusOrder(a.status) - getStatusOrder(b.status);
    if (porStatus !== 0) return porStatus;
    const porOutraPessoa = pesoOutraPessoa(b) - pesoOutraPessoa(a);
    if (porOutraPessoa !== 0) return porOutraPessoa;
    const porSoLista = Number(ehSoLista(b)) - Number(ehSoLista(a));
    if (porSoLista !== 0) return porSoLista;
    return (Number(ehDataAntiga(b)) - Number(ehDataAntiga(a))) || (Number(temAlterado(b)) - Number(temAlterado(a)));
  });
}

export default function ExamesComparativoTable({
  tabela = [],
  mostrarEvidencia = false,
  normalidade,
  localizar,
  corrigir,
  rotuloColunaExame = "Exame Previsto",
  rotuloExtra,
}: ExamesComparativoTableProps) {
  const ehSoLista = (item: TabelaComparacaoItem) =>
    mostrarEvidencia && item.evidencia === "so_lista";
  const temAlterado = (item: TabelaComparacaoItem) =>
    Boolean(normalidade?.porExame[item.exame]?.some(foraDaFaixa));
  const sortedExames = ordenarComparativo(tabela, mostrarEvidencia, normalidade?.porExame);

  // Quem passa de exame em exame pelo botão do PDF não está olhando a lista: ela
  // rola junto, com a linha do exame em foco no meio. O clique na própria linha
  // (ou no valor lido) não rola: ela já está à vista, e a lista sairia de baixo
  // do cursor.
  const corpo = useRef<HTMLTableSectionElement>(null);
  const clicado = useRef<string | null>(null);
  const exameAtivo = localizar?.ativo?.exame;
  // Coluna Normalidade recolhida (11/12/2026): fechada, só a etiqueta; o clique em qualquer ponto da linha avança
  // para os alterados e depois para todos (`proximoNivel`). Ir ao documento pelas setas abre como o 1º clique.
  const [niveis, setNiveis] = useState<Record<string, NivelNormalidade>>({});
  const nivelDe = (exame: string): NivelNormalidade => niveis[exame] ?? "fechada";
  const mudarNivel = (exame: string, nivel: NivelNormalidade) =>
    setNiveis((atual) => (atual[exame] === nivel ? atual : { ...atual, [exame]: nivel }));
  // O exame que vai ao documento pelas setas do visualizador abre como no 1º clique; o clique na linha já avançou.
  useEffect(() => {
    if (!exameAtivo) return;
    setNiveis((atual) =>
      (atual[exameAtivo] ?? "fechada") !== "fechada"
        ? atual
        : { ...atual, [exameAtivo]: proximoNivel("fechada", normalidade?.porExame[exameAtivo]) },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- só quando o exame em foco muda
  }, [exameAtivo]);
  useEffect(() => {
    const daLista = clicado.current === exameAtivo;
    clicado.current = null;
    if (!exameAtivo || daLista) return;
    centralizarDepoisDoPdf(() => corpo.current?.querySelector('tr[aria-selected="true"]'));
  }, [exameAtivo]);

  return (
    <TooltipProvider>
      <Table className="w-full">
        <TableHeader>
          <TableRow>
            <TableHead className={normalidade ? "w-[30%]" : "w-2/5"}>{rotuloColunaExame}</TableHead>
            <TableHead className={normalidade ? "w-[15%] text-center" : "w-1/5 text-center"}>Status</TableHead>
            {normalidade && (
              <TableHead className="w-[38%] text-left">
                Normalidade
                {/* Dica curta de que o valor leva ao PDF (15/12/2026); o `title` do valor sozinho passava despercebido. */}
                {localizar?.onLocalizarValor && <span className="ml-1.5 text-[11px] font-normal text-muted-foreground">· clique no valor para vê-lo no PDF</span>}
              </TableHead>
            )}
            <TableHead className={normalidade ? "w-[17%] text-left" : "w-2/5 text-left"}>Justificativa</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody ref={corpo}>
          {sortedExames.map((item, index) => {
            const outrasPessoas = mostrarEvidencia ? item.outra_pessoa ?? [] : [];
            const dataAntiga = mostrarEvidencia ? item.data_antiga : undefined;
            const dataDivergente = mostrarEvidencia ? item.data_divergente : undefined;
            const conf = outrasPessoas.length
              ? outrasPessoas.some(temCpf)
                ? OUTRA_PESSOA
                : NOME_DIFERENTE
              : ehSoLista(item)
                ? SO_NA_LISTA
                : dataAntiga
                  ? DATA_ANTIGA
                  : dataDivergente
                    ? DATA_DIVERGENTE
                    : getConformidade(item.status, rotuloExtra);
            const localizavel = Boolean(localizar?.porExame[item.exame]);
            const selecionado = localizar?.ativo?.exame === item.exame;
            const comValores = Boolean(normalidade?.porExame[item.exame]?.length) && item.status !== "faltante";
            return (
              <TableRow
                key={`${item.exame}-${index}`}
                onClick={
                  localizavel || comValores
                    ? () => {
                        if (comValores) mudarNivel(item.exame, proximoNivel(nivelDe(item.exame), normalidade?.porExame[item.exame]));
                        if (!localizavel) return;
                        clicado.current = item.exame;
                        localizar?.onLocalizar(item.exame);
                      }
                    : undefined
                }
                aria-selected={localizavel ? selecionado : undefined}
                className={cn(
                  (localizavel || comValores) && "cursor-pointer",
                  temAlterado(item) && "shadow-[inset_3px_0_0_0_rgb(220_38_38)]",
                  selecionado && "bg-cyan-50/70 hover:bg-cyan-50/70",
                  selecionado && !temAlterado(item) && "shadow-[inset_2px_0_0_0_var(--primary)]",
                ) || undefined}
              >
                <TableCell className={cn("font-medium align-top whitespace-normal", selecionado && "text-primary")}>
                  {localizavel ? (
                    // Só para o teclado: o clique é da linha inteira.
                    <button type="button" className="text-left rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30">
                      {item.exame}
                    </button>
                  ) : (
                    item.exame
                  )}
                </TableCell>
                <TableCell className={`text-center font-medium align-top ${conf.color}`}>
                  <div className="flex flex-col items-center justify-center gap-1">
                    {conf.icon}
                    <span className="text-xs mt-1">{conf.label}</span>
                  </div>
                </TableCell>
                {normalidade && (
                  <TableCell className="align-top whitespace-normal">
                    <CelulaNormalidade
                      faltante={item.status === "faltante"}
                      parametros={normalidade.porExame[item.exame]}
                      carregando={normalidade.carregando}
                      onLocalizar={
                        localizar?.onLocalizarValor
                          ? (p) => {
                              clicado.current = item.exame;
                              localizar.onLocalizarValor?.(item.exame, p);
                            }
                          : undefined
                      }
                      ativo={localizar?.ativo?.exame === item.exame ? localizar.ativo.parametro : null}
                      nivel={nivelDe(item.exame)}
                      onNivel={(nivel) => mudarNivel(item.exame, nivel)}
                      onCorrigir={corrigir}
                    />
                  </TableCell>
                )}
                <TableCell className="text-sm text-muted-foreground align-top">
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span className="inline-flex items-center gap-2 text-muted-foreground">
                        <InfoIcon className="size-4 cursor-help text-muted-foreground" />
                        <span className="text-xs">Passe o mouse</span>
                      </span>
                    </TooltipTrigger>
                    <TooltipContent className="max-w-md space-y-2">
                      {outrasPessoas.length > 0 && <p>{motivoOutraPessoa(outrasPessoas)}</p>}
                      {dataAntiga && <p>{motivoDataAntiga(dataAntiga)}</p>}
                      {dataDivergente && <p>{motivoDataDivergente(dataDivergente)}</p>}
                      <p>{item.justificativa}</p>
                    </TooltipContent>
                  </Tooltip>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </TooltipProvider>
  )
}

export type { TabelaComparacaoItem } from "@/types/process";
