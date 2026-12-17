"""
Endpoints de gerenciamento de usuários (ADMIN e MANAGER).

Cada usuário tem UM cargo (STC-1333, 17/12/2026). A lista `roles` continua no
banco e no modelo, porque há contas gravadas com dois cargos entre 19/10 e
17/12/2026, mas criar e editar gravam exatamente um. MANAGER pode listar
usuários e criar/editar só quem tem CHECKER ou SENDER.
Não ativa nem desativa ninguém (nem pelo DELETE, nem pelo PATCH de
`is_active`) e não mexe em ADMIN, MANAGER, CURATOR, MEDICO ou VIEWER (o Visualizador
do dashboard é atribuído só pelo ADMIN, por decisão de produto).

Clínica: obrigatória quando um dos cargos é SENDER, que é o cargo preso a uma
clínica. Os demais enxergam todas.

O domínio do e-mail sugere o tipo de conta (`DOMINIOS_INTERNOS` = equipe BR
MED), mas não o impõe: e-mail BR MED pode ser cadastrado como clínica, e conta
de fora pode receber cargo interno — por exemplo, a visita de um cliente
interessado. Neste segundo caso o pedido precisa vir com
`confirmar_acesso_interno`: os cargos internos leem documentos de todas as
clínicas, e foi assim, sem ninguém perceber, que quatro contas de clínica
saíram CHECKER + SENDER entre 21/10 e 05/11/2026 (a tela somava cargos e abria
com CHECKER marcado).
"""
import os
from fastapi import APIRouter, HTTPException, status, Depends
from typing import List, Optional
from app.core.auth import require_admin, require_management
from app.core.database import user_db
from app.core import metrics
from app.models.user import (
    User, UserCreate, UserUpdate, UserRole, cargo_que_contem, com_dashboard, normalizar_papeis,
)
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["Usuários"])

# O que o MANAGER pode atribuir.
PAPEIS_DO_GESTOR = frozenset({UserRole.CHECKER, UserRole.SENDER})

# Domínios de e-mail da equipe interna. Fora deles a conta é de clínica e só
# recebe SENDER. Espelho de `DOMINIOS_INTERNOS` em front-end/app/admin/users/page.tsx.
DOMINIOS_INTERNOS = frozenset(
    d.strip().lower().lstrip("@")
    for d in os.getenv("DOMINIOS_INTERNOS", "grupobrmed.com.br").split(",")
    if d.strip()
)


def _gestor_sem_admin(actor: User) -> bool:
    """MANAGER que não é também ADMIN — é a ele que as travas abaixo se aplicam."""
    return actor.tem_papel(UserRole.MANAGER) and not actor.tem_papel(UserRole.ADMIN)


def _recusar_visualizador(papeis: Optional[List[UserRole]]) -> None:
    """O cargo Visualizador saiu (STC-1333): o dashboard é só do Administrador e do Gestor."""
    if papeis and UserRole.VIEWER in papeis:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O cargo Visualizador saiu. O dashboard é do Administrador e do Gestor.",
        )


def _so_admin_muda_dashboard(actor: User, ver_dashboard: Optional[bool]) -> None:
    """Tirar ou devolver o dashboard de um Gestor é decisão do ADMIN (o Visualizador só ele atribuía)."""
    if ver_dashboard is not None and _gestor_sem_admin(actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apenas administradores mudam o acesso ao dashboard",
        )


# Os cargos de conta de clínica: Enviador, ou Filial (envia e decide o que enviou). A Filial é gravada como
# SENDER + FILIAL porque FILIAL não está no enum `userrole` do Postgres e é o SENDER que prende à clínica; para a
# tela e para a regra de cargo único, os dois juntos são UM cargo.
CARGOS_DE_CLINICA = ([UserRole.SENDER], [UserRole.SENDER, UserRole.FILIAL])


def _exigir_um_cargo(papeis: Optional[List[UserRole]]) -> None:
    """Um cargo por usuário (a Filial conta como um). None é a edição que não mexe no cargo."""
    if papeis is not None and len(papeis) != 1 and sorted(papeis) != sorted(CARGOS_DE_CLINICA[1]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cada usuário tem um único cargo. Selecione um.",
        )


def eh_conta_interna(email: str) -> bool:
    return email.rsplit("@", 1)[-1].strip().lower() in DOMINIOS_INTERNOS


def _exigir_cargo_do_tipo_de_conta(
    email: str, papeis: Optional[List[UserRole]], confirmado: bool, autor: User,
) -> None:
    """E-mail de fora da BR MED com cargo interno só com confirmação explícita.
    Vale para o que se grava: renomear ou ativar uma conta antiga sem mexer no
    cargo continua passando."""
    if papeis is None or eh_conta_interna(email) or sorted(papeis) in [sorted(c) for c in CARGOS_DE_CLINICA]:
        return
    if not confirmado:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "E-mail de fora da BR MED com cargo interno precisa de confirmação: "
                "esta conta passará a ver documentos de todas as clínicas."
            ),
        )
    logger.warning(
        "Cargo interno %s concedido a e-mail de fora da BR MED (%s) por %s, com confirmação",
        [p.value for p in papeis], email, autor.email,
    )


def _assert_manager_cannot_touch_admin(actor: User, target_roles: Optional[List[UserRole]]):
    """
    Impede escalada de privilégio: MANAGER só atribui CHECKER e SENDER.

    CURATOR entra nesta lista porque o MANAGER não acessa o catálogo de exames
    — se pudesse atribuir o papel, bastaria criar um usuário para contornar isso.
    Com vários cargos, a checagem é por CADA cargo pedido: senão bastaria
    esconder um ADMIN no meio de [CHECKER, ADMIN].
    """
    if not target_roles or not _gestor_sem_admin(actor):
        return
    if not set(target_roles) <= PAPEIS_DO_GESTOR:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Gestores só podem atribuir as roles CHECKER e SENDER"
        )


def _recusar_cargo_contido(papeis: Optional[List[UserRole]]) -> None:
    """
    Cargo que outro da lista já contém não entra (ver `CARGOS_CONTIDOS`).

    Vale só para o que está sendo gravado. Quem já tem a sobreposição (dois
    gestores com Visualizador, em out/2026) continua com ela até a próxima
    edição — a tela abre com o cargo contido desmarcado, e o salvar o tira.
    """
    for papel in papeis or ():
        dono = cargo_que_contem(papel, papeis)
        if dono is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"O cargo {papel.value} já está incluído em {dono.value}",
            )


def _exigir_enviador_na_filial(papeis: Optional[List[UserRole]]) -> None:
    """
    FILIAL não existe sem SENDER: é ele que prende o usuário a uma clínica e aos
    próprios envios, e FILIAL não está no enum `userrole` do Postgres (ver
    `PRECEDENCIA_PAPEIS`), então sozinho nem seria gravável como papel principal.
    """
    if papeis and UserRole.FILIAL in papeis and UserRole.SENDER not in papeis:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O cargo FILIAL exige o cargo SENDER",
        )


def _validar_clinica(clinic_id: Optional[str]):
    """Clínica obrigatória para quem tem SENDER, e precisa existir."""
    if not clinic_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Usuários com o cargo SENDER precisam de uma clínica. Crie uma clínica primeiro.",
        )
    clinic = user_db.get_clinic_by_id(clinic_id)
    if not clinic:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Clínica com ID {clinic_id} não encontrada",
        )
    return clinic


def _assert_manager_can_edit(actor: User, target_id: str, user_update: UserUpdate) -> None:
    """
    O que o MANAGER pode fazer ao EDITAR um usuário existente.

    `_assert_manager_cannot_touch_admin` olha só o papel que está sendo
    atribuído; faltava olhar quem está sendo editado e o que muda. Sem isto um
    MANAGER rebaixava outro MANAGER (ou um CURATOR) para SENDER e
    desativava ou reativava contas pelo PATCH — contornando o DELETE, que é só
    de ADMIN, e podendo devolver acesso a quem um ADMIN tinha tirado.

    - alvo: só CHECKER e SENDER, os mesmos papéis que ele pode atribuir;
    - `is_active`: não pode mudar. Mandar o valor atual passa, porque o modal de
      edição da tela sempre envia o campo junto com nome e papel.
    """
    target = user_db.get_user_by_id(target_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado")
    # Todos os cargos do alvo, não só o principal: um CHECKER + CURATOR tem
    # principal CHECKER e mesmo assim está fora do alcance do gestor.
    if not set(target.roles) <= PAPEIS_DO_GESTOR:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Gestores só podem alterar usuários CHECKER e SENDER"
        )
    if user_update.is_active is not None and user_update.is_active != target.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apenas administradores podem ativar ou desativar usuários"
        )


@router.get("", response_model=List[User])
async def list_users(
    include_inactive: bool = False,
    admin: User = Depends(require_management)
):
    """
    Lista todos os usuários (ADMIN/MANAGER).

    - **include_inactive**: Se True, inclui usuários inativos
    """
    users = user_db.list_users(include_inactive=include_inactive)
    logger.info(f"Admin {admin.email} listou {len(users)} usuários")
    return users


@router.post("", response_model=User, status_code=status.HTTP_201_CREATED)
async def create_user(
    user_create: UserCreate,
    admin: User = Depends(require_management)
):
    """
    Cria um novo usuário (ADMIN/MANAGER; MANAGER só atribui CHECKER e SENDER).

    - **roles**: lista com um único cargo (`role` sozinho ainda é aceito)
    - E-mail fora de @grupobrmed.com.br com cargo interno: exige `confirmar_acesso_interno`
    - SENDER: clinic_id é OBRIGATÓRIO (clínica existente)
    - Outros cargos: clinic_id é ignorado e fica NULL
    """
    if user_create.roles is None and user_create.role is None:
        # Sem isto o modelo caía no CHECKER, o mesmo padrão que gerou as contas
        # de clínica com leitura global.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Selecione o cargo do usuário.")
    papeis = normalizar_papeis(user_create.roles) if user_create.roles is not None else [user_create.role]
    _assert_manager_cannot_touch_admin(admin, papeis)
    _so_admin_muda_dashboard(admin, user_create.ver_dashboard)
    _exigir_um_cargo(papeis)
    _recusar_visualizador(papeis)
    _exigir_cargo_do_tipo_de_conta(user_create.email, papeis, user_create.confirmar_acesso_interno, admin)
    _recusar_cargo_contido(papeis)
    _exigir_enviador_na_filial(papeis)
    try:
        clinic_id = None
        clinic_name = None

        if UserRole.SENDER in papeis:
            clinic = _validar_clinica(user_create.clinic_id)
            clinic_id, clinic_name = clinic.id, clinic.name
            logger.info(f"Criando usuário SENDER {user_create.email} para clínica {clinic.name} ({clinic_id})")

        user = user_db.create_user(
            email=user_create.email,
            name=user_create.name,
            role=papeis[0],
            roles=papeis,
            clinic_id=clinic_id,
        )
        # O checkbox só existe para o Gestor; para os outros cargos não se grava nada.
        ver = user_create.ver_dashboard if UserRole.MANAGER in papeis else None
        if ver is not None:
            user_db.definir_dashboard(user.id, ver, autor=admin.email)
        user = com_dashboard(user, ver)
        logger.info(
            f"Admin {admin.email} criou usuário {user.email} com cargos "
            f"{[p.value for p in user.roles]} (clinic_id: {clinic_id})"
        )
        metrics.USUARIOS_CRIADOS.add(
            1,
            {
                "role": user.role.value,
                "clinica_id": clinic_id or "sem_clinica",
                "clinica_nome": clinic_name or "sem_clinica",
            },
        )
        return user

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.get("/{user_id}", response_model=User)
async def get_user(
    user_id: str,
    admin: User = Depends(require_management)
):
    """
    Busca um usuário por ID (ADMIN/MANAGER).
    """
    user = user_db.get_user_by_id(user_id)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuário não encontrado"
        )

    return user


@router.patch("/{user_id}", response_model=User)
async def update_user(
    user_id: str,
    user_update: UserUpdate,
    admin: User = Depends(require_management)
):
    """
    Atualiza um usuário existente (ADMIN/MANAGER; MANAGER não pode alterar ADMIN).

    Pode atualizar:
    - **name**: Nome do usuário
    - **roles**: lista com um único cargo (`role` sozinho ainda é aceito)
    - **is_active**: Status ativo/inativo
    - **clinic_id**: Clínica associada (obrigatória enquanto houver SENDER)

    Tirar o SENDER de alguém tira também a clínica. Fora disso a clínica fica
    como está: o envio usa a clínica do próprio usuário, e há ADMIN que envia
    por uma.
    """
    papeis = user_update.papeis()
    _assert_manager_cannot_touch_admin(admin, papeis)
    if _gestor_sem_admin(admin):
        _assert_manager_can_edit(admin, user_id, user_update)
    _so_admin_muda_dashboard(admin, user_update.ver_dashboard)
    _exigir_um_cargo(papeis)
    _recusar_visualizador(papeis)
    _recusar_cargo_contido(papeis)
    _exigir_enviador_na_filial(papeis)

    alvo = user_db.get_user_by_id(user_id)
    if alvo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Usuário não encontrado")
    _exigir_cargo_do_tipo_de_conta(alvo.email, papeis, user_update.confirmar_acesso_interno, admin)

    papeis_finais = papeis if papeis is not None else alvo.roles
    clinic_id = user_update.clinic_id
    limpar_clinica = False
    if UserRole.SENDER in papeis_finais:
        clinic_id = _validar_clinica(clinic_id or alvo.clinic_id).id
    elif alvo.tem_papel(UserRole.SENDER):
        # Deixou de ser SENDER: a clínica era dele por causa desse cargo.
        clinic_id, limpar_clinica = None, True
    else:
        clinic_id = None  # não muda a clínica de quem nunca foi SENDER

    try:
        user = user_db.update_user(
            user_id=user_id,
            name=user_update.name,
            roles=papeis,
            is_active=user_update.is_active,
            clinic_id=clinic_id,
            limpar_clinica=limpar_clinica,
        )
        # O checkbox só existe para o Gestor; para os outros cargos não se grava nada.
        if user_update.ver_dashboard is not None and user.tem_papel(UserRole.MANAGER):
            user_db.definir_dashboard(user_id, user_update.ver_dashboard, autor=admin.email)
        user = com_dashboard(user, user_db.acesso_dashboard(user_id))
        logger.info(f"Admin {admin.email} atualizou usuário {user.email}")
        return user

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: str,
    admin: User = Depends(require_admin)
):
    """
    Desativa um usuário (soft delete, apenas ADMIN).
    O usuário não é removido do banco, apenas marcado como inativo.
    """
    # Não permitir admin desativar a si mesmo
    if user_id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Você não pode desativar sua própria conta"
        )

    # Lido antes da desativação: criar e atualizar registram o e-mail, só o
    # DELETE registrava o id cru — justamente a ação que bloqueia alguém.
    alvo = user_db.get_user_by_id(user_id)

    try:
        user_db.delete_user(user_id)
        logger.info(
            f"Admin {admin.email} desativou usuário "
            f"{alvo.email if alvo else user_id}"
        )
        return None

    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )


@router.get("/email/{email}", response_model=User)
async def get_user_by_email(
    email: str,
    admin: User = Depends(require_management)
):
    """
    Busca um usuário por email (ADMIN/MANAGER).
    """
    user = user_db.get_user_by_email(email)

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuário não encontrado"
        )

    return user
