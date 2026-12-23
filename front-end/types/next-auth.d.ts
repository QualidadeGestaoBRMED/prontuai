import NextAuth, { DefaultSession } from "next-auth";
import { JWT } from "next-auth/jwt";

declare module "next-auth" {
  interface Session {
    user: {
      id: string;
      name: string;
      email: string;
      image?: string;
      role: "ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER";
      /** Todos os cargos; `role` é o principal. Sessão anterior aos cargos múltiplos não tem. */
      roles?: ("ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER")[];
      is_active: boolean;
      /** Gestor vê o dashboard (padrão true). Só vale para o MANAGER; ver `canViewDashboard`. */
      ver_dashboard?: boolean;
    };
  }

  interface User {
    access_token: string;
    user: {
      id: string;
      email: string;
      name: string;
      role: "ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER";
      /** Todos os cargos; `role` é o principal. Sessão anterior aos cargos múltiplos não tem. */
      roles?: ("ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER")[];
      is_active: boolean;
      /** Gestor vê o dashboard (padrão true). Só vale para o MANAGER; ver `canViewDashboard`. */
      ver_dashboard?: boolean;
    };
  }
}

declare module "next-auth/jwt" {
  interface JWT {
    accessToken?: string;
    refreshToken?: string;
    user?: {
      id: string;
      email: string;
      name: string;
      image?: string;
      role: "ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER";
      /** Todos os cargos; `role` é o principal. Sessão anterior aos cargos múltiplos não tem. */
      roles?: ("ADMIN" | "MANAGER" | "CURATOR" | "MEDICO" | "AUDITOR" | "CHECKER" | "SENDER" | "VIEWER")[];
      is_active: boolean;
      /** Gestor vê o dashboard (padrão true). Só vale para o MANAGER; ver `canViewDashboard`. */
      ver_dashboard?: boolean;
    };
  }
}
