/** Regras de conduta por empresa (back-end/app/api/v1/conduta_regras.py, migration 022). */

export const TIPOS_EXAME = [
  "Admissional",
  "Periódico",
  "Mudança de risco",
  "Retorno ao trabalho",
  "Demissional",
] as const;

export type TipoExame = (typeof TIPOS_EXAME)[number];

/** `null` = a empresa não define (o médico decide). Não é o mesmo que "não". */
export type TriEstado = boolean | null;

export interface EmpresaResumo {
  id: string;
  nome: string;
  termo_reter: string | null;
  ativo: boolean;
  regras_ativas: number;
  obs_ativas: number;
  atualizado_em: string | null;
  atualizado_por_email: string | null;
}

export interface RegraConduta {
  id: number;
  empresa_id: string;
  ordem: number;
  exame: string;
  alteracao: string;
  reter_aso: TriEstado;
  encaminhar: TriEstado;
  comunicado: TriEstado;
  avaliar_individualmente: TriEstado;
  referencia: string | null;
  observacao: string | null;
  /** `null` = vale para todos os tipos de exame. */
  tipos_exame: TipoExame[] | null;
  escopo: string | null;
  termo: string | null;
  ativo: boolean;
  criado_em: string | null;
  criado_por_email: string | null;
  atualizado_em: string | null;
  atualizado_por_email: string | null;
}

export interface ObsEmpresa {
  id: number;
  empresa_id: string;
  ordem: number;
  texto: string;
  ativo: boolean;
  atualizado_em: string | null;
  atualizado_por_email: string | null;
}

export interface EmpresaDetalhe extends Omit<EmpresaResumo, "regras_ativas" | "obs_ativas"> {
  regras: RegraConduta[];
  obs_gerais: ObsEmpresa[];
}

export type EntidadeHistorico =
  | "empresa"
  | "regra"
  | "observacao"
  | "protocolo"
  | "protocolo_fluxo"
  | "protocolo_parametro";

export interface MudancaHistorico {
  id: number;
  entidade: EntidadeHistorico;
  registro_id: string;
  empresa_id: string;
  acao: "carga" | "criar" | "editar" | "desativar" | "reativar";
  antes: Record<string, unknown> | null;
  depois: Record<string, unknown> | null;
  user_email: string | null;
  user_nome: string | null;
  alterado_em: string;
}

/** Os campos da regra que a tela edita. */
export type RegraEntrada = Pick<
  RegraConduta,
  | "exame"
  | "alteracao"
  | "reter_aso"
  | "encaminhar"
  | "comunicado"
  | "avaliar_individualmente"
  | "referencia"
  | "observacao"
  | "tipos_exame"
  | "escopo"
  | "termo"
>;

export const ROTULO_CAMPO: Record<string, string> = {
  nome: "Nome",
  termo_reter: "Termo para reter",
  exame: "Exame",
  alteracao: "Alteração",
  reter_aso: "Reter ASO",
  encaminhar: "Encaminhar",
  comunicado: "Comunicado",
  avaliar_individualmente: "Avaliar individualmente",
  referencia: "Referência",
  observacao: "Observação",
  tipos_exame: "Tipos de exame",
  escopo: "Escopo",
  termo: "Termo da regra",
  texto: "Texto",
  ativo: "Ativa",
  ordem: "Ordem",
  valor: "Valor",
  ligado: "Fluxo ligado",
};

/** Empresa do histórico para o protocolo BR MED (e o valor de `?empresa=` que abre o painel dele). */
export const PROTOCOLO_BRMED = "brmed";

/** Limite numérico do protocolo BR MED (`padrao` = versão 08/01/2026). */
export interface ParametroProtocolo {
  chave: string;
  fluxo_id: string;
  ordem: number;
  rotulo: string;
  unidade: string | null;
  valor: number;
  padrao: number;
  minimo: number;
  maximo: number;
  ajustado: boolean;
  atualizado_em: string | null;
  atualizado_por_email: string | null;
}

/** Fluxo do protocolo BR MED; desligado = deixa de travar o liberar do modelo. */
export interface FluxoProtocolo {
  id: string;
  nome: string;
  descricao: string | null;
  ordem: number;
  ligado: boolean;
  atualizado_em: string | null;
  atualizado_por_email: string | null;
  parametros: ParametroProtocolo[];
}
