"use client";

import { useSession } from "next-auth/react";
import { CONDUTA_MEDICA_VISIVEL } from "@/lib/conduta-medica";

export type UserRole = "ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER";

/**
 * Um usuário pode ter mais de um cargo. Esta é a ordem do back-end
 * (`PRECEDENCIA_PAPEIS` em back-end/app/models/user.py): o primeiro da lista é
 * o papel principal, o que vai para a auditoria. Mude as duas juntas.
 */
export const PRECEDENCIA_PAPEIS: UserRole[] = ["ADMIN", "MANAGER", "CHECKER", "CURATOR", "MEDICO", "AUDITOR", "SENDER", "VIEWER"];

/**
 * Os cargos do usuário, na ordem de precedência. Sessão aberta antes do deploy
 * dos cargos múltiplos ainda não tem `roles` — aí vale o `role` único que ela
 * trouxe, até o próximo login.
 */
export function papeisDoUsuario(user?: { role?: UserRole; roles?: UserRole[] } | null): UserRole[] {
  const lista = user?.roles?.length ? user.roles : user?.role ? [user.role] : [];
  return PRECEDENCIA_PAPEIS.filter((p) => lista.includes(p));
}

/**
 * Cargo que outro já contém não se acumula com ele. Espelho de
 * `CARGOS_CONTIDOS` em back-end/app/models/user.py, que recusa a combinação —
 * aqui ela só some da tela. Mude os dois juntos.
 */
export const CARGOS_CONTIDOS: Partial<Record<UserRole, UserRole[]>> = {
  ADMIN: ["MANAGER", "CHECKER", "CURATOR", "MEDICO", "AUDITOR", "SENDER", "VIEWER"],
  // O MANAGER não contém o MEDICO desde a STC-1333: a Conduta Médica é só do Médico e do ADMIN.
  MANAGER: ["CHECKER", "SENDER", "VIEWER"],
};

/** O cargo da lista que já contém `papel`, ou undefined. */
export function cargoQueContem(papel: UserRole, papeis: UserRole[]): UserRole | undefined {
  return PRECEDENCIA_PAPEIS.find((outro) => papeis.includes(outro) && CARGOS_CONTIDOS[outro]?.includes(papel));
}

/** A lista sem os cargos que outro dela já contém. */
export function semCargosContidos(papeis: UserRole[]): UserRole[] {
  return papeis.filter((p) => !cargoQueContem(p, papeis));
}

/** Tem pelo menos um dos cargos permitidos — a mesma regra do `_exigir_papel` do back. */
export function temAlgumPapel(papeis: UserRole[], permitidos: UserRole[]): boolean {
  return papeis.some((p) => permitidos.includes(p));
}

/**
 * Auditor (STC-1374): vê tudo o que o ADMIN vê e não altera nada. Vale enquanto
 * ele for o único cargo. Espelho de `somente_leitura` em back-end/app/models/user.py,
 * que é quem barra a escrita de verdade; aqui só se esconde o que ele não pode usar.
 */
export function eSomenteLeitura(papeis: UserRole[]): boolean {
  return papeis.length > 0 && papeis.every((p) => p === "AUDITOR");
}

/**
 * Pode ABRIR a tela: tem um dos cargos dela ou é o Auditor numa tela do ADMIN.
 * Para o que se faz dentro da tela, use as flags de `usePermissions`.
 */
export function podeVerTela(papeis: UserRole[], permitidos: UserRole[]): boolean {
  return temAlgumPapel(papeis, permitidos) || (papeis.includes("AUDITOR") && permitidos.includes("ADMIN"));
}


/**
 * Quem usa a tela Conduta Médica e ajusta as regras de conduta por empresa.
 * Espelho de `CONDUTA_ROLES` em back-end/app/core/auth.py. Mude as duas juntas.
 */
// O Gestor saiu da Conduta Médica na STC-1333 (17/12/2026).
export const CONDUTA_ROLES: UserRole[] = ["ADMIN", "MEDICO"];

export interface PermissionsHook {
  user: any;
  /** Papel principal (o primeiro de `roles`). Para PERMISSÃO, use as flags abaixo. */
  role?: UserRole;
  /** Todos os cargos do usuário, na ordem de `PRECEDENCIA_PAPEIS`. */
  roles: UserRole[];
  isAdmin: boolean;
  /** ADMIN ou MANAGER: acesso administrativo (MANAGER sem operações destrutivas) */
  isManagement: boolean;
  /** ADMIN ou CURATOR: curadoria do catálogo de exames. MANAGER fica de fora. */
  canCurateExams: boolean;
  /** Dashboard de indicadores: ADMIN sempre; o Gestor salvo se a gestão desmarcou (STC-1333). */
  canViewDashboard: boolean;
  /** Tela Conduta Médica e regras de conduta por empresa: ADMIN e MEDICO — ver `CONDUTA_ROLES`. */
  canUseConduta: boolean;
  isChecker: boolean;
  isSender: boolean;
  canManageUsers: boolean;
  canValidateExams: boolean;
  canSendDocuments: boolean;
  /** Apenas ADMIN: exclusões e operações de sistema */
  canDelete: boolean;
  /**
   * Auditor (STC-1374): vê as telas e os menus do ADMIN, mas nenhuma flag de
   * ação acima fica verdadeira para ele. Use para mostrar o "Somente leitura".
   */
  somenteLeitura: boolean;
  isLoading: boolean;
  isAuthenticated: boolean;
}

/**
 * Cada flag é "tem algum cargo que permite". Somar cargos só soma acesso: o
 * CURATOR + SENDER continua sem aprovar na Checagem (nenhum dos dois aprova),
 * mas envia documento, porque o SENDER envia. Quem barra de verdade é o
 * back-end; aqui só se decide o que aparece.
 */
function buildPermissions(roles: UserRole[], verDashboard?: boolean) {
  const tem = (...permitidos: UserRole[]) => temAlgumPapel(roles, permitidos);
  const isAdmin = tem("ADMIN");
  const isManagement = tem("ADMIN", "MANAGER");
  // Curadoria do catálogo é separada da gestão: MANAGER não entra de propósito.
  const canCurateExams = tem("ADMIN", "CURATOR");
  // Espelho de `pode_ver_dashboard` em back-end/app/models/user.py (STC-1333): só
  // o Administrador (sempre) e o Gestor, salvo se a gestão desmarcou "Ver o
  // dashboard" (chega no login como `ver_dashboard`; sessão anterior ao campo vê).
  const canViewDashboard = tem("ADMIN", "AUDITOR") || (tem("MANAGER") && verDashboard !== false);
  // Com a Conduta Médica oculta (`lib/conduta-medica.ts`), ninguém a usa, nem os Critérios de Aptidão.
  const canUseConduta = CONDUTA_MEDICA_VISIVEL && temAlgumPapel(roles, CONDUTA_ROLES);
  const isChecker = tem("CHECKER") || isManagement;
  const isSender = tem("SENDER") || isManagement;

  return {
    isAdmin,
    isManagement,
    canCurateExams,
    canViewDashboard,
    canUseConduta,
    isChecker,
    isSender,
    canManageUsers: isManagement,
    canValidateExams: isChecker,
    canSendDocuments: isSender,
    canDelete: isAdmin,
    somenteLeitura: eSomenteLeitura(roles),
  };
}

/**
 * Hook para verificar permissões do usuário baseado em seu role.
 *
 * @example
 * ```tsx
 * const { canManageUsers, canValidateExams } = usePermissions();
 *
 * return (
 *   <>
 *     {canManageUsers && <AdminPanel />}
 *     {canValidateExams && <ValidationPanel />}
 *   </>
 * );
 * ```
 */
export function usePermissions(): PermissionsHook {
  const { data: session, status } = useSession();

  const bypassAuth =
    process.env.NODE_ENV !== "production" &&
    process.env.NEXT_PUBLIC_DEV_AUTH_BYPASS === "true";
  // Aceita vários separados por vírgula ("CHECKER,SENDER") para testar combinações.
  const devRoles = papeisDoUsuario({
    roles: (process.env.NEXT_PUBLIC_DEV_ROLE || "ADMIN").split(",").map((r) => r.trim() as UserRole),
  });

  if (bypassAuth) {
    return {
      user: { role: devRoles[0], roles: devRoles, email: "dev@local" },
      role: devRoles[0],
      roles: devRoles,
      ...buildPermissions(devRoles),
      isLoading: false,
      isAuthenticated: true,
    };
  }

  const user = session?.user;
  const roles = papeisDoUsuario(user);

  const isLoading = status === "loading";
  const isAuthenticated = status === "authenticated";

  return {
    user,
    role: roles[0],
    roles,
    ...buildPermissions(roles, user?.ver_dashboard),
    isLoading,
    isAuthenticated,
  };
}
