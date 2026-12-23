from enum import Enum
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from typing import Iterable, List, Optional
from datetime import datetime


class UserRole(str, Enum):
    """Roles de usuários no sistema"""
    ADMIN = "ADMIN"      # Acesso total + gerenciar usuários
    MANAGER = "MANAGER"  # Gestor: igual ao ADMIN, exceto exclusões e operações de sistema
    CURATOR = "CURATOR"  # Curadoria do catálogo de exames + Menu Principal em somente leitura
    CHECKER = "CHECKER"  # Apenas checagem de exames
    MEDICO = "MEDICO"    # Tela Conduta Médica + regras de conduta por empresa; não aprova na Checagem
    AUDITOR = "AUDITOR"  # Vê tudo o que o ADMIN vê e não altera nada (STC-1374)
    SENDER = "SENDER"    # Apenas enviar documentos (pendentes)
    VIEWER = "VIEWER"    # Visualizador: só o dashboard de indicadores, sem acesso a documentos


# Papéis sem clinic_id, que leem documentos de TODAS as clínicas. O SENDER é o
# único preso a uma clínica. Fonte única: antes esta lista era copiada em três
# lugares (rota de documentos e duas consultas), e um papel novo precisava ser
# lembrado em cada um — esquecer um deles fazia o papel cair no ramo do SENDER.
GLOBAL_READ_ROLES = frozenset({
    UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR, UserRole.MEDICO,
    UserRole.AUDITOR,
})


# Um usuário pode ter mais de um cargo (`roles`), e `role` continua existindo
# como o PAPEL PRINCIPAL: o mais forte da lista, nesta ordem.
#
# O principal não é cosmético. É ele que vai para `audit_logs.user_role`, e a
# consulta do dashboard só reconhece revisão humana quando ele é ADMIN, CHECKER
# ou MANAGER — por isso CHECKER vem antes de CURATOR: quem acumula os dois
# continua tendo a revisão contada. E SENDER vem depois de todo cargo que lê
# documentos, de modo que o principal só é SENDER quando nenhum outro cargo
# dá leitura de documento; todo `role == SENDER` que recorta dado por clínica
# continua certo sem mudar uma linha.
#
# VIEWER fica DEPOIS do SENDER, e não por ser "menor": se viesse antes, o
# Enviador + Visualizador teria principal VIEWER e escaparia de todo recorte
# `role == SENDER` (ler documento de outra clínica, por exemplo). Como o VIEWER
# não dá acesso a documento nenhum, deixá-lo por último não tira nada de
# ninguém — o principal só é VIEWER quando ele é o único cargo.
#
# MEDICO lê documento de todas as clínicas (a tela Conduta Médica), então vem
# antes do SENDER pela mesma razão do CURATOR; e depois do CHECKER, para quem
# acumula os dois continuar com a revisão contada no dashboard. Pode ser o único
# cargo, e por isso está no enum `userrole` do Postgres.
#
# AUDITOR (STC-1374) lê documentos de todas as clínicas, então também vem antes
# do SENDER. Como não decide nada, nunca aparece como revisão no dashboard.
#
# Permissão é outra coisa: para PODER algo, basta ter o cargo em qualquer
# posição da lista (ver `User.tem_papel` e `_exigir_papel` em core/auth.py).
PRECEDENCIA_PAPEIS = (
    UserRole.ADMIN, UserRole.MANAGER, UserRole.CHECKER, UserRole.CURATOR, UserRole.MEDICO,
    UserRole.AUDITOR, UserRole.SENDER, UserRole.VIEWER,
)


# Cargo que outro já contém não se acumula com ele: "Gestor + Visualizador"
# não dá nada além do Gestor sozinho, e a lista dizia o contrário a quem a lia.
# O ADMIN contém todos; o MANAGER contém checagem, envio, dashboard e conduta
# (`require_checker`, `require_sender`, `require_dashboard` e `require_conduta` em
# core/auth.py).
#
# O SENDER entra mesmo prendendo o usuário a uma clínica: decisão de produto
# (out/2026). Ninguém usava a combinação, e o ADMIN/MANAGER que envia segue o
# caminho de quem não tem clínica.
#
# Espelho em front-end/hooks/usePermissions.ts (`CARGOS_CONTIDOS`). Mude os dois
# juntos — e ao dar acesso novo ao MANAGER, veja se ele passou a conter mais um.
CARGOS_CONTIDOS: dict[UserRole, frozenset[UserRole]] = {
    UserRole.ADMIN: frozenset(UserRole) - {UserRole.ADMIN},
    # O MANAGER não contém o MEDICO desde a STC-1333 (17/12/2026): a Conduta
    # Médica (`require_conduta` em core/auth.py) é só do Médico e do ADMIN.
    UserRole.MANAGER: frozenset({
        UserRole.CHECKER, UserRole.SENDER, UserRole.VIEWER,
    }),
}


# Cargos retirados do código que ainda podem estar gravados no banco. A Filial saiu
# da staging em 18/12/2026 e está guardada na branch STC-982-filial-guardada.
CARGOS_EXTINTOS = frozenset({"FILIAL"})


def cargo_que_contem(papel: UserRole, papeis: Iterable[UserRole | str]) -> Optional[UserRole]:
    """O cargo da lista que já contém `papel`, ou None."""
    for outro in normalizar_papeis(papeis):
        if papel in CARGOS_CONTIDOS.get(outro, ()):
            return outro
    return None


def normalizar_papeis(papeis: Iterable[UserRole | str]) -> List[UserRole]:
    """Sem repetição e na ordem de `PRECEDENCIA_PAPEIS`: o primeiro é o principal."""
    conjunto = {UserRole(p) for p in papeis}
    return [p for p in PRECEDENCIA_PAPEIS if p in conjunto]


def papel_principal(papeis: Iterable[UserRole | str]) -> UserRole:
    normalizados = normalizar_papeis(papeis)
    if not normalizados:
        raise ValueError("O usuário precisa ter pelo menos um cargo")
    return normalizados[0]


class User(BaseModel):
    """Modelo de usuário do sistema"""
    id: Optional[str] = None
    email: EmailStr
    name: str
    # Papel principal, derivado de `roles` (ver PRECEDENCIA_PAPEIS). Quem só
    # informa `role` — linha anterior à migração 012, teste, token antigo —
    # ganha `roles = [role]`.
    role: UserRole = UserRole.CHECKER
    roles: List[UserRole] = Field(default_factory=list)
    is_active: bool = True
    # Vê o dashboard de indicadores — o valor EFETIVO (padrão do cargo ou o checkbox da gestão), preenchido por
    # `com_dashboard` onde a resposta sai para o front. None = não calculado.
    ver_dashboard: Optional[bool] = None
    clinic_id: Optional[str] = None  # Obrigatório quando um dos cargos é SENDER; NULL nos demais casos
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @field_validator("roles", mode="before")
    @classmethod
    def _descartar_cargos_extintos(cls, valor):
        # Cargo que saiu do código mas pode continuar gravado em `users.roles`
        # (varchar[]). Sem isto o usuário inteiro deixa de ser lido do banco: o
        # login e a lista de usuários quebram para ele. A Filial era sempre
        # SENDER + FILIAL, então o usuário continua Enviador da mesma clínica.
        if isinstance(valor, (list, tuple)):
            return [p for p in valor if str(getattr(p, "value", p)) not in CARGOS_EXTINTOS]
        return valor

    @model_validator(mode="after")
    def _alinhar_papeis(self) -> "User":
        self.roles = normalizar_papeis(self.roles or [self.role])
        self.role = self.roles[0]
        return self

    def tem_papel(self, *papeis: UserRole) -> bool:
        """Tem pelo menos um dos cargos, em qualquer posição da lista."""
        return any(p in self.roles for p in papeis)

    class Config:
        json_schema_extra = {
            "example": {
                "email": "usuario@grupobrmed.com.br",
                "name": "João Silva",
                "role": "CHECKER",
                "roles": ["CHECKER", "CURATOR"],
                "is_active": True
            }
        }


def pode_ver_dashboard(user: "User", definido: Optional[bool] = None) -> bool:
    """Dashboard de indicadores (STC-1333, 17/12/2026): só o Administrador e o Gestor. O Administrador sempre vê;
    o Auditor (STC-1374) vê como o Administrador; o Gestor vê por padrão, e o checkbox "Ver o dashboard" da gestão de usuários (`definido`) pode tirar. Os outros
    cargos não veem — o cargo Visualizador saiu. Espelho de `canViewDashboard` em front-end/hooks/usePermissions.ts."""
    if user.tem_papel(UserRole.ADMIN, UserRole.AUDITOR):
        return True
    if user.tem_papel(UserRole.MANAGER):
        return True if definido is None else definido
    return False


def somente_leitura(user: "User") -> bool:
    """Auditor (STC-1374): vê tudo o que o ADMIN vê e não altera nada.

    Vale enquanto o Auditor for o único cargo; somado a outro, o outro cargo
    continua podendo o que pode. Quem barra a escrita é `get_current_user` em
    core/auth.py; quem libera a leitura é `_exigir_papel`. Espelho de
    `somenteLeitura` em front-end/hooks/usePermissions.ts."""
    return bool(user.roles) and all(p == UserRole.AUDITOR for p in user.roles)


def com_dashboard(user: "User", definido: Optional[bool]) -> "User":
    """O usuário com `ver_dashboard` efetivo, para a resposta que vai ao front."""
    return user.model_copy(update={"ver_dashboard": pode_ver_dashboard(user, definido)})


class UserCreate(BaseModel):
    """Schema para criação de usuário.

    `roles` é uma lista com UM cargo (STC-1333); `role` sozinho continua
    aceito. Com os dois, vale `roles`. Mais de um cargo é recusado na rota.
    """
    email: EmailStr
    name: str
    role: Optional[UserRole] = None
    roles: Optional[List[UserRole]] = None
    clinic_id: Optional[str] = None  # Obrigatório quando um dos cargos é SENDER
    # Checkbox "Ver o dashboard" do Gestor. None = padrão (vê). Só o ADMIN muda; nos outros cargos é ignorado.
    ver_dashboard: Optional[bool] = None
    # E-mail de fora da BR MED com cargo interno (ex.: visita de cliente): a tela pede confirmação explícita.
    confirmar_acesso_interno: bool = False

    def papeis(self) -> List[UserRole]:
        return normalizar_papeis(self.roles or [self.role or UserRole.CHECKER])

    class Config:
        json_schema_extra = {
            "example": {
                "email": "contato@clinica.com.br",
                "name": "CIDADE - UF - CLÍNICA",
                "roles": ["SENDER"],
                "clinic_id": "id-da-clinica"
            }
        }


class UserUpdate(BaseModel):
    """Schema para atualização de usuário. Cargos: ver `UserCreate`."""
    name: Optional[str] = None
    role: Optional[UserRole] = None
    roles: Optional[List[UserRole]] = None
    is_active: Optional[bool] = None
    clinic_id: Optional[str] = None
    ver_dashboard: Optional[bool] = None  # None = não mexe. Só o ADMIN muda.
    confirmar_acesso_interno: bool = False  # ver `UserCreate`

    def papeis(self) -> Optional[List[UserRole]]:
        """Os cargos pedidos, ou None quando a edição não mexe neles."""
        if self.roles is not None:
            return normalizar_papeis(self.roles)
        if self.role is not None:
            return [self.role]
        return None

    class Config:
        json_schema_extra = {
            "example": {
                "roles": ["CURATOR"],
                "is_active": True
            }
        }


class UserInDB(User):
    """Usuário com informações adicionais do banco"""
    hashed_password: Optional[str] = None  # Para futuro, se implementar senha


class TokenData(BaseModel):
    """Dados decodificados do JWT token"""
    email: EmailStr
    role: UserRole
    name: str
    clinic_id: Optional[str] = None  # NULL para CHECKER/ADMIN
