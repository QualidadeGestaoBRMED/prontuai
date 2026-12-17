"use client";

/**
 * Tipo de conta, clínica e cargo do usuário — usado no "Novo usuário" e no
 * "Editar usuário" (STC-1333, 17/12/2026).
 *
 * Um cargo por usuário. O domínio do e-mail SUGERE o tipo de conta
 * (`DOMINIOS_INTERNOS` = equipe BR MED), e quem cadastra pode trocar:
 *   - equipe interna: escolhe UM cargo interno. O dashboard é do Administrador
 *     (sempre) e do Gestor, que tem o checkbox "Ver o dashboard" (marcado por
 *     padrão; só o Administrador muda). O cargo Visualizador saiu;
 *   - clínica credenciada: Enviador ou Filial (envia e decide o que enviou), com
 *     a clínica vinculada. A Filial é gravada como SENDER + FILIAL.
 * E-mail BR MED pode ser clínica. E-mail de fora pode ser equipe interna (visita
 * de cliente interessado), mas só com a confirmação explícita, que o servidor
 * também exige (`confirmar_acesso_interno`).
 *
 * Por quê: de 19/10 a 17/12/2026 a tela somava cargos e abria com Checador
 * marcado. Quem cadastrava uma clínica marcava Enviador e o Checador ficava, e
 * quatro contas de clínica passaram a ler documentos de todas as clínicas sem
 * ninguém ter decidido isso.
 */
import { Building2, CircleCheck, EyeOff, Info, KeyRound, ShieldCheck, TriangleAlert } from "lucide-react";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { UserRole } from "@/hooks/usePermissions";

export type TipoConta = "interna" | "clinica";

export interface ClinicaOpcao {
  id: string;
  name: string;
  cnpj?: string;
}

// Espelho de DOMINIOS_INTERNOS em back-end/app/api/v1/users.py. Os dois lados
// leem a mesma lista do ambiente; o padrão é o domínio do grupo.
export const DOMINIOS_INTERNOS = (process.env.NEXT_PUBLIC_DOMINIOS_INTERNOS || "grupobrmed.com.br")
  .split(",")
  .map((d) => d.trim().toLowerCase().replace(/^@/, ""))
  .filter(Boolean);

const DOMINIO_PRINCIPAL = DOMINIOS_INTERNOS[0] ?? "grupobrmed.com.br";

/** O tipo de conta que o e-mail sugere, ou null enquanto o e-mail não está completo. */
export function tipoDoEmail(email: string): TipoConta | null {
  const dominio = email.trim().toLowerCase().split("@")[1];
  if (!dominio || !dominio.includes(".")) return null;
  return DOMINIOS_INTERNOS.includes(dominio) ? "interna" : "clinica";
}

export const ROTULO_CARGO: Record<UserRole, string> = {
  ADMIN: "Administrador",
  MANAGER: "Gestor",
  // Rótulo de exibição. O identificador (CURATOR) vive no enum do Postgres e
  // não acompanha mudanças de nome — trocar o texto aqui basta.
  CURATOR: "Saúde",
  MEDICO: "Médico",
  CHECKER: "Checador",
  SENDER: "Enviador",
  FILIAL: "Filial",
  VIEWER: "Visualizador",
};

export const DESCRICAO_CARGO: Record<UserRole, string> = {
  ADMIN: "Acesso total e gestão de usuários",
  MANAGER: "Gerencia clínicas e usuários, envia e checa documentos",
  CURATOR: "Catálogo de exames",
  MEDICO: "Conduta médica e critérios de aptidão por empresa",
  CHECKER: "Checagem de documentos",
  SENDER: "Envio de documentos da clínica vinculada",
  FILIAL: "Envia e aprova os documentos que ela mesma enviou",
  VIEWER: "Dashboard de indicadores",
};

/** O que o cargo libera, para a linha "Acesso resultante". */
function acessoDoCargo(cargo: UserRole): string {
  switch (cargo) {
    case "ADMIN":
      return "acesso total, inclusive gestão de usuários e documentos de todas as clínicas";
    case "MANAGER":
      return "gestão de clínicas e usuários, envio e checagem de documentos de todas as clínicas";
    case "CURATOR":
      return "catálogo de exames";
    case "MEDICO":
      return "conduta médica de documentos de todas as clínicas";
    case "CHECKER":
      return "checagem de documentos de todas as clínicas";
    case "SENDER":
      return "envio de documentos da clínica vinculada";
    case "FILIAL":
      return "envio e aprovação dos próprios documentos da clínica vinculada";
    case "VIEWER":
      return "dashboard de indicadores, sem acesso a documentos";
  }
}

// Cargos de conta de clínica. A Filial vai ao servidor como SENDER + FILIAL.
export const CARGOS_DE_CLINICA: UserRole[] = ["SENDER", "FILIAL"];

// Ordem de exibição dos cargos internos (a mesma da tela anterior).
// O Visualizador saiu (STC-1333): o dashboard é o checkbox abaixo da lista.
export const CARGOS_INTERNOS: UserRole[] = ["ADMIN", "MANAGER", "CHECKER", "CURATOR", "MEDICO"];

function CartaoTipo({
  tipo,
  selecionado,
  sugerido,
  onEscolher,
}: {
  tipo: TipoConta;
  selecionado: boolean;
  sugerido: boolean;
  onEscolher: () => void;
}) {
  const interna = tipo === "interna";
  const Icone = interna ? ShieldCheck : Building2;
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selecionado}
      onClick={onEscolher}
      className={`relative flex w-full items-start gap-3 rounded-lg px-3.5 py-3 text-left transition-colors ${
        selecionado
          ? "border-2 border-[#0f2a44] bg-white"
          : "border border-gray-200 bg-gray-50 text-gray-500 hover:border-gray-300 hover:bg-white"
      }`}
    >
      <span
        className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
          selecionado ? "border-[5px] border-[#0f2a44]" : "border-gray-300 bg-white"
        }`}
      />
      <span className="min-w-0">
        <span className={`flex items-center gap-1.5 text-sm font-semibold ${selecionado ? "text-[#0f2a44]" : ""}`}>
          <Icone className="h-3.5 w-3.5" />
          {interna ? "Equipe interna BR MED" : "Clínica credenciada"}
        </span>
        <span className={`block text-xs ${selecionado ? "text-gray-600" : ""}`}>
          {interna ? "Um cargo interno por usuário" : "Enviador ou Filial, vinculado a uma clínica"}
        </span>
      </span>
      {sugerido && (
        <span className="absolute right-2.5 top-2.5 rounded bg-gray-100 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-gray-500">
          Sugerido
        </span>
      )}
    </button>
  );
}

/** A linha abaixo do e-mail, que diz o que o domínio sugere. */
export function DicaDoEmail({ tipo }: { tipo: TipoConta | null }) {
  if (tipo === "interna") {
    return (
      <p className="mt-1.5 flex items-center gap-1.5 text-xs text-green-700">
        <CircleCheck className="h-3.5 w-3.5" />
        Domínio @{DOMINIO_PRINCIPAL}: equipe BR MED
      </p>
    );
  }
  if (tipo === "clinica") {
    return (
      <p className="mt-1.5 flex items-center gap-1.5 text-xs text-amber-700">
        <Building2 className="h-3.5 w-3.5" />
        Domínio externo: conta de clínica
      </p>
    );
  }
  return null;
}

export function FormularioAcesso({
  tipoSugerido,
  tipo,
  onTipo,
  confirmadoExterno,
  onConfirmadoExterno,
  cargo,
  onCargo,
  cargosPermitidos,
  verDashboard,
  onVerDashboard,
  podeMudarDashboard,
  podeFilial,
  clinicId,
  onClinica,
  clinicas,
  carregandoClinicas,
  cargosAtuais,
}: {
  /** O que o domínio do e-mail sugere (null enquanto o e-mail não está completo). */
  tipoSugerido: TipoConta | null;
  /** O tipo escolhido; começa no sugerido. */
  tipo: TipoConta | null;
  onTipo: (tipo: TipoConta) => void;
  /** E-mail de fora como equipe interna: o checkbox de confirmação. */
  confirmadoExterno: boolean;
  onConfirmadoExterno: (v: boolean) => void;
  cargo: UserRole | null;
  onCargo: (cargo: UserRole) => void;
  /** Cargos internos que quem está editando pode atribuir. */
  cargosPermitidos: UserRole[];
  /** Gestor vê o dashboard (o checkbox só aparece para o Gestor). */
  verDashboard: boolean;
  onVerDashboard: (v: boolean) => void;
  /** Só o Administrador muda o checkbox do dashboard. */
  podeMudarDashboard: boolean;
  /** Só o Administrador atribui a Filial (o Gestor atribui Checador e Enviador). */
  podeFilial: boolean;
  clinicId: string;
  onClinica: (id: string) => void;
  clinicas: ClinicaOpcao[];
  carregandoClinicas: boolean;
  /** Cargos gravados hoje (edição): avisa quem ainda tem dois. */
  cargosAtuais?: UserRole[];
}) {
  // A Filial é gravada como Enviador + Filial: é um cargo só, não "dois cargos somados".
  const somados =
    (cargosAtuais?.length ?? 0) > 1 &&
    !(cargosAtuais?.length === 2 && cargosAtuais.includes("SENDER") && cargosAtuais.includes("FILIAL"));
  const externoComoInterno = tipoSugerido === "clinica" && tipo === "interna";
  const internoComoClinica = tipoSugerido === "interna" && tipo === "clinica";
  // O MANAGER só atribui Checador: sem cargo interno possível, o e-mail de fora não vira equipe.
  const podeEquipe = cargosPermitidos.length > 0;

  return (
    <div className="space-y-5">
      <div>
        <Label className="text-sm font-semibold">Tipo de conta</Label>
        <p className="mb-2 text-xs text-gray-500">
          {tipoSugerido === null
            ? "Digite o e-mail: o domínio sugere o tipo de conta."
            : "Sugerido pelo domínio do e-mail. Troque só quando for o caso."}
        </p>
        <div role="radiogroup" aria-label="Tipo de conta" className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <CartaoTipo
            tipo="interna"
            selecionado={tipo === "interna"}
            sugerido={tipoSugerido === "interna"}
            onEscolher={() => podeEquipe && onTipo("interna")}
          />
          <CartaoTipo
            tipo="clinica"
            selecionado={tipo === "clinica"}
            sugerido={tipoSugerido === "clinica"}
            onEscolher={() => onTipo("clinica")}
          />
        </div>

        {externoComoInterno && (
          <div className="mt-3 rounded-md border border-red-200 bg-red-50 px-3 py-2.5">
            <div className="flex items-start gap-2 text-xs text-red-800">
              <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <div className="font-semibold">E-mail de fora da BR MED como equipe interna</div>
                Com cargo interno, esta conta vê documentos de pacientes de todas as clínicas. Use só quando for
                intencional (ex.: visita de cliente interessado) e desative a conta quando acabar.
              </div>
            </div>
            <label htmlFor="confirmar-externo" className="mt-2.5 flex cursor-pointer items-center gap-2 pl-6 text-xs font-medium text-red-900">
              <Checkbox
                id="confirmar-externo"
                checked={confirmadoExterno}
                onCheckedChange={(v) => onConfirmadoExterno(v === true)}
              />
              Confirmo o acesso de equipe interna para este e-mail
            </label>
          </div>
        )}
        {internoComoClinica && (
          <p className="mt-2 flex items-center gap-1.5 text-xs text-gray-600">
            <Info className="h-3.5 w-3.5 shrink-0" />
            E-mail da BR MED cadastrado como clínica: verá e enviará só os documentos da clínica vinculada.
          </p>
        )}
      </div>

      {somados && cargosAtuais && (
        <div className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-800">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            Hoje este usuário tem {cargosAtuais.map((c) => ROTULO_CARGO[c]).join(" + ")}. Cada usuário passou a ter
            um único cargo: ao salvar, fica só o cargo selecionado abaixo.
          </span>
        </div>
      )}

      {tipo === "clinica" && (
        <>
          <div>
            <Label htmlFor="clinica" className="text-sm font-semibold">
              Clínica vinculada *
            </Label>
            <p className="mb-2 text-xs text-gray-500">
              Obrigatório para contas de clínica. O usuário só verá documentos desta clínica.
            </p>
            <Select value={clinicId} onValueChange={onClinica} disabled={carregandoClinicas}>
              <SelectTrigger id="clinica" className="w-full">
                <SelectValue placeholder={carregandoClinicas ? "Carregando..." : "Selecione uma clínica"} />
              </SelectTrigger>
              <SelectContent>
                {clinicas.length === 0 ? (
                  <div className="px-2 py-3 text-center text-sm text-gray-500">Nenhuma clínica disponível</div>
                ) : (
                  clinicas.map((clinica) => (
                    <SelectItem key={clinica.id} value={clinica.id}>
                      <div>
                        <div className="font-medium">{clinica.name}</div>
                        {clinica.cnpj && <div className="text-xs text-gray-500">CNPJ: {clinica.cnpj}</div>}
                      </div>
                    </SelectItem>
                  ))
                )}
              </SelectContent>
            </Select>
          </div>

          <div>
            <Label className="text-sm font-semibold">Cargo</Label>
            <p className="mb-2 text-xs text-gray-500">Selecione um cargo de clínica.</p>
            <div role="radiogroup" aria-label="Cargo de clínica" className="divide-y rounded-md border bg-white">
              {CARGOS_DE_CLINICA.filter((c) => c === "SENDER" || podeFilial).map((c) => {
                const marcado = (cargo === "FILIAL" ? "FILIAL" : "SENDER") === c;
                return (
                  <button
                    key={c}
                    type="button"
                    role="radio"
                    aria-checked={marcado}
                    onClick={() => onCargo(c)}
                    className={`flex w-full items-start gap-3 px-3 py-2.5 text-left first:rounded-t-md last:rounded-b-md ${
                      marcado ? "bg-slate-50" : "hover:bg-gray-50"
                    }`}
                  >
                    <span
                      className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                        marcado ? "border-[#0f2a44]" : "border-gray-300"
                      }`}
                    >
                      {marcado && <span className="h-2 w-2 rounded-full bg-[#0f2a44]" />}
                    </span>
                    <span>
                      <span className="block text-sm font-medium">{ROTULO_CARGO[c]}</span>
                      <span className="block text-xs text-gray-500">{DESCRICAO_CARGO[c]}</span>
                    </span>
                  </button>
                );
              })}
            </div>
            <div className="mt-3 flex items-start gap-2.5 rounded-md border border-amber-200 bg-amber-50 px-3 py-2.5">
              <EyeOff className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
              <div className="text-xs text-amber-900">
                <div className="font-semibold">Cargos internos ficam com a equipe BR MED</div>
                Administrador, Gestor, Checador, Saúde e Médico não entram em conta de clínica: dão acesso a
                documentos de todas as clínicas. Conta de clínica também não vê o dashboard.
              </div>
            </div>
          </div>
        </>
      )}

      {tipo === "interna" && (
        <div>
          <Label className="text-sm font-semibold">Cargo</Label>
          <p className="mb-2 text-xs text-gray-500">Selecione um cargo. Cada usuário tem um único cargo.</p>
          <div role="radiogroup" aria-label="Cargo" className="divide-y rounded-md border bg-white">
            {CARGOS_INTERNOS.filter((c) => cargosPermitidos.includes(c)).map((c) => {
              const marcado = cargo === c;
              return (
                <div key={c} className={marcado ? "bg-slate-50" : ""}>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={marcado}
                    onClick={() => onCargo(c)}
                    className={`flex w-full items-start gap-3 px-3 py-2.5 text-left ${marcado ? "" : "hover:bg-gray-50"}`}
                  >
                    <span
                      className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                        marcado ? "border-[#0f2a44]" : "border-gray-300"
                      }`}
                    >
                      {marcado && <span className="h-2 w-2 rounded-full bg-[#0f2a44]" />}
                    </span>
                    <span>
                      <span className="block text-sm font-medium">{ROTULO_CARGO[c]}</span>
                      <span className="block text-xs text-gray-500">{DESCRICAO_CARGO[c]}</span>
                    </span>
                  </button>
                </div>
              );
            })}
          </div>
          {cargo === "MANAGER" && (
            <label
              htmlFor="ver-dashboard"
              className={`mt-3 flex items-start gap-3 rounded-md border bg-white px-3 py-2.5 ${
                podeMudarDashboard ? "cursor-pointer" : "cursor-not-allowed"
              }`}
            >
              <Checkbox
                id="ver-dashboard"
                className="mt-0.5"
                checked={verDashboard}
                disabled={!podeMudarDashboard}
                onCheckedChange={(v) => onVerDashboard(v === true)}
              />
              <span>
                <span className="block text-sm font-medium">Ver o dashboard de indicadores</span>
                <span className="block text-xs text-gray-500">
                  {podeMudarDashboard
                    ? "Opcional para o Gestor. Indicadores de todas as clínicas."
                    : "Só o Administrador muda o acesso ao dashboard."}
                </span>
              </span>
            </label>
          )}
          {cargo && cargo !== "SENDER" && (
            <div className="mt-3 flex items-center gap-2 rounded-md bg-slate-100 px-3 py-2 text-xs text-slate-700">
              <KeyRound className="h-3.5 w-3.5 shrink-0" />
              <span>
                Acesso resultante: <span className="font-medium">{ROTULO_CARGO[cargo]}</span>,{" "}
                {acessoDoCargo(cargo)}
                {cargo === "ADMIN" ? ", com o dashboard" : cargo === "MANAGER" ? (verDashboard ? ", com o dashboard" : ", sem o dashboard") : ""}.
              </span>
            </div>
          )}
          <p className="mt-2 flex items-center gap-1.5 text-xs text-gray-500">
            <Info className="h-3.5 w-3.5" />
            Para envio de documentos de uma clínica, escolha Clínica credenciada.
          </p>
        </div>
      )}
    </div>
  );
}
