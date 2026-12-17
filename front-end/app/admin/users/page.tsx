"use client";

import { useState, useEffect, useCallback } from "react";
import { useSession } from "next-auth/react";
import { AppSidebar } from "@/components/app-sidebar";
import {
  SidebarInset,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar";
import UserDropdown from "@/components/user-dropdown";
import { RequireRole } from "@/components/require-role";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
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
import { Lock } from "lucide-react";
import { API_ENDPOINTS } from "@/lib/config";
import { authFetch } from "@/lib/auth-fetch";
import { papeisDoUsuario, usePermissions, type UserRole } from "@/hooks/usePermissions";
import {
  CARGOS_INTERNOS,
  DicaDoEmail,
  FormularioAcesso,
  ROTULO_CARGO,
  tipoDoEmail,
  type TipoConta,
} from "@/components/usuarios/formulario-acesso";

interface User {
  id: string;
  email: string;
  name: string;
  /** Papel principal; os cargos todos estão em `roles`. */
  role: UserRole;
  roles?: UserRole[];
  clinic_id?: string | null;
  is_active: boolean;
  /** Gestor vê o dashboard (padrão true). */
  ver_dashboard?: boolean;
  created_at: string;
  updated_at: string;
}

interface Clinic {
  id: string;
  name: string;
  cnpj?: string;
  phone?: string;
  is_active: boolean;
}

const roleLabels = ROTULO_CARGO;

const roleBadges: Record<UserRole, string> = {
  ADMIN: "bg-purple-100 text-purple-800",
  MANAGER: "bg-amber-100 text-amber-800",
  CURATOR: "bg-teal-100 text-teal-800",
  MEDICO: "bg-rose-100 text-rose-800",
  CHECKER: "bg-blue-100 text-blue-800",
  SENDER: "bg-green-100 text-green-800",
  FILIAL: "bg-emerald-100 text-emerald-800",
  VIEWER: "bg-slate-100 text-slate-800",
};

// Espelho de `PAPEIS_DO_GESTOR` em back-end/app/api/v1/users.py: o que o
// MANAGER pode atribuir e quem ele pode editar.
const PAPEIS_DO_GESTOR: UserRole[] = ["CHECKER", "SENDER"];

/** Os papéis que vão ao servidor: a Filial é SENDER + FILIAL (FILIAL não existe sem o SENDER). */
function papeisDoCargo(cargo: UserRole): UserRole[] {
  return cargo === "FILIAL" ? ["SENDER", "FILIAL"] : [cargo];
}

/** O cargo gravado: conta de clínica é Enviador ou Filial; a interna, o escolhido. */
function cargoFinal(tipo: TipoConta | null, cargo: UserRole | null): UserRole | null {
  if (tipo === "clinica") return cargo === "FILIAL" ? "FILIAL" : "SENDER";
  if (tipo === "interna" && cargo && cargo !== "SENDER") return cargo;
  return null;
}

/**
 * O tipo de conta com que o "Editar" abre: pelo que a conta É hoje, não pelo
 * domínio. Quem tem Enviador abre como clínica (inclusive as contas gravadas
 * com Checador + Enviador); quem tem cargo interno, como equipe.
 */
function tipoInicial(user: User): TipoConta | null {
  const papeis = papeisDoUsuario(user);
  if (papeis.includes("SENDER")) return "clinica";
  if (papeis.some((c) => CARGOS_INTERNOS.includes(c))) return "interna";
  return tipoDoEmail(user.email);
}

/** O corpo de erro do back, que é JSON nos erros de negócio e texto num 500. */
async function mensagemDeErro(response: Response, padrao: string) {
  const corpo = await response.text();
  try {
    return JSON.parse(corpo).detail ?? corpo ?? padrao;
  } catch {
    return corpo || padrao;
  }
}

export default function UsersAdminPage() {
  const { data: session } = useSession();
  // Com DEV_AUTH_BYPASS não existe sessão do NextAuth, mas o proxy chama o
  // back-end do mesmo jeito (e lá vale o usuário de dev). Esperar por
  // session.user.email deixava a lista presa no skeleton e os botões sem efeito
  // em dev. Mesmo padrão de Auditoria e Clínicas; inerte em produção.
  const bypassAuth =
    process.env.NODE_ENV !== "production" &&
    process.env.NEXT_PUBLIC_DEV_AUTH_BYPASS === "true";
  const temSessao = bypassAuth || !!session?.user?.email;
  // MANAGER pode gerenciar usuários, mas só atribui CHECKER (equipe) e SENDER (clínica)
  const { isAdmin: canAssignAdmin } = usePermissions();
  const cargosPermitidos: UserRole[] = canAssignAdmin
    ? CARGOS_INTERNOS
    : CARGOS_INTERNOS.filter((c) => PAPEIS_DO_GESTOR.includes(c));
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [selectedUser, setSelectedUser] = useState<User | null>(null);

  // Estados das clínicas
  const [clinics, setClinics] = useState<Clinic[]>([]);
  const [loadingClinics, setLoadingClinics] = useState(false);

  // Modal de confirmação de desativação
  const [deactivateModalOpen, setDeactivateModalOpen] = useState(false);
  const [userToDeactivate, setUserToDeactivate] = useState<User | null>(null);
  const [deactivating, setDeactivating] = useState(false);

  // Estados do formulário
  const [formEmail, setFormEmail] = useState("");
  const [formName, setFormName] = useState("");
  // Nenhum cargo marcado ao abrir: o Checador pré-marcado é o que fez contas de
  // clínica saírem com leitura de todas as clínicas (STC-1333).
  const [formCargo, setFormCargo] = useState<UserRole | null>(null);
  // null = segue a sugestão do domínio do e-mail.
  const [formTipo, setFormTipo] = useState<TipoConta | null>(null);
  const [formConfirmado, setFormConfirmado] = useState(false);
  // Checkbox "Ver o dashboard" do Gestor. null = padrão (vê).
  const [formVerDashboard, setFormVerDashboard] = useState<boolean | null>(null);
  const [formClinicId, setFormClinicId] = useState("");
  const [emailError, setEmailError] = useState("");
  const [creating, setCreating] = useState(false);

  const validateEmail = (email: string) => {
    const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    if (!email) {
      setEmailError("");
      return false;
    }
    if (!emailRegex.test(email)) {
      setEmailError("Email inválido. Use o formato: exemplo@dominio.com");
      return false;
    }
    setEmailError("");
    return true;
  };

  const handleEmailChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.value;
    setFormEmail(value);
    // E-mail novo, sugestão nova: a troca de tipo e a confirmação valiam para o anterior.
    setFormTipo(null);
    setFormConfirmado(false);
    if (value) {
      validateEmail(value);
    } else {
      setEmailError("");
    }
  };

  const fetchUsers = useCallback(async () => {
    if (!temSessao) return;

    try {
      const response = await authFetch(API_ENDPOINTS.USERS);

      if (!response.ok) throw new Error("Erro ao carregar usuários");

      const data = await response.json();
      setUsers(data);
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao carregar usuários");
    } finally {
      setLoading(false);
    }
  }, [temSessao]);

  const fetchClinics = useCallback(async () => {
    if (!temSessao) return;

    setLoadingClinics(true);
    try {
      const response = await authFetch(API_ENDPOINTS.CLINICS);

      if (!response.ok) throw new Error("Erro ao carregar clínicas");

      const data = await response.json();
      setClinics(data);
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao carregar clínicas");
    } finally {
      setLoadingClinics(false);
    }
  }, [temSessao]);

  useEffect(() => {
    fetchUsers();
  }, [fetchUsers]);

  useEffect(() => {
    if (createModalOpen || editModalOpen) {
      fetchClinics();
    }
  }, [createModalOpen, editModalOpen, fetchClinics]);

  const sugeridoNovo = emailError ? null : tipoDoEmail(formEmail);
  const tipoNovo = sugeridoNovo === null ? null : formTipo ?? sugeridoNovo;
  const sugeridoEdicao = selectedUser ? tipoDoEmail(selectedUser.email) : null;
  const tipoEdicao = formTipo ?? sugeridoEdicao;
  const cargoNovo = cargoFinal(tipoNovo, formCargo);
  const cargoEdicao = cargoFinal(tipoEdicao, formCargo);
  // E-mail de fora como equipe interna só sai com a confirmação marcada (o servidor também exige).
  const faltaConfirmarNovo = sugeridoNovo === "clinica" && tipoNovo === "interna" && !formConfirmado;
  const faltaConfirmarEdicao = sugeridoEdicao === "clinica" && tipoEdicao === "interna" && !formConfirmado;

  const verDashboardEfetivo = formVerDashboard ?? true;
  // Trocar o cargo volta o checkbox ao padrão.
  const escolherCargo = (cargo: UserRole) => {
    setFormCargo(cargo);
    setFormVerDashboard(null);
  };

  /** Campos comuns ao criar e ao editar: o checkbox do Gestor (só o ADMIN muda) e a confirmação. */
  const extrasDoCargo = (cargo: UserRole, tipo: TipoConta | null, sugerido: TipoConta | null) => ({
    ...(canAssignAdmin && cargo === "MANAGER" ? { ver_dashboard: verDashboardEfetivo } : {}),
    ...(sugerido === "clinica" && tipo === "interna" ? { confirmar_acesso_interno: formConfirmado } : {}),
  });

  const limparFormulario = () => {
    setFormEmail("");
    setFormName("");
    setFormCargo(null);
    setFormTipo(null);
    setFormConfirmado(false);
    setFormVerDashboard(null);
    setFormClinicId("");
    setEmailError("");
  };

  const handleCreateUser = async () => {
    if (!temSessao || !formEmail || !formName) {
      toast.error("Preencha todos os campos");
      return;
    }

    if (!cargoNovo) {
      toast.error("Selecione o cargo do usuário");
      return;
    }

    if ((cargoNovo === "SENDER" || cargoNovo === "FILIAL") && !formClinicId) {
      toast.error("Selecione a clínica vinculada");
      return;
    }

    // Validar formato de email
    const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    if (!emailRegex.test(formEmail)) {
      toast.error("Email inválido. Use o formato: exemplo@dominio.com");
      return;
    }

    setCreating(true);
    try {
      const body: {
        email: string;
        name: string;
        roles: UserRole[];
        clinic_id?: string;
        ver_dashboard?: boolean;
        confirmar_acesso_interno?: boolean;
      } = {
        email: formEmail,
        name: formName,
        roles: papeisDoCargo(cargoNovo),
        ...extrasDoCargo(cargoNovo, tipoNovo, sugeridoNovo),
      };

      // A clínica vai só para conta de clínica (Enviador)
      if (cargoNovo === "SENDER" || cargoNovo === "FILIAL") {
        body.clinic_id = formClinicId;
      }

      const response = await authFetch(API_ENDPOINTS.USERS, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body),
      });

      if (!response.ok) {
        // O back-end devolve JSON nos erros de negócio, mas um 500 vem como
        // texto puro ("Internal Server Error"). Fazer .json() direto estourava
        // no parse e o toast mostrava o erro do parse em vez da causa.
        throw new Error(await mensagemDeErro(response, "Erro ao criar usuário"));
      }

      toast.success("Usuário criado com sucesso!");
      setCreateModalOpen(false);
      limparFormulario();
      fetchUsers();
    } catch (error) {
      console.error("Erro:", error);
      const errorMessage = error instanceof Error ? error.message : "Erro ao criar usuário";
      toast.error(errorMessage);
    } finally {
      setCreating(false);
    }
  };

  const handleUpdateUser = async () => {
    if (!temSessao || !selectedUser) return;

    if (!cargoEdicao) {
      toast.error("Selecione o cargo do usuário");
      return;
    }
    if ((cargoEdicao === "SENDER" || cargoEdicao === "FILIAL") && !formClinicId) {
      toast.error("Selecione a clínica vinculada");
      return;
    }

    try {
      const response = await authFetch(API_ENDPOINTS.USER_BY_ID(selectedUser.id), {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          name: formName,
          roles: papeisDoCargo(cargoEdicao),
          ...extrasDoCargo(cargoEdicao, tipoEdicao, sugeridoEdicao),
          is_active: selectedUser.is_active,
          // Sem SENDER a clínica não vai: se ele tinha e perdeu o cargo, o
          // back-end tira a clínica junto.
          ...(cargoEdicao === "SENDER" || cargoEdicao === "FILIAL" ? { clinic_id: formClinicId } : {}),
        }),
      });

      if (!response.ok) throw new Error(await mensagemDeErro(response, "Erro ao atualizar usuário"));

      toast.success("Usuário atualizado com sucesso!");
      setEditModalOpen(false);
      setSelectedUser(null);
      fetchUsers();
    } catch (error) {
      console.error("Erro:", error);
      toast.error(error instanceof Error ? error.message : "Erro ao atualizar usuário");
    }
  };

  const handleToggleActive = async (user: User) => {
    // Se estiver desativando, mostrar modal de confirmação
    if (user.is_active) {
      setUserToDeactivate(user);
      setDeactivateModalOpen(true);
      return;
    }

    // Se estiver ativando, executar diretamente
    if (!temSessao) return;

    try {
      const response = await authFetch(API_ENDPOINTS.USER_BY_ID(user.id), {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          is_active: true,
        }),
      });

      if (!response.ok) throw new Error("Erro ao atualizar status");

      toast.success("Usuário ativado com sucesso!");
      fetchUsers();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao atualizar status");
    }
  };

  const confirmDeactivate = async () => {
    if (!temSessao || !userToDeactivate) return;

    setDeactivating(true);
    try {
      const response = await authFetch(API_ENDPOINTS.USER_BY_ID(userToDeactivate.id), {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          is_active: false,
        }),
      });

      if (!response.ok) throw new Error("Erro ao desativar usuário");

      toast.success("Usuário desativado com sucesso!");
      setDeactivateModalOpen(false);
      setUserToDeactivate(null);
      fetchUsers();
    } catch (error) {
      console.error("Erro:", error);
      toast.error("Erro ao desativar usuário");
    } finally {
      setDeactivating(false);
    }
  };

  const openEditModal = (user: User) => {
    setSelectedUser(user);
    setFormName(user.name);
    // Conta gravada com dois cargos (19/10–17/12/2026) abre com um só; o
    // formulário avisa, e salvar grava esse.
    const tipo = tipoInicial(user);
    setFormTipo(tipo);
    setFormCargo(
      tipo === "clinica"
        ? papeisDoUsuario(user).includes("FILIAL") ? "FILIAL" : "SENDER"
        : papeisDoUsuario(user).find((c) => CARGOS_INTERNOS.includes(c)) ?? null,
    );
    setFormConfirmado(false);
    setFormVerDashboard(papeisDoUsuario(user).includes("MANAGER") && user.ver_dashboard === false ? false : null);
    setFormClinicId(user.clinic_id ?? "");
    setEditModalOpen(true);
  };

  return (
    <RequireRole allowedRoles={["ADMIN", "MANAGER"]}>
      <SidebarProvider>
        <AppSidebar />
        <SidebarInset className="bg-sidebar">
          <header className="flex h-16 shrink-0 items-center gap-2 px-4 md:px-6 lg:px-8 bg-sidebar text-sidebar-foreground">
            <SidebarTrigger className="-ms-2 text-sidebar-foreground" />
            <h1 className="text-lg font-semibold">Gerenciar Usuários</h1>
            <div className="ml-auto">
              <UserDropdown />
            </div>
          </header>

          <main className="p-4 md:p-6 lg:p-8">
            <div className="mb-6 flex items-center justify-between">
              <div>
                <h2 className="text-2xl font-bold text-white">Usuários do Sistema</h2>
                <p className="text-sm text-white/80 mt-1">
                  Gerencie permissões e acesso dos usuários
                </p>
              </div>
              <Button
                onClick={() => {
                  limparFormulario();
                  setCreateModalOpen(true);
                }}
                className="hover:scale-105 transition-transform"
              >
                + Novo Usuário
              </Button>
            </div>

            <div className="bg-white rounded-lg shadow">
              <table className="w-full">
                <thead className="bg-gray-50 border-b">
                  <tr>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase">
                      Nome
                    </th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase">
                      Email
                    </th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase">
                      Cargo
                    </th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase">
                      Status
                    </th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase">
                      Ações
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-200">
                  {loading ? (
                    // Skeleton loader - mostra 3 linhas placeholder
                    Array.from({ length: 3 }).map((_, i) => (
                      <tr key={i} className="animate-pulse">
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="h-4 bg-gray-200 rounded w-32"></div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="h-4 bg-gray-200 rounded w-48"></div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="h-6 bg-gray-200 rounded-full w-24"></div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="h-6 bg-gray-200 rounded-full w-16"></div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <div className="flex gap-2">
                            <div className="h-8 bg-gray-200 rounded w-16"></div>
                            <div className="h-8 bg-gray-200 rounded w-20"></div>
                          </div>
                        </td>
                      </tr>
                    ))
                  ) : users.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="px-6 py-12 text-center text-gray-500">
                        Nenhum usuário encontrado
                      </td>
                    </tr>
                  ) : (
                    users.map((user) => (
                      <tr key={user.id}>
                        <td className="px-6 py-4 whitespace-nowrap text-sm">
                          {user.name}
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-600">
                          {user.email}
                        </td>
                        <td className="px-6 py-4">
                          <div className="flex flex-wrap gap-1">
                            {papeisDoUsuario(user).map((papel) => (
                              <span
                                key={papel}
                                className={`whitespace-nowrap px-2 py-1 text-xs rounded-full ${roleBadges[papel]}`}
                              >
                                {roleLabels[papel]}
                              </span>
                            ))}
                            {papeisDoUsuario(user).includes("MANAGER") && user.ver_dashboard === false && (
                              <span className="whitespace-nowrap rounded-full bg-gray-100 px-2 py-1 text-xs text-gray-600">
                                Sem dashboard
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap">
                          <span
                            className={`px-2 py-1 text-xs rounded-full ${
                              user.is_active
                                ? "bg-green-100 text-green-800"
                                : "bg-red-100 text-red-800"
                            }`}
                          >
                            {user.is_active ? "Ativo" : "Inativo"}
                          </span>
                        </td>
                        <td className="px-6 py-4 whitespace-nowrap text-sm space-x-2">
                          {/* Espelha `_assert_manager_can_edit` do back-end: o
                              gestor só edita quem tem apenas CHECKER/SENDER e
                              nunca ativa ou desativa. Esconder aqui é só para
                              não oferecer um botão que o servidor vai recusar. */}
                          {(canAssignAdmin ||
                            papeisDoUsuario(user).every((p) => PAPEIS_DO_GESTOR.includes(p))) && (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => openEditModal(user)}
                            >
                              Editar
                            </Button>
                          )}
                          {canAssignAdmin && (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => handleToggleActive(user)}
                            >
                              {user.is_active ? "Desativar" : "Ativar"}
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </main>
        </SidebarInset>

        {/* Create User Modal */}
        <Dialog
          open={createModalOpen}
          onOpenChange={(aberto) => {
            setCreateModalOpen(aberto);
            if (!aberto) limparFormulario();
          }}
        >
          <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-2xl">
            <DialogHeader>
              <DialogTitle>Novo usuário</DialogTitle>
              <DialogDescription>O e-mail sugere se a conta é da equipe BR MED ou de uma clínica</DialogDescription>
            </DialogHeader>

            <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <Label htmlFor="email">E-mail</Label>
                  <Input
                    id="email"
                    type="email"
                    placeholder="usuario@dominio.com.br"
                    value={formEmail}
                    onChange={handleEmailChange}
                    className={emailError ? "border-red-500" : ""}
                  />
                  {emailError ? (
                    <p className="text-xs text-red-500 mt-1">{emailError}</p>
                  ) : (
                    <DicaDoEmail tipo={sugeridoNovo} />
                  )}
                </div>
                <div>
                  <Label htmlFor="name">Nome</Label>
                  <Input
                    id="name"
                    placeholder={tipoNovo === "clinica" ? "CIDADE - UF - CLÍNICA" : "Nome completo"}
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                  />
                </div>
              </div>

              <FormularioAcesso
                tipoSugerido={sugeridoNovo}
                tipo={tipoNovo}
                onTipo={setFormTipo}
                confirmadoExterno={formConfirmado}
                onConfirmadoExterno={setFormConfirmado}
                verDashboard={verDashboardEfetivo}
                onVerDashboard={setFormVerDashboard}
                podeMudarDashboard={canAssignAdmin}
                podeFilial={canAssignAdmin}
                cargo={formCargo}
                onCargo={escolherCargo}
                cargosPermitidos={cargosPermitidos}
                clinicId={formClinicId}
                onClinica={setFormClinicId}
                clinicas={clinics}
                carregandoClinicas={loadingClinics}
              />
            </div>

            <DialogFooter>
              <Button
                variant="outline"
                onClick={() => {
                  setCreateModalOpen(false);
                  limparFormulario();
                }}
                disabled={creating}
              >
                Cancelar
              </Button>
              <Button
                onClick={handleCreateUser}
                disabled={
                  creating ||
                  !!emailError ||
                  !formEmail ||
                  !formName ||
                  !cargoNovo ||
                  faltaConfirmarNovo ||
                  ((cargoNovo === "SENDER" || cargoNovo === "FILIAL") && !formClinicId)
                }
              >
                {creating ? "Criando..." : "Criar usuário"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Edit User Modal */}
        <Dialog open={editModalOpen} onOpenChange={setEditModalOpen}>
          <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-2xl">
            <DialogHeader>
              <DialogTitle>Editar usuário</DialogTitle>
              <DialogDescription>Atualize os dados de acesso deste usuário</DialogDescription>
            </DialogHeader>

            <div className="space-y-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <Label>E-mail</Label>
                  <div className="relative">
                    <Lock className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
                    <Input value={selectedUser?.email || ""} disabled className="pl-8" />
                  </div>
                  <DicaDoEmail tipo={sugeridoEdicao} />
                </div>
                <div>
                  <Label htmlFor="edit-name">Nome</Label>
                  <Input id="edit-name" value={formName} onChange={(e) => setFormName(e.target.value)} />
                </div>
              </div>

              <FormularioAcesso
                tipoSugerido={sugeridoEdicao}
                tipo={tipoEdicao}
                onTipo={setFormTipo}
                confirmadoExterno={formConfirmado}
                onConfirmadoExterno={setFormConfirmado}
                verDashboard={verDashboardEfetivo}
                onVerDashboard={setFormVerDashboard}
                podeMudarDashboard={canAssignAdmin}
                podeFilial={canAssignAdmin}
                cargo={formCargo}
                onCargo={escolherCargo}
                cargosPermitidos={cargosPermitidos}
                clinicId={formClinicId}
                onClinica={setFormClinicId}
                clinicas={clinics}
                carregandoClinicas={loadingClinics}
                cargosAtuais={selectedUser ? papeisDoUsuario(selectedUser) : undefined}
              />
            </div>

            <DialogFooter>
              <Button variant="outline" onClick={() => setEditModalOpen(false)}>
                Cancelar
              </Button>
              <Button
                onClick={handleUpdateUser}
                disabled={!cargoEdicao || faltaConfirmarEdicao || ((cargoEdicao === "SENDER" || cargoEdicao === "FILIAL") && !formClinicId)}
              >
                Salvar alterações
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>

        {/* Deactivate Confirmation Modal */}
        <Dialog open={deactivateModalOpen} onOpenChange={setDeactivateModalOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>Confirmar Desativação</DialogTitle>
              <DialogDescription>
                Tem certeza que deseja desativar este usuário?
              </DialogDescription>
            </DialogHeader>

            <div className="py-4">
              <div className="bg-yellow-50 border border-yellow-200 rounded-md p-4">
                <div className="flex items-start">
                  <div className="flex-shrink-0">
                    <svg className="h-5 w-5 text-yellow-400" viewBox="0 0 20 20" fill="currentColor">
                      <path fillRule="evenodd" d="M8.257 3.099c.765-1.36 2.722-1.36 3.486 0l5.58 9.92c.75 1.334-.213 2.98-1.742 2.98H4.42c-1.53 0-2.493-1.646-1.743-2.98l5.58-9.92zM11 13a1 1 0 11-2 0 1 1 0 012 0zm-1-8a1 1 0 00-1 1v3a1 1 0 002 0V6a1 1 0 00-1-1z" clipRule="evenodd" />
                    </svg>
                  </div>
                  <div className="ml-3">
                    <h3 className="text-sm font-medium text-yellow-800">
                      Atenção
                    </h3>
                    <div className="mt-2 text-sm text-yellow-700">
                      <p>
                        O usuário <span className="font-semibold">{userToDeactivate?.name}</span> ({userToDeactivate?.email}) será desativado e não poderá mais acessar o sistema.
                      </p>
                    </div>
                  </div>
                </div>
              </div>
            </div>

            <DialogFooter>
              <Button
                variant="outline"
                onClick={() => {
                  setDeactivateModalOpen(false);
                  setUserToDeactivate(null);
                }}
                disabled={deactivating}
              >
                Cancelar
              </Button>
              <Button
                variant="destructive"
                onClick={confirmDeactivate}
                disabled={deactivating}
              >
                {deactivating ? "Desativando..." : "Desativar Usuário"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </SidebarProvider>
    </RequireRole>
  );
}
