"use client";

/**
 * Painel de curadoria do catálogo de exames similares (refeito na STC-1338, 17/12/2026: abas com
 * sublinhado, Base de exames com painel lateral de variações, filtros reunidos em "Status", paginação,
 * renomear variação, "Desfazer" ao vincular e ordenação dos novos do BRNET).
 *
 * Modelo de dois níveis: um exame pai (nome canônico, o mesmo que o BRNET usa)
 * e N variações — os nomes alternativos que aparecem nos documentos.
 *
 * Nesta fase o painel só cataloga. O motor de comparação continua lendo os
 * artefatos de disco; a geração de vetor e a troca da fonte vêm depois.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSession } from "next-auth/react";
import { AppSidebar } from "@/components/app-sidebar";
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import UserDropdown from "@/components/user-dropdown";
import { RequireRole } from "@/components/require-role";
import { usePermissions } from "@/hooks/usePermissions";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  ArrowDownWideNarrow,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FileText,
  GitFork,
  Info,
  Link2,
  ListFilter,
  MoreHorizontal,
  Plus,
  Search,
  TriangleAlert,
  X,
} from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SelectGroup,
  SelectLabel,
  SelectSeparator,
} from "@/components/ui/select";
import { API_ENDPOINTS } from "@/lib/config";
import { authFetch } from "@/lib/auth-fetch";

interface ExamVariation {
  id: string;
  parent_id: string;
  name: string;
  name_normalized: string;
  is_active: boolean;
  source: string | null;
  occurrences: number | null;
}

interface ExamParent {
  id: string;
  name: string;
  name_normalized: string;
  status: "ativo" | "quarentena";
  is_external: boolean;
  is_active: boolean;
  source: string | null;
  notes: string | null;
  variation_count: number;
}

interface ExamParentDetail extends ExamParent {
  variations: ExamVariation[];
}

interface ExamConflict {
  id: string;
  name: string;
  candidate_parents: string[];
  source: string | null;
}

interface ExamPendency {
  name: string;
  name_normalized: string;
  documents: number;
  requests: number;
  never_found: boolean;
  /** Pai ativo com o mesmo nome normalizado; null = sem pai no catálogo. */
  parent_id: string | null;
  /** Documento mais recente em que o BRNET pediu o exame. */
  last_requested_at: string | null;
}

interface CatalogStats {
  parents_total: number;
  parents_ativo: number;
  parents_quarentena: number;
  parents_sem_variacao: number;
  variations_total: number;
  conflicts_pending: number;
  terms_without_vector?: number;
  pendencies_total?: number;
  brnet_never_found?: number;
}

/**
 * Palavras que não distinguem um exame de outro. Sem tirá-las, "AVALIAÇÃO
 * PSICOSSOCIAL" sugeriria todas as outras avaliações e "CICLOHEXANOL URINÁRIO"
 * todos os metais urinários.
 */
const PALAVRAS_GENERICAS = new Set([
  "DE", "DA", "DO", "DAS", "DOS", "COM", "SEM", "PARA", "POR", "NO", "NA", "E",
  "EXAME", "TESTE", "DOSAGEM", "PESQUISA", "AVALIACAO", "RADIOGRAFIA", "RX",
  "URINA", "URINARIO", "URINARIA", "SANGUE", "SANGUINEO", "SERICO", "SERICA",
  "PLASMATICO", "TOTAL", "AP", "PA", "PERFIL", "BILATERAL", "DIREITO", "ESQUERDO",
  // Comuns a famílias inteiras: "ÁCIDO" ligava todos os ácidos entre si,
  // "IGG"/"IGM" todas as sorologias, "METIL" cetona a ácido metil-hipúrico.
  "ACIDO", "IGG", "IGM", "ANTI", "LIVRE", "METIL",
]);

function palavrasDistintivas(nome: string): string[] {
  return nome
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, " ")
    .split(" ")
    .filter((p) => p.length >= 3 && !PALAVRAS_GENERICAS.has(p));
}

/** Mesma palavra, ou mesmo radical de 6 letras (CARDIOLOGIA × CARDIOLÓGICA). */
function mesmaPalavra(a: string, b: string): boolean {
  return a === b || (a.length >= 6 && b.length >= 6 && a.slice(0, 6) === b.slice(0, 6));
}

/**
 * Exames pai que parecem ser o mesmo exame da pendência, pelas palavras que
 * distinguem um exame de outro. É só sugestão para o curador: a escolha final
 * continua no seletor, com todos os exames abaixo dos sugeridos.
 */
function sugerirPais(nome: string, pais: ExamParent[], limite = 3): ExamParent[] {
  const alvo = palavrasDistintivas(nome);
  if (alvo.length === 0) return [];
  return pais
    .map((pai) => {
      const doPai = palavrasDistintivas(pai.name);
      const comuns = alvo.filter((p) => doPai.some((q) => mesmaPalavra(p, q))).length;
      return { pai, comuns, cobertura: comuns / Math.max(alvo.length, doPai.length) };
    })
    .filter((s) => s.comuns > 0)
    .sort((a, b) => b.comuns - a.comuns || b.cobertura - a.cobertura)
    .slice(0, limite)
    .map((s) => s.pai);
}

/** Limites do nome, espelhados de `ExamParentCreate`/`ExamVariationCreate` no back-end. */
const NOME_MIN = 2;
const NOME_MAX = 180;

/** Motivo pelo qual um nome não pode ser enviado, ou null se estiver ok. */
function problemaNoNome(nome: string, rotulo = "O nome"): string | null {
  const limpo = nome.trim();
  if (limpo.length < NOME_MIN) return `${rotulo} precisa ter pelo menos ${NOME_MIN} caracteres`;
  if (limpo.length > NOME_MAX) return `${rotulo} pode ter no máximo ${NOME_MAX} caracteres`;
  return null;
}

/**
 * Mensagem de erro da API, SEMPRE como texto.
 *
 * O FastAPI responde 422 com `detail` sendo uma LISTA de objetos
 * ({type, loc, msg, input, ctx}). Repassar isso direto para o toast derrubava a
 * aplicação inteira ("Objects are not valid as a React child"), porque o
 * Toaster fica no layout raiz. Aqui a lista vira uma frase em português.
 */
async function mensagemDeErro(response: Response, fallback: string): Promise<string> {
  try {
    const corpo = await response.json();
    const detail = corpo?.detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) {
      const frases = detail.map((erro) => {
        const ctx = erro?.ctx ?? {};
        if (erro?.type === "string_too_short") return `precisa ter pelo menos ${ctx.min_length ?? NOME_MIN} caracteres`;
        if (erro?.type === "string_too_long") return `pode ter no máximo ${ctx.max_length ?? NOME_MAX} caracteres`;
        return null;
      });
      const conhecidas = frases.filter((f): f is string => Boolean(f));
      if (conhecidas.length > 0) return `${fallback}: o nome ${conhecidas.join("; ")}`;
    }
    return fallback;
  } catch {
    return fallback;
  }
}

interface CamposVariacaoProps {
  valores: string[];
  erros?: (string | null)[];
  onChange: (valores: string[]) => void;
  placeholder?: string;
  disabled?: boolean;
}

/**
 * Lista de campos de variação com "+ Adicionar" e remoção por linha.
 *
 * Sempre mantém pelo menos um campo aberto: remover o último apenas o limpa,
 * para o formulário nunca ficar sem lugar onde digitar.
 */
function CamposVariacao({
  valores,
  erros,
  onChange,
  placeholder = "ex: transaminase pirúvica",
  disabled = false,
}: CamposVariacaoProps) {
  const refs = useRef<(HTMLInputElement | null)[]>([]);
  const focarUltimo = useRef(false);

  useEffect(() => {
    if (!focarUltimo.current) return;
    focarUltimo.current = false;
    refs.current[valores.length - 1]?.focus();
  }, [valores.length]);

  const alterar = (indice: number, valor: string) =>
    onChange(valores.map((atual, i) => (i === indice ? valor : atual)));

  const remover = (indice: number) => {
    const restantes = valores.filter((_, i) => i !== indice);
    onChange(restantes.length > 0 ? restantes : [""]);
  };

  const adicionar = () => {
    focarUltimo.current = true;
    onChange([...valores, ""]);
  };

  return (
    <div className="space-y-2">
      {valores.map((valor, indice) => (
        <div key={indice}>
          <div className="flex items-center gap-2">
            <Input
              ref={(elemento) => {
                refs.current[indice] = elemento;
              }}
              placeholder={placeholder}
              value={valor}
              disabled={disabled}
              onChange={(e) => alterar(indice, e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                e.preventDefault();
                // Enter abre o próximo campo, para cadastrar vários em sequência.
                if (valor.trim() && indice === valores.length - 1) adicionar();
                else refs.current[indice + 1]?.focus();
              }}
              className={erros?.[indice] ? "border-red-500" : ""}
            />
            <Button
              type="button"
              variant="outline"
              size="icon"
              aria-label="Remover este campo"
              disabled={disabled || (valores.length === 1 && !valor)}
              onClick={() => remover(indice)}
            >
              ×
            </Button>
          </div>
          {erros?.[indice] && (
            <p className="text-xs text-red-500 mt-1">{erros[indice]}</p>
          )}
        </div>
      ))}

      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={adicionar}
        disabled={disabled}
      >
        + Adicionar variação
      </Button>
    </div>
  );
}

/** Exames por página na Base de exames (a lista vem inteira do servidor, até 500). */
const POR_PAGINA = 50;

type Situacao = "ativos" | "inativos" | "todos";
type Origem = "todas" | "ativo" | "quarentena";
type OrdemPendencias = "mais_pedidos" | "mais_recentes" | "alfabetica";

const ROTULO_SITUACAO: Record<Situacao, string> = { ativos: "Ativos", inativos: "Inativos", todos: "Todos" };
const ROTULO_ORIGEM: Record<"ativo" | "quarentena", string> = {
  ativo: "Confirmado no BRNET",
  quarentena: "Não encontrado",
};

/** Aba com sublinhado e contador. */
function Aba({
  ativa,
  rotulo,
  contador,
  destaque = false,
  onClick,
}: {
  ativa: boolean;
  rotulo: string;
  contador?: number;
  destaque?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={ativa}
      onClick={onClick}
      className={`-mb-px flex items-center gap-2 border-b-2 px-3.5 pb-2.5 pt-1 text-sm transition-colors ${
        ativa ? "border-[#0f2a44] font-semibold text-gray-900" : "border-transparent text-gray-600 hover:text-gray-900"
      }`}
    >
      {rotulo}
      {typeof contador === "number" && (
        <span
          className={`rounded-full px-1.5 py-0.5 text-[11px] font-semibold ${
            destaque && contador > 0 ? "bg-amber-100 text-amber-800" : "bg-gray-100 text-gray-600"
          }`}
        >
          {contador.toLocaleString("pt-BR")}
        </span>
      )}
    </button>
  );
}

/** Ponto colorido + texto: a situação sem virar um selo chamativo. */
function Situacao({ ativo }: { ativo: boolean }) {
  return (
    <span className={`inline-flex items-center gap-1.5 text-xs ${ativo ? "text-green-700" : "text-gray-500"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${ativo ? "bg-green-600" : "bg-gray-400"}`} />
      {ativo ? "Ativo" : "Inativo"}
    </span>
  );
}

export default function ExamesAdminPage() {
  const { data: session, status: statusSessao } = useSession();
  // Auditor (STC-1374): navega pelo catálogo, pendências e conflitos sem criar, vincular, editar nem resolver.
  const { somenteLeitura } = usePermissions();

  // Com DEV_AUTH_BYPASS não existe sessão do NextAuth, mas o proxy injeta o
  // Bearer do mesmo jeito. Esperar por session.user.email deixaria a tabela
  // presa no skeleton para sempre em dev.
  const bypassAuth =
    process.env.NODE_ENV !== "production" &&
    process.env.NEXT_PUBLIC_DEV_AUTH_BYPASS === "true";
  const podeCarregar = bypassAuth || !!session?.user?.email;

  const [aba, setAba] = useState<"pendencias" | "catalogo" | "conflitos">("pendencias");
  const [stats, setStats] = useState<CatalogStats | null>(null);
  const [parents, setParents] = useState<ExamParent[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  // Filtros da Base de exames. "Status" reúne a situação (ativo/inativo), o
  // "sem variações" e a origem (confirmado no BRNET / não encontrado), que eram
  // quatro controles soltos na barra.
  const [busca, setBusca] = useState("");
  const [buscaAplicada, setBuscaAplicada] = useState("");
  const [situacao, setSituacao] = useState<Situacao>("ativos");
  const [somenteSemVariacao, setSomenteSemVariacao] = useState(false);
  const [origem, setOrigem] = useState<Origem>("todas");
  const [pagina, setPagina] = useState(1);

  const [paraDesativar, setParaDesativar] = useState<ExamParent | null>(null);
  // Remover variação é exclusão definitiva: sempre passa por confirmação.
  const [paraRemover, setParaRemover] = useState<{
    id: string;
    nome: string;
    parentId: string;
    ocorrencias: number | null;
  } | null>(null);
  const [removendo, setRemovendo] = useState(false);
  const [alterandoSituacao, setAlterandoSituacao] = useState(false);

  // Exame aberto no painel lateral.
  const [expandido, setExpandido] = useState<string | null>(null);
  // Espelho síncrono de `expandido`, lido quando uma resposta chega.
  const expandidoRef = useRef<string | null>(null);
  const [detalhe, setDetalhe] = useState<ExamParentDetail | null>(null);
  const [novaVariacao, setNovaVariacao] = useState("");
  const [erroNovaVariacao, setErroNovaVariacao] = useState<string | null>(null);
  const [adicionandoVariacao, setAdicionandoVariacao] = useState(false);
  const campoNovaVariacao = useRef<HTMLInputElement | null>(null);
  const [renomeando, setRenomeando] = useState<{ id: string; nome: string } | null>(null);
  const [salvandoNome, setSalvandoNome] = useState(false);

  const [modalCriar, setModalCriar] = useState(false);
  const [modalEditar, setModalEditar] = useState(false);
  const [salvando, setSalvando] = useState(false);
  const [formNome, setFormNome] = useState("");
  const [formStatus, setFormStatus] = useState<"ativo" | "quarentena">("ativo");
  const [formExterno, setFormExterno] = useState(false);
  const [formNotas, setFormNotas] = useState("");
  const [formVariacoes, setFormVariacoes] = useState<string[]>([""]);
  const [emEdicao, setEmEdicao] = useState<ExamParent | null>(null);

  const [pendencias, setPendencias] = useState<ExamPendency[]>([]);
  const [carregandoPendencias, setCarregandoPendencias] = useState(true);
  const [buscaPendencia, setBuscaPendencia] = useState("");
  const [ordemPendencias, setOrdemPendencias] = useState<OrdemPendencias>("mais_pedidos");
  const [conflitos, setConflitos] = useState<ExamConflict[]>([]);
  const [todosPais, setTodosPais] = useState<ExamParent[]>([]);
  const [escolhaConflito, setEscolhaConflito] = useState<Record<string, string>>({});
  // Conflito em que o curador escolheu "Outro exame da base": abre o seletor completo.
  const [conflitoComOutro, setConflitoComOutro] = useState<Record<string, boolean>>({});
  const [escolhaPendencia, setEscolhaPendencia] = useState<Record<string, string>>({});
  const [vinculando, setVinculando] = useState<string | null>(null);

  const carregarStats = useCallback(async () => {
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_STATS);
      if (response.ok) setStats(await response.json());
    } catch (error) {
      console.error("Erro ao carregar estatísticas:", error);
    }
  }, []);

  const carregarParents = useCallback(async () => {
    if (!podeCarregar) {
      // Sessão resolvida e ainda sem acesso: para o skeleton em vez de girar.
      if (statusSessao !== "loading") setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const params = new URLSearchParams({ limit: "500" });
      if (buscaAplicada) params.set("search", buscaAplicada);
      if (origem !== "todas") params.set("status", origem);
      if (somenteSemVariacao) params.set("only_without_variations", "true");
      // Inativos só vêm com include_inactive; "Inativos" filtra aqui, os ativos saem.
      if (situacao !== "ativos") params.set("include_inactive", "true");

      const response = await authFetch(`${API_ENDPOINTS.EXAMS}?${params.toString()}`);
      if (!response.ok) throw new Error("Erro ao carregar exames");
      const data = await response.json();
      const itens: ExamParent[] = data.items || [];
      const filtrados = situacao === "inativos" ? itens.filter((p) => !p.is_active) : itens;
      setParents(filtrados);
      setTotal(situacao === "inativos" ? filtrados.length : data.total || 0);
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao carregar catálogo de exames");
    } finally {
      setLoading(false);
    }
  }, [podeCarregar, statusSessao, buscaAplicada, origem, somenteSemVariacao, situacao]);

  const carregarPendencias = useCallback(async () => {
    if (!podeCarregar) {
      if (statusSessao !== "loading") setCarregandoPendencias(false);
      return;
    }
    setCarregandoPendencias(true);
    try {
      // Os pais alimentam as sugestões e o seletor de "Vincular".
      const [response, respPais] = await Promise.all([
        authFetch(`${API_ENDPOINTS.EXAM_PENDENCIES}?limit=300`),
        authFetch(`${API_ENDPOINTS.EXAMS}?limit=500`),
      ]);
      if (!response.ok) throw new Error("Erro ao carregar pendências");
      setPendencias(await response.json());
      if (respPais.ok) {
        const data = await respPais.json();
        setTodosPais(data.items || []);
      }
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao carregar pendências do catálogo");
    } finally {
      setCarregandoPendencias(false);
    }
  }, [podeCarregar, statusSessao]);

  const carregarConflitos = useCallback(async () => {
    try {
      const [respConflitos, respPais] = await Promise.all([
        authFetch(API_ENDPOINTS.EXAM_CONFLICTS),
        authFetch(`${API_ENDPOINTS.EXAMS}?limit=500`),
      ]);
      if (respConflitos.ok) setConflitos(await respConflitos.json());
      if (respPais.ok) {
        const data = await respPais.json();
        setTodosPais(data.items || []);
      }
    } catch (error) {
      console.error("Erro ao carregar conflitos:", error);
      toast.error("Erro ao carregar conflitos de importação");
    }
  }, []);

  useEffect(() => {
    carregarStats();
  }, [carregarStats]);

  useEffect(() => {
    if (aba === "catalogo") carregarParents();
  }, [aba, carregarParents]);

  useEffect(() => {
    if (aba === "pendencias") carregarPendencias();
  }, [aba, carregarPendencias]);

  useEffect(() => {
    if (aba === "conflitos") carregarConflitos();
  }, [aba, carregarConflitos]);

  // A busca da base dispara sozinha, sem botão: espera o curador parar de digitar.
  useEffect(() => {
    const espera = setTimeout(() => setBuscaAplicada(busca.trim()), 350);
    return () => clearTimeout(espera);
  }, [busca]);

  // Filtro novo, lista nova: volta para a primeira página.
  useEffect(() => {
    setPagina(1);
  }, [buscaAplicada, situacao, somenteSemVariacao, origem]);

  /**
   * Busca o detalhe e só o aplica se o pai ainda for o aberto.
   *
   * Sem essa checagem, abrir dois pais em sequência deixava a resposta mais
   * lenta vencer: o painel de um exame mostrava as variações de outro, e o
   * "Remover" dali apagava a variação errada.
   */
  const recarregarDetalhe = async (parentId: string): Promise<boolean> => {
    const response = await authFetch(API_ENDPOINTS.EXAM_BY_ID(parentId));
    if (!response.ok) return false;
    const dados: ExamParentDetail = await response.json();
    if (expandidoRef.current === parentId) setDetalhe(dados);
    return true;
  };

  const expandir = (parentId: string | null) => {
    expandidoRef.current = parentId;
    setExpandido(parentId);
    setDetalhe(null);
    setNovaVariacao("");
    setErroNovaVariacao(null);
    setRenomeando(null);
  };

  const abrirDetalhe = async (parent: ExamParent) => {
    if (expandido === parent.id) {
      expandir(null);
      return;
    }
    expandir(parent.id);
    try {
      if (!(await recarregarDetalhe(parent.id))) throw new Error("Erro ao carregar variações");
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao carregar variações");
    }
  };

  const limparFormulario = () => {
    setFormNome("");
    setFormStatus("ativo");
    setFormExterno(false);
    setFormNotas("");
    setFormVariacoes([""]);
    setEmEdicao(null);
  };

  /** Leva da aba de novos para o exame na base, já filtrado pela busca. */
  const verNaBase = (nome: string) => {
    setBusca(nome);
    setBuscaAplicada(nome);
    setSituacao("ativos");
    setSomenteSemVariacao(false);
    setOrigem("todas");
    setAba("catalogo");
  };

  const criarExame = async () => {
    const problema = problemaNoNome(formNome);
    if (problema) {
      toast.error(problema);
      return;
    }
    const variacaoRuim = formVariacoes
      .map((valor) => valor.trim())
      .filter(Boolean)
      .map((valor) => ({ valor, problema: problemaNoNome(valor, "A variação") }))
      .find((v) => v.problema);
    if (variacaoRuim) {
      toast.error(`${variacaoRuim.problema}: "${variacaoRuim.valor}"`);
      return;
    }
    setSalvando(true);
    try {
      const variacoes = formVariacoes.map((valor) => valor.trim()).filter(Boolean);

      const response = await authFetch(API_ENDPOINTS.EXAMS, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: formNome.trim(),
          status: formStatus,
          is_external: formExterno,
          notes: formNotas.trim() || null,
          variations: variacoes,
        }),
      });

      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao criar exame"));
        return;
      }

      // O back descarta em silêncio variação repetida ou igual ao nome do pai;
      // sem este aviso, o curador digitava três e via uma sem saber por quê.
      const criado: ExamParentDetail = await response.json();
      const ignoradas = variacoes.length - (criado.variations?.length ?? 0);
      if (ignoradas > 0) {
        toast.warning(
          `Exame criado, mas ${ignoradas} variaç${ignoradas === 1 ? "ão foi ignorada" : "ões foram ignoradas"}: repetida${ignoradas === 1 ? "" : "s"} ou igual${ignoradas === 1 ? "" : "is"} ao nome do exame`,
          { action: { label: "Ver na base", onClick: () => verNaBase(criado.name) } }
        );
      } else {
        toast.success("Exame criado", {
          action: { label: "Ver na base", onClick: () => verNaBase(criado.name) },
        });
      }
      setModalCriar(false);
      limparFormulario();
      carregarParents();
      carregarStats();
      carregarPendencias();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao criar exame");
    } finally {
      setSalvando(false);
    }
  };

  /**
   * Pendência que já tem pai: leva à base com o pai aberto, onde o curador
   * acrescenta as variações. Abrir "Novo exame" aqui só rendia 409.
   */
  const abrirPaiDaPendencia = async (pendencia: ExamPendency) => {
    if (!pendencia.parent_id) return;
    verNaBase(pendencia.name);
    expandir(pendencia.parent_id);
    try {
      if (!(await recarregarDetalhe(pendencia.parent_id))) throw new Error();
    } catch {
      toast.error("Erro ao carregar variações");
    }
  };

  /** Abre "Novo exame" com o nome do BRNET já preenchido: o curador só acrescenta variações. */
  const cadastrarPendencia = (pendencia: ExamPendency) => {
    limparFormulario();
    setFormNome(pendencia.name);
    setFormStatus("ativo");
    setFormVariacoes([""]);
    setModalCriar(true);
  };

  const abrirEdicao = (parent: ExamParent) => {
    setEmEdicao(parent);
    setFormNome(parent.name);
    setFormStatus(parent.status);
    setFormExterno(parent.is_external);
    setFormNotas(parent.notes || "");
    setModalEditar(true);
  };

  const salvarEdicao = async () => {
    if (!emEdicao) return;
    const problema = problemaNoNome(formNome);
    if (problema) {
      toast.error(problema);
      return;
    }
    setSalvando(true);
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_BY_ID(emEdicao.id), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: formNome.trim(),
          status: formStatus,
          is_external: formExterno,
          // String vazia apaga a observação; `null` o back lê como "não mexer".
          notes: formNotas.trim(),
        }),
      });

      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao salvar exame"));
        return;
      }

      toast.success("Exame atualizado");
      setModalEditar(false);
      limparFormulario();
      carregarParents();
      carregarStats();
      if (expandidoRef.current) await recarregarDetalhe(expandidoRef.current);
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao salvar exame");
    } finally {
      setSalvando(false);
    }
  };

  /**
   * Desativa (ou reativa) o exame pai.
   *
   * Desativar não apaga: a linha continua no banco, mas o back tira o exame e
   * as variações dele do vocabulário do motor e do índice de vetores.
   * Desativar pede confirmação; reativar vai direto, porque só um dos dois
   * lados tira algo do ar.
   */
  const alternarAtivo = (parent: ExamParent) => {
    if (parent.is_active) {
      setParaDesativar(parent);
      return;
    }
    aplicarSituacao(parent, true);
  };

  const aplicarSituacao = async (parent: ExamParent, ativando: boolean) => {
    setAlterandoSituacao(true);
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_BY_ID(parent.id), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: ativando }),
      });
      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao atualizar status"));
        return;
      }

      toast.success(ativando ? "Exame reativado" : "Exame desativado");
      setParaDesativar(null);
      // O desativado sai da listagem de ativos; o painel não pode ficar aberto
      // sobre um exame que sumiu da tabela.
      if (!ativando && situacao === "ativos" && expandidoRef.current === parent.id) expandir(null);
      else if (expandidoRef.current === parent.id) await recarregarDetalhe(parent.id);
      carregarParents();
      carregarStats();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao atualizar status");
    } finally {
      setAlterandoSituacao(false);
    }
  };

  /** Adiciona a variação digitada; o campo fica aberto para a próxima (Enter). */
  const adicionarVariacao = async (parentId: string) => {
    const nome = novaVariacao.trim();
    const problema = problemaNoNome(nome, "A variação");
    if (problema) {
      setErroNovaVariacao(problema);
      return;
    }
    setAdicionandoVariacao(true);
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_VARIATIONS(parentId), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: nome }),
      });
      if (!response.ok) {
        // 409 de colisão em geral: o motivo fica embaixo do campo, sem redigitar.
        setErroNovaVariacao(await mensagemDeErro(response, "Erro ao adicionar"));
        return;
      }
      setNovaVariacao("");
      setErroNovaVariacao(null);
      toast.success("Variação adicionada");
      await recarregarDetalhe(parentId);
      carregarParents();
      carregarStats();
      campoNovaVariacao.current?.focus();
    } catch {
      setErroNovaVariacao("Falha de rede");
    } finally {
      setAdicionandoVariacao(false);
    }
  };

  /** Corrige o nome de uma variação (o PATCH do back já aceitava `name`). */
  const renomearVariacao = async (parentId: string) => {
    if (!renomeando) return;
    const problema = problemaNoNome(renomeando.nome, "A variação");
    if (problema) {
      toast.error(problema);
      return;
    }
    setSalvandoNome(true);
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_VARIATION_BY_ID(renomeando.id), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: renomeando.nome.trim() }),
      });
      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao renomear variação"));
        return;
      }
      toast.success("Variação renomeada");
      setRenomeando(null);
      await recarregarDetalhe(parentId);
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao renomear variação");
    } finally {
      setSalvandoNome(false);
    }
  };

  const removerVariacao = async (variationId: string, parentId: string) => {
    if (removendo) return;
    setRemovendo(true);
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_VARIATION_BY_ID(variationId), { method: "DELETE" });
      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao remover variação"));
        return;
      }
      toast.success("Variação removida");
      await recarregarDetalhe(parentId);
      carregarParents();
      carregarStats();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao remover variação");
    } finally {
      setRemovendo(false);
      setParaRemover(null);
    }
  };

  /**
   * Desativa ou reativa uma variação. O motor ignora variação inativa, e ela
   * continua no histórico — ao contrário de Remover, que apaga de vez.
   */
  const alternarVariacao = async (variacao: ExamVariation, parentId: string) => {
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_VARIATION_BY_ID(variacao.id), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: !variacao.is_active }),
      });
      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao atualizar variação"));
        return;
      }
      toast.success(variacao.is_active ? "Variação desativada" : "Variação reativada");
      await recarregarDetalhe(parentId);
      carregarParents();
      carregarStats();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao atualizar variação");
    }
  };

  const resolverConflito = async (conflito: ExamConflict, resolucao: "atribuida" | "descartada") => {
    const parentId = escolhaConflito[conflito.id];
    if (resolucao === "atribuida" && !parentId) {
      toast.error("Escolha o exame pai antes de atribuir");
      return;
    }
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_CONFLICT_RESOLVE(conflito.id), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          resolution: resolucao,
          parent_id: resolucao === "atribuida" ? parentId : null,
        }),
      });

      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao resolver conflito"));
        return;
      }

      toast.success(resolucao === "atribuida" ? "Variação atribuída" : "Termo descartado");
      carregarConflitos();
      carregarStats();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao resolver conflito");
    }
  };

  /** Desfaz um "Vincular": apaga a variação recém-criada e a pendência volta. */
  const desfazerVinculo = async (variationId: string, nome: string) => {
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_VARIATION_BY_ID(variationId), { method: "DELETE" });
      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Não foi possível desfazer"));
        return;
      }
      toast.success(`"${nome}" voltou para os novos do BRNET`);
      carregarPendencias();
      carregarStats();
    } catch {
      toast.error("Não foi possível desfazer");
    }
  };

  /** O nome pedido pelo BRNET vira variação de um exame que já existe. */
  const vincularPendencia = async (pendencia: ExamPendency) => {
    const parentId = escolhaPendencia[pendencia.name_normalized];
    if (!parentId) {
      toast.error("Escolha o exame da base antes de vincular");
      return;
    }
    setVinculando(pendencia.name_normalized);
    try {
      const response = await authFetch(API_ENDPOINTS.EXAM_VARIATIONS(parentId), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: pendencia.name }),
      });
      if (!response.ok) {
        toast.error(await mensagemDeErro(response, "Erro ao vincular"));
        return;
      }
      const criada: ExamVariation | null = await response.json().catch(() => null);
      const pai = todosPais.find((p) => p.id === parentId);
      toast.success(`"${pendencia.name}" vinculado como variação de ${pai?.name ?? "exame da base"}.`, {
        duration: 8000,
        action: criada?.id
          ? { label: "Desfazer", onClick: () => desfazerVinculo(criada.id, pendencia.name) }
          : { label: "Ver na base", onClick: () => verNaBase(pendencia.name) },
      });
      carregarPendencias();
      carregarStats();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao vincular");
    } finally {
      setVinculando(null);
    }
  };

  const paisOrdenados = useMemo(
    () => [...todosPais].sort((a, b) => a.name.localeCompare(b.name, "pt-BR")),
    [todosPais]
  );

  const pendenciasVisiveis = useMemo(() => {
    const termo = buscaPendencia.trim().toLowerCase();
    const filtradas = termo ? pendencias.filter((p) => p.name.toLowerCase().includes(termo)) : pendencias;
    const ordenadas = [...filtradas];
    if (ordemPendencias === "mais_pedidos") ordenadas.sort((a, b) => b.documents - a.documents);
    else if (ordemPendencias === "mais_recentes")
      ordenadas.sort((a, b) => (b.last_requested_at ?? "").localeCompare(a.last_requested_at ?? ""));
    else ordenadas.sort((a, b) => a.name.localeCompare(b.name, "pt-BR"));
    return ordenadas;
  }, [pendencias, buscaPendencia, ordemPendencias]);

  const totalPaginas = Math.max(1, Math.ceil(parents.length / POR_PAGINA));
  const paginaAtual = Math.min(pagina, totalPaginas);
  const paginaDeExames = parents.slice((paginaAtual - 1) * POR_PAGINA, paginaAtual * POR_PAGINA);

  const rotuloStatus = [
    ROTULO_SITUACAO[situacao],
    somenteSemVariacao ? "sem variações" : null,
    origem !== "todas" ? ROTULO_ORIGEM[origem].toLowerCase() : null,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <RequireRole allowedRoles={["ADMIN", "CURATOR"]}>
      <SidebarProvider>
        <AppSidebar />
        <SidebarInset className="bg-slate-100">
          <header className="flex h-16 shrink-0 items-center gap-2 border-b border-gray-200 bg-white px-4 text-gray-700 md:px-6 lg:px-8">
            <SidebarTrigger className="-ms-2 text-gray-600" />
            <nav aria-label="Caminho" className="flex items-center gap-2 text-sm">
              <span className="text-gray-500">Catálogo de Exames</span>
              <ChevronRight className="h-3.5 w-3.5 text-gray-400" />
              <span className="font-medium text-gray-900">Exames e Variações</span>
            </nav>
            <div className="ml-auto">
              <UserDropdown />
            </div>
          </header>

          <main className="p-4 md:p-6 lg:p-8">
            <div className="mb-5 flex items-start justify-between gap-4">
              <div>
                <h2 className="text-2xl font-bold text-gray-900">Exames e Variações</h2>
                <p className="mt-1 text-sm text-gray-600">
                  Cada exame pai é o nome que o BRNET usa. As variações são os outros nomes que aparecem nos
                  documentos.
                </p>
              </div>
              {!somenteLeitura && (
                <Button
                  className="shrink-0 bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                  onClick={() => {
                    limparFormulario();
                    setModalCriar(true);
                  }}
                >
                  <Plus className="h-4 w-4" />
                  Novo exame
                </Button>
              )}
            </div>

            <div role="tablist" className="mb-5 flex gap-1 border-b border-gray-200">
              <Aba
                ativa={aba === "pendencias"}
                rotulo="Novos do BRNET"
                contador={stats?.pendencies_total}
                destaque
                onClick={() => setAba("pendencias")}
              />
              <Aba
                ativa={aba === "catalogo"}
                rotulo="Base de exames"
                contador={stats?.parents_total}
                onClick={() => setAba("catalogo")}
              />
              <Aba
                ativa={aba === "conflitos"}
                rotulo="Conflitos de importação"
                contador={stats?.conflicts_pending}
                destaque
                onClick={() => setAba("conflitos")}
              />
            </div>

            {aba === "pendencias" ? (
              /* Novos do BRNET: sem pai no catálogo, ou nunca encontrado em documento algum */
              <div className="space-y-4">
                <div className="flex items-start gap-2.5 rounded-lg border border-sky-100 bg-sky-50 px-4 py-3 text-sm text-gray-700">
                  <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-700" />
                  <p>
                    Nomes que o BRNET pediu e que ainda não existem na base. Se já existe com outro nome, vincule
                    como variação; se é um exame novo, crie o exame. Depois disso o ProntuAI passa a reconhecê-lo.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-3">
                  <div className="relative w-full max-w-sm">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
                    <Input
                      value={buscaPendencia}
                      onChange={(e) => setBuscaPendencia(e.target.value)}
                      placeholder="Buscar nome do BRNET"
                      className="bg-white pl-9"
                    />
                  </div>
                  <Select value={ordemPendencias} onValueChange={(v) => setOrdemPendencias(v as OrdemPendencias)}>
                    <SelectTrigger className="w-[250px] bg-white">
                      <ArrowDownWideNarrow className="h-4 w-4 text-gray-500" />
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="mais_pedidos">Ordenar: mais pedidos</SelectItem>
                      <SelectItem value="mais_recentes">Ordenar: mais recentes</SelectItem>
                      <SelectItem value="alfabetica">Ordenar: A–Z</SelectItem>
                    </SelectContent>
                  </Select>
                  <span className="ml-auto text-sm text-gray-500">
                    {pendenciasVisiveis.length.toLocaleString("pt-BR")} aguardando decisão
                  </span>
                </div>

                {carregandoPendencias ? (
                  <div className="divide-y rounded-lg border bg-white">
                    {Array.from({ length: 4 }).map((_, i) => (
                      <div key={i} className="animate-pulse space-y-2 p-4">
                        <div className="h-4 w-64 rounded bg-gray-200" />
                        <div className="h-3 w-48 rounded bg-gray-100" />
                      </div>
                    ))}
                  </div>
                ) : pendenciasVisiveis.length === 0 ? (
                  <div className="rounded-lg border bg-white p-6 text-sm text-gray-500">
                    {pendencias.length === 0
                      ? "Nenhuma pendência: todo exame que o BRNET pede tem pai no catálogo e já foi encontrado em algum documento."
                      : "Nenhum nome do BRNET com essa busca."}
                  </div>
                ) : (
                  <ul className="divide-y rounded-lg border bg-white">
                    {pendenciasVisiveis.map((pendencia) => {
                      const chave = pendencia.name_normalized;
                      const sugeridos = sugerirPais(pendencia.name, paisOrdenados);
                      const idsSugeridos = new Set(sugeridos.map((pai) => pai.id));
                      const demais = paisOrdenados.filter((pai) => !idsSugeridos.has(pai.id));
                      const escolhido = escolhaPendencia[chave] || "";
                      const escolher = (valor: string) =>
                        setEscolhaPendencia((atual) => ({ ...atual, [chave]: valor }));
                      return (
                        <li
                          key={chave}
                          className={`flex flex-wrap items-start gap-4 px-4 py-3.5 ${
                            pendencia.never_found ? "bg-red-50/60" : ""
                          }`}
                        >
                          <div className="min-w-[260px] flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-semibold text-gray-900">{pendencia.name}</span>
                              {pendencia.never_found && (
                                <span className="rounded bg-red-100 px-1.5 py-0.5 text-[11px] font-medium text-red-700">
                                  nunca encontrado em documento
                                </span>
                              )}
                            </div>
                            <p className="mt-1 flex items-center gap-1.5 text-xs text-gray-500">
                              <FileText className="h-3.5 w-3.5" />
                              {pendencia.documents.toLocaleString("pt-BR")} documento
                              {pendencia.documents === 1 ? "" : "s"}
                              {pendencia.last_requested_at &&
                                ` · último em ${new Date(pendencia.last_requested_at).toLocaleDateString("pt-BR")}`}
                            </p>
                            {!pendencia.parent_id && sugeridos.length > 0 && (
                              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                                <span className="text-xs text-gray-500">Parece com:</span>
                                {sugeridos.map((pai) => {
                                  const marcado = escolhido === pai.id;
                                  return (
                                    <button
                                      key={pai.id}
                                      type="button"
                                      onClick={() => escolher(marcado ? "" : pai.id)}
                                      className={`flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs transition-colors ${
                                        marcado
                                          ? "border-[#0f2a44] bg-[#0f2a44] text-white"
                                          : "border-gray-300 bg-white text-gray-700 hover:border-gray-400"
                                      }`}
                                    >
                                      {marcado && <Check className="h-3 w-3" />}
                                      {pai.name}
                                    </button>
                                  );
                                })}
                              </div>
                            )}
                          </div>
                          {pendencia.parent_id ? (
                            <Button size="sm" variant="outline" onClick={() => abrirPaiDaPendencia(pendencia)}>
                              Ver variações
                            </Button>
                          ) : somenteLeitura ? null : (
                            <div className="flex flex-wrap items-center gap-2">
                              <Select value={escolhido} onValueChange={escolher}>
                                <SelectTrigger className="w-[280px] bg-white">
                                  <SelectValue placeholder="Escolha o exame da base..." />
                                </SelectTrigger>
                                <SelectContent>
                                  {sugeridos.length > 0 && (
                                    <SelectGroup>
                                      <SelectLabel>Sugeridos</SelectLabel>
                                      {sugeridos.map((pai) => (
                                        <SelectItem key={pai.id} value={pai.id}>
                                          {pai.name}
                                        </SelectItem>
                                      ))}
                                    </SelectGroup>
                                  )}
                                  {sugeridos.length > 0 && demais.length > 0 && <SelectSeparator />}
                                  <SelectGroup>
                                    <SelectLabel>Todos os exames</SelectLabel>
                                    {demais.map((pai) => (
                                      <SelectItem key={pai.id} value={pai.id}>
                                        {pai.name}
                                      </SelectItem>
                                    ))}
                                  </SelectGroup>
                                </SelectContent>
                              </Select>
                              <Button
                                size="sm"
                                className="bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                                onClick={() => vincularPendencia(pendencia)}
                                disabled={!escolhido || vinculando === chave}
                              >
                                <Link2 className="h-4 w-4" />
                                {vinculando === chave ? "Vinculando..." : "Vincular"}
                              </Button>
                              <span className="text-xs text-gray-400">ou</span>
                              <Button size="sm" variant="outline" onClick={() => cadastrarPendencia(pendencia)}>
                                <Plus className="h-4 w-4" />
                                Criar exame
                              </Button>
                            </div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            ) : aba === "catalogo" ? (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-3">
                  <div className="relative w-full max-w-md">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-400" />
                    <Input
                      value={busca}
                      onChange={(e) => setBusca(e.target.value)}
                      placeholder="Buscar exame ou variação"
                      className="bg-white pl-9"
                    />
                  </div>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="outline" className="bg-white">
                        <ListFilter className="h-4 w-4" />
                        Status: {rotuloStatus}
                        <ChevronDown className="h-4 w-4 text-gray-500" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="start" className="w-64">
                      <DropdownMenuLabel>Situação</DropdownMenuLabel>
                      <DropdownMenuRadioGroup value={situacao} onValueChange={(v) => setSituacao(v as Situacao)}>
                        <DropdownMenuRadioItem value="ativos">Ativos</DropdownMenuRadioItem>
                        <DropdownMenuRadioItem value="inativos">Inativos</DropdownMenuRadioItem>
                        <DropdownMenuRadioItem value="todos">Todos</DropdownMenuRadioItem>
                      </DropdownMenuRadioGroup>
                      <DropdownMenuSeparator />
                      <DropdownMenuCheckboxItem
                        checked={somenteSemVariacao}
                        onCheckedChange={(v) => setSomenteSemVariacao(v === true)}
                      >
                        Sem variações
                        {stats?.parents_sem_variacao ? (
                          <span className="ml-auto text-xs text-gray-400">{stats.parents_sem_variacao}</span>
                        ) : null}
                      </DropdownMenuCheckboxItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuLabel>Origem</DropdownMenuLabel>
                      <DropdownMenuRadioGroup value={origem} onValueChange={(v) => setOrigem(v as Origem)}>
                        <DropdownMenuRadioItem value="todas">Todas</DropdownMenuRadioItem>
                        <DropdownMenuRadioItem value="ativo">{ROTULO_ORIGEM.ativo}</DropdownMenuRadioItem>
                        <DropdownMenuRadioItem value="quarentena">{ROTULO_ORIGEM.quarentena}</DropdownMenuRadioItem>
                      </DropdownMenuRadioGroup>
                    </DropdownMenuContent>
                  </DropdownMenu>
                  <span className="ml-auto text-sm text-gray-500">
                    {total.toLocaleString("pt-BR")} exame{total === 1 ? "" : "s"}
                    {stats ? ` · ${stats.variations_total.toLocaleString("pt-BR")} variações na base` : ""}
                  </span>
                </div>

                <div className={`grid items-start gap-4 ${expandido ? "lg:grid-cols-[minmax(0,1fr)_420px]" : ""}`}>
                  <div className="overflow-hidden rounded-lg border bg-white">
                    <table className="w-full">
                      <thead className="border-b bg-gray-50">
                        <tr>
                          <th className="px-4 py-2.5 text-left text-xs font-medium uppercase tracking-wide text-gray-500">
                            Exame pai
                          </th>
                          <th className="w-28 px-4 py-2.5 text-left text-xs font-medium uppercase tracking-wide text-gray-500">
                            Variações
                          </th>
                          <th className="w-28 px-4 py-2.5 text-left text-xs font-medium uppercase tracking-wide text-gray-500">
                            Situação
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y">
                        {loading ? (
                          Array.from({ length: 8 }).map((_, i) => (
                            <tr key={i} className="animate-pulse">
                              <td className="px-4 py-3">
                                <div className="h-4 w-64 rounded bg-gray-200" />
                              </td>
                              <td className="px-4 py-3">
                                <div className="h-4 w-6 rounded bg-gray-200" />
                              </td>
                              <td className="px-4 py-3">
                                <div className="h-4 w-14 rounded bg-gray-200" />
                              </td>
                            </tr>
                          ))
                        ) : paginaDeExames.length === 0 ? (
                          <tr>
                            <td colSpan={3} className="px-4 py-10 text-center text-sm text-gray-500">
                              Nenhum exame encontrado
                            </td>
                          </tr>
                        ) : (
                          paginaDeExames.map((parent) => {
                            const aberto = expandido === parent.id;
                            return (
                              <tr
                                key={parent.id}
                                onClick={() => abrirDetalhe(parent)}
                                className={`cursor-pointer transition-colors ${
                                  aberto ? "bg-sky-50 shadow-[inset_3px_0_0_#0f2a44]" : "hover:bg-gray-50"
                                }`}
                              >
                                <td className="px-4 py-2.5 text-sm">
                                  <span
                                    className={`${parent.is_active ? "text-gray-900" : "text-gray-400"} ${
                                      aberto ? "font-semibold" : ""
                                    }`}
                                  >
                                    {parent.name}
                                  </span>
                                  {parent.is_external && (
                                    <span className="ml-2 text-xs text-gray-400">externo</span>
                                  )}
                                </td>
                                <td
                                  className={`px-4 py-2.5 text-sm ${
                                    parent.variation_count === 0 ? "text-gray-400" : "text-gray-700"
                                  }`}
                                >
                                  {parent.variation_count}
                                </td>
                                <td className="px-4 py-2.5">
                                  <Situacao ativo={parent.is_active} />
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </table>
                    {!loading && parents.length > POR_PAGINA && (
                      <div className="flex items-center justify-between border-t px-4 py-2.5 text-sm text-gray-500">
                        <span>
                          Mostrando {((paginaAtual - 1) * POR_PAGINA + 1).toLocaleString("pt-BR")}–
                          {Math.min(paginaAtual * POR_PAGINA, parents.length).toLocaleString("pt-BR")} de{" "}
                          {parents.length.toLocaleString("pt-BR")}
                        </span>
                        <div className="flex items-center gap-1">
                          <Button
                            variant="outline"
                            size="icon"
                            className="h-8 w-8"
                            aria-label="Página anterior"
                            disabled={paginaAtual === 1}
                            onClick={() => setPagina(paginaAtual - 1)}
                          >
                            <ChevronLeft className="h-4 w-4" />
                          </Button>
                          {Array.from({ length: totalPaginas }).map((_, i) => (
                            <Button
                              key={i}
                              variant={paginaAtual === i + 1 ? "default" : "outline"}
                              size="icon"
                              className={`h-8 w-8 ${paginaAtual === i + 1 ? "bg-[#0f2a44] hover:bg-[#0f2a44]/90" : ""}`}
                              onClick={() => setPagina(i + 1)}
                            >
                              {i + 1}
                            </Button>
                          ))}
                          <Button
                            variant="outline"
                            size="icon"
                            className="h-8 w-8"
                            aria-label="Próxima página"
                            disabled={paginaAtual === totalPaginas}
                            onClick={() => setPagina(paginaAtual + 1)}
                          >
                            <ChevronRight className="h-4 w-4" />
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>

                  {expandido && (
                    <aside className="h-fit rounded-lg border bg-white lg:sticky lg:top-4">
                      {!detalhe ? (
                        <div className="animate-pulse space-y-3 p-5">
                          <div className="h-3 w-20 rounded bg-gray-200" />
                          <div className="h-5 w-56 rounded bg-gray-200" />
                          <div className="h-8 w-full rounded bg-gray-100" />
                        </div>
                      ) : (
                        <>
                          <div className="border-b p-5">
                            <div className="flex items-start justify-between gap-3">
                              <div className="min-w-0">
                                <p className="text-[11px] font-medium uppercase tracking-wide text-gray-500">
                                  Exame pai
                                </p>
                                <h3 className="mt-0.5 break-words text-lg font-semibold text-gray-900">
                                  {detalhe.name}
                                </h3>
                                <p className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-gray-500">
                                  <Situacao ativo={detalhe.is_active} />
                                  <span>{ROTULO_ORIGEM[detalhe.status]}</span>
                                  <span>
                                    · {detalhe.variations.length} varia
                                    {detalhe.variations.length === 1 ? "ção" : "ções"}
                                  </span>
                                  {detalhe.is_external && <span>· externo</span>}
                                </p>
                              </div>
                              <button
                                type="button"
                                aria-label="Fechar"
                                onClick={() => expandir(null)}
                                className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700"
                              >
                                <X className="h-4 w-4" />
                              </button>
                            </div>
                            {detalhe.notes && <p className="mt-2 text-xs text-gray-600">{detalhe.notes}</p>}
                            <div className={somenteLeitura ? "hidden" : "mt-3 flex items-center gap-2"}>
                              <Button size="sm" variant="outline" onClick={() => abrirEdicao(detalhe)}>
                                Editar exame
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={alterandoSituacao}
                                className={detalhe.is_active ? "text-red-700 hover:bg-red-50 hover:text-red-800" : "text-green-700 hover:bg-green-50"}
                                onClick={() => alternarAtivo(detalhe)}
                              >
                                {detalhe.is_active ? "Desativar" : "Reativar"}
                              </Button>
                            </div>
                          </div>

                          <div className="p-5">
                            <form
                              className={somenteLeitura ? "hidden" : "flex items-start gap-2"}
                              onSubmit={(e) => {
                                e.preventDefault();
                                if (somenteLeitura) return;
                                adicionarVariacao(detalhe.id);
                              }}
                            >
                              <div className="flex-1">
                                <Input
                                  ref={campoNovaVariacao}
                                  value={novaVariacao}
                                  onChange={(e) => {
                                    setNovaVariacao(e.target.value);
                                    setErroNovaVariacao(null);
                                  }}
                                  placeholder="Nova variação"
                                  disabled={adicionandoVariacao}
                                  className={erroNovaVariacao ? "border-red-500" : ""}
                                />
                                {erroNovaVariacao && <p className="mt-1 text-xs text-red-600">{erroNovaVariacao}</p>}
                              </div>
                              <Button
                                type="submit"
                                className="bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                                disabled={adicionandoVariacao || !novaVariacao.trim()}
                              >
                                <Plus className="h-4 w-4" />
                                Adicionar
                              </Button>
                            </form>

                            {detalhe.variations.length === 0 ? (
                              <p className="mt-4 text-sm text-gray-500">Nenhuma variação ainda.</p>
                            ) : (
                              <ul className="mt-3 divide-y">
                                {detalhe.variations.map((variacao) => {
                                  const editando = renomeando?.id === variacao.id;
                                  return (
                                    <li key={variacao.id} className="flex min-h-11 items-center gap-2 py-1.5">
                                      {editando ? (
                                        <form
                                          className="flex flex-1 items-center gap-1.5"
                                          onSubmit={(e) => {
                                            e.preventDefault();
                                            renomearVariacao(detalhe.id);
                                          }}
                                        >
                                          <Input
                                            autoFocus
                                            value={renomeando.nome}
                                            onChange={(e) => setRenomeando({ id: variacao.id, nome: e.target.value })}
                                            onKeyDown={(e) => {
                                              if (e.key === "Escape") setRenomeando(null);
                                            }}
                                            className="h-8"
                                          />
                                          <Button
                                            type="submit"
                                            size="icon"
                                            className="h-8 w-8 bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                                            aria-label="Salvar nome"
                                            disabled={salvandoNome}
                                          >
                                            <Check className="h-4 w-4" />
                                          </Button>
                                          <Button
                                            type="button"
                                            size="icon"
                                            variant="ghost"
                                            className="h-8 w-8"
                                            aria-label="Cancelar"
                                            onClick={() => setRenomeando(null)}
                                          >
                                            <X className="h-4 w-4" />
                                          </Button>
                                        </form>
                                      ) : (
                                        <>
                                          <span
                                            className={`flex-1 break-words text-sm ${
                                              variacao.is_active ? "text-gray-800" : "text-gray-400"
                                            }`}
                                          >
                                            {variacao.name}
                                          </span>
                                          {somenteLeitura ? (
                                            !variacao.is_active && <span className="text-xs text-gray-400">Inativa</span>
                                          ) : variacao.is_active ? (
                                            <DropdownMenu>
                                              <DropdownMenuTrigger asChild>
                                                <Button
                                                  size="icon"
                                                  variant="ghost"
                                                  className="h-7 w-7 text-gray-500"
                                                  aria-label={`Ações da variação ${variacao.name}`}
                                                >
                                                  <MoreHorizontal className="h-4 w-4" />
                                                </Button>
                                              </DropdownMenuTrigger>
                                              <DropdownMenuContent align="end" className="w-60">
                                                <DropdownMenuItem
                                                  onSelect={() => setRenomeando({ id: variacao.id, nome: variacao.name })}
                                                >
                                                  Renomear
                                                </DropdownMenuItem>
                                                <DropdownMenuItem onSelect={() => alternarVariacao(variacao, detalhe.id)}>
                                                  <div>
                                                    <div>Desativar</div>
                                                    <div className="text-xs text-gray-500">
                                                      Fica no histórico, pode reativar
                                                    </div>
                                                  </div>
                                                </DropdownMenuItem>
                                                <DropdownMenuSeparator />
                                                <DropdownMenuItem
                                                  className="text-red-700 focus:text-red-700"
                                                  onSelect={() =>
                                                    setParaRemover({
                                                      id: variacao.id,
                                                      nome: variacao.name,
                                                      parentId: detalhe.id,
                                                      ocorrencias: variacao.occurrences,
                                                    })
                                                  }
                                                >
                                                  <div>
                                                    <div>Remover</div>
                                                    <div className="text-xs text-gray-500">Apaga a variação de vez</div>
                                                  </div>
                                                </DropdownMenuItem>
                                              </DropdownMenuContent>
                                            </DropdownMenu>
                                          ) : (
                                            <>
                                              <span className="text-xs text-gray-400">Inativa</span>
                                              <Button
                                                size="sm"
                                                variant="outline"
                                                className="h-7 px-2.5 text-xs"
                                                onClick={() => alternarVariacao(variacao, detalhe.id)}
                                              >
                                                Reativar
                                              </Button>
                                            </>
                                          )}
                                        </>
                                      )}
                                    </li>
                                  );
                                })}
                              </ul>
                            )}
                          </div>
                        </>
                      )}
                    </aside>
                  )}
                </div>
              </div>
            ) : (
              /* Conflitos de importação */
              <div className="space-y-4">
                <div className="flex items-start gap-2.5 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-gray-700">
                  <GitFork className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
                  <p>
                    A importação encontrou estes termos sob mais de um exame pai, ou já existentes como pai. Nada foi
                    decidido automaticamente: escolha a qual exame cada termo pertence, ou descarte o termo.
                  </p>
                </div>
                {conflitos.length === 0 ? (
                  <div className="rounded-lg border bg-white p-6 text-sm text-gray-500">Nenhum conflito aberto.</div>
                ) : (
                  <div className="grid gap-4 lg:grid-cols-2">
                    {conflitos.map((conflito) => {
                      const ehMesmoNome = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();
                      const candidatos = paisOrdenados.filter((pai) =>
                        conflito.candidate_parents.some((nome) => ehMesmoNome(nome, pai.name))
                      );
                      const jaEhPai = paisOrdenados.some((pai) => ehMesmoNome(pai.name, conflito.name));
                      const escolhido = escolhaConflito[conflito.id] || "";
                      const outro = !!conflitoComOutro[conflito.id];
                      const paiEscolhido = paisOrdenados.find((pai) => pai.id === escolhido);
                      const escolher = (valor: string, comOutro: boolean) => {
                        setEscolhaConflito((atual) => ({ ...atual, [conflito.id]: valor }));
                        setConflitoComOutro((atual) => ({ ...atual, [conflito.id]: comOutro }));
                      };
                      return (
                        <div
                          key={conflito.id}
                          className={`rounded-lg border bg-white p-4 ${escolhido ? "border-[#0f2a44]/40" : ""}`}
                        >
                          <div className="flex items-start justify-between gap-3">
                            <div>
                              <p className="text-[11px] font-medium uppercase tracking-wide text-gray-500">Termo</p>
                              <p className="text-base font-semibold text-gray-900">{conflito.name}</p>
                            </div>
                            {jaEhPai ? (
                              <span className="rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-800">
                                Já existe como exame pai
                              </span>
                            ) : (
                              <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                                {conflito.candidate_parents.length} candidato
                                {conflito.candidate_parents.length === 1 ? "" : "s"}
                              </span>
                            )}
                          </div>
                          <p className="mb-2 mt-3 text-xs text-gray-500">Pertence a qual exame pai?</p>
                          <div role="radiogroup" className="space-y-1.5">
                            {candidatos.map((pai) => {
                              const marcado = !outro && escolhido === pai.id;
                              return (
                                <button
                                  key={pai.id}
                                  type="button"
                                  role="radio"
                                  aria-checked={marcado}
                                  onClick={() => escolher(pai.id, false)}
                                  className={`flex w-full items-center gap-2.5 rounded-md border px-3 py-2 text-left text-sm ${
                                    marcado ? "border-[#0f2a44] bg-sky-50/60 font-medium" : "hover:bg-gray-50"
                                  }`}
                                >
                                  <span
                                    className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                                      marcado ? "border-[#0f2a44]" : "border-gray-300"
                                    }`}
                                  >
                                    {marcado && <span className="h-2 w-2 rounded-full bg-[#0f2a44]" />}
                                  </span>
                                  {pai.name}
                                </button>
                              );
                            })}
                            <button
                              type="button"
                              role="radio"
                              aria-checked={outro}
                              onClick={() => escolher("", true)}
                              className={`flex w-full items-center gap-2.5 rounded-md border px-3 py-2 text-left text-sm ${
                                outro ? "border-[#0f2a44] bg-sky-50/60 font-medium" : "text-gray-600 hover:bg-gray-50"
                              }`}
                            >
                              <span
                                className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                                  outro ? "border-[#0f2a44]" : "border-gray-300"
                                }`}
                              >
                                {outro && <span className="h-2 w-2 rounded-full bg-[#0f2a44]" />}
                              </span>
                              Outro exame da base...
                            </button>
                            {outro && (
                              <Select value={escolhido} onValueChange={(v) => escolher(v, true)}>
                                <SelectTrigger className="w-full">
                                  <SelectValue placeholder="Escolha o exame pai..." />
                                </SelectTrigger>
                                <SelectContent>
                                  {paisOrdenados.map((pai) => (
                                    <SelectItem key={pai.id} value={pai.id}>
                                      {pai.name}
                                    </SelectItem>
                                  ))}
                                </SelectContent>
                              </Select>
                            )}
                          </div>
                          <div className={somenteLeitura ? "hidden" : "mt-4 flex flex-wrap items-center gap-2"}>
                            <Button
                              size="sm"
                              className="bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                              disabled={!escolhido}
                              onClick={() => resolverConflito(conflito, "atribuida")}
                            >
                              Atribuir
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              className="text-red-700 hover:text-red-800"
                              onClick={() => resolverConflito(conflito, "descartada")}
                            >
                              Descartar termo
                            </Button>
                            {paiEscolhido && (
                              <span className="ml-auto text-xs text-gray-500">
                                Cria a variação sob &quot;{paiEscolhido.name}&quot;
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </main>
        </SidebarInset>

        {/* Novo exame */}
        <Dialog
          open={modalCriar}
          onOpenChange={(aberto) => {
            setModalCriar(aberto);
            if (!aberto) limparFormulario();
          }}
        >
          <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-lg">
            <DialogHeader>
              <DialogTitle>Novo exame</DialogTitle>
              <DialogDescription>Use o nome exatamente como o BRNET envia.</DialogDescription>
            </DialogHeader>
            <div className="space-y-4">
              <div>
                <Label htmlFor="novo-nome">Nome do exame pai</Label>
                <Input
                  id="novo-nome"
                  value={formNome}
                  onChange={(e) => setFormNome(e.target.value)}
                  placeholder="ex: TGP (ALT)"
                />
              </div>
              <div>
                <Label>Status</Label>
                <Select value={formStatus} onValueChange={(v) => setFormStatus(v as "ativo" | "quarentena")}>
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ativo">{ROTULO_ORIGEM.ativo}</SelectItem>
                    <SelectItem value="quarentena">{ROTULO_ORIGEM.quarentena}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <label htmlFor="novo-externo" className="flex cursor-pointer items-center gap-2 text-sm">
                <Checkbox id="novo-externo" checked={formExterno} onCheckedChange={(v) => setFormExterno(v === true)} />
                Exame realizado externamente
              </label>
              <div>
                <Label htmlFor="novo-notas">Observações</Label>
                <Textarea
                  id="novo-notas"
                  value={formNotas}
                  onChange={(e) => setFormNotas(e.target.value)}
                  placeholder="Notas internas sobre o exame (opcional)"
                />
              </div>
              <div>
                <Label>Variações</Label>
                <p className="mb-2 text-xs text-gray-500">Outros nomes com que o exame aparece nos documentos.</p>
                <CamposVariacao valores={formVariacoes} onChange={setFormVariacoes} disabled={salvando} />
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setModalCriar(false)} disabled={salvando}>
                Cancelar
              </Button>
              <Button
                className="bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                onClick={criarExame}
                disabled={salvando || !formNome.trim()}
              >
                {salvando ? "Criando..." : "Criar exame"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Editar exame */}
        <Dialog
          open={modalEditar}
          onOpenChange={(aberto) => {
            setModalEditar(aberto);
            if (!aberto) limparFormulario();
          }}
        >
          <DialogContent className="sm:max-w-lg">
            <DialogHeader>
              <DialogTitle>Editar exame</DialogTitle>
              {emEdicao && (
                <DialogDescription>
                  {emEdicao.name} · {emEdicao.variation_count} varia{emEdicao.variation_count === 1 ? "ção" : "ções"}
                </DialogDescription>
              )}
            </DialogHeader>
            <div className="space-y-4">
              <div>
                <Label htmlFor="editar-nome">Nome do exame pai</Label>
                <Input id="editar-nome" value={formNome} onChange={(e) => setFormNome(e.target.value)} />
                {emEdicao && formNome.trim() !== emEdicao.name && (
                  <div className="mt-2 flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                    <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    Renomear muda a chave de comparação com o BRNET. Use o nome exatamente como o BRNET envia.
                  </div>
                )}
              </div>
              <div>
                <Label>Status</Label>
                <Select value={formStatus} onValueChange={(v) => setFormStatus(v as "ativo" | "quarentena")}>
                  <SelectTrigger className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ativo">{ROTULO_ORIGEM.ativo}</SelectItem>
                    <SelectItem value="quarentena">{ROTULO_ORIGEM.quarentena}</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <label htmlFor="editar-externo" className="flex cursor-pointer items-center gap-2 text-sm">
                <Checkbox id="editar-externo" checked={formExterno} onCheckedChange={(v) => setFormExterno(v === true)} />
                Exame realizado externamente
              </label>
              <div>
                <Label htmlFor="editar-notas">Observações</Label>
                <Textarea
                  id="editar-notas"
                  value={formNotas}
                  onChange={(e) => setFormNotas(e.target.value)}
                  placeholder="Notas internas sobre o exame (opcional)"
                />
              </div>
            </div>
            <DialogFooter>
              <Button variant="outline" onClick={() => setModalEditar(false)} disabled={salvando}>
                Cancelar
              </Button>
              <Button
                className="bg-[#0f2a44] hover:bg-[#0f2a44]/90"
                onClick={salvarEdicao}
                disabled={salvando || !formNome.trim()}
              >
                {salvando ? "Salvando..." : "Salvar alterações"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Remover variação */}
        <Dialog open={!!paraRemover} onOpenChange={(aberto) => !aberto && setParaRemover(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Remover variação?</DialogTitle>
              {paraRemover && <DialogDescription>{paraRemover.nome}</DialogDescription>}
            </DialogHeader>
            <p className="text-sm text-gray-700">
              A variação é apagada de vez e o ProntuAI deixa de reconhecer esse nome nos documentos.
              {paraRemover?.ocorrencias
                ? ` Ela apareceu em ${paraRemover.ocorrencias.toLocaleString("pt-BR")} documento${
                    paraRemover.ocorrencias === 1 ? "" : "s"
                  }.`
                : ""}{" "}
              Para só tirar de uso e manter no histórico, use Desativar.
            </p>
            <DialogFooter>
              <Button variant="outline" onClick={() => setParaRemover(null)} disabled={removendo}>
                Cancelar
              </Button>
              <Button
                variant="destructive"
                disabled={removendo}
                onClick={() => paraRemover && removerVariacao(paraRemover.id, paraRemover.parentId)}
              >
                {removendo ? "Removendo..." : "Remover variação"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Desativar exame */}
        <Dialog open={!!paraDesativar} onOpenChange={(aberto) => !aberto && setParaDesativar(null)}>
          <DialogContent className="sm:max-w-md">
            <DialogHeader>
              <DialogTitle>Desativar exame?</DialogTitle>
              {paraDesativar && <DialogDescription>{paraDesativar.name}</DialogDescription>}
            </DialogHeader>
            <p className="text-sm text-gray-700">
              {paraDesativar?.variation_count === 0
                ? "O exame deixa de ser reconhecido"
                : paraDesativar?.variation_count === 1
                  ? "O exame e sua variação deixam de ser reconhecidos"
                  : `O exame e suas ${paraDesativar?.variation_count ?? 0} variações deixam de ser reconhecidos`}{" "}
              nos documentos novos. O histórico é mantido e você pode reativá-lo depois filtrando por Status:
              Inativos.
            </p>
            <DialogFooter>
              <Button variant="outline" onClick={() => setParaDesativar(null)} disabled={alterandoSituacao}>
                Cancelar
              </Button>
              <Button
                variant="destructive"
                disabled={alterandoSituacao}
                onClick={() => paraDesativar && aplicarSituacao(paraDesativar, false)}
              >
                {alterandoSituacao ? "Desativando..." : "Desativar exame"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </SidebarProvider>
    </RequireRole>
  );
}
