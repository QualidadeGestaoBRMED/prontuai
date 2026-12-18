"""Banco e usuário falsos para chamar o PATCH de documentos (`app.api.v1.documents.update_document`) direto.

Usados por `test_aprovacao_preserva_payload.py` e `test_encaminhar_analise_medica.py`. Importar com
`--noconftest`: o conftest importa main.py, que exige DATABASE_URL.
"""
import importlib
import sys
import types

from app.models.user import User


def usuario(uid, *papeis, clinic="c1"):
    return User(id=uid, email=f"{uid}@grupobrmed.com.br", name=uid, roles=list(papeis), clinic_id=clinic)


class BancoFalso:
    def __init__(self, documentos=()):
        self.documentos = {d.id: d for d in documentos}

    def get_document_by_id(self, doc_id):
        return self.documentos.get(doc_id)

    def get_clinic_by_id(self, cid):
        return types.SimpleNamespace(id=cid, name=cid)

    def get_document_feedback(self, doc_id):
        return None

    def get_user_by_id(self, uid):
        return None

    def create_audit_log(self, *_a, **_k):
        return None


def carregar(monkeypatch, nome_modulo, banco=None):
    """Importa o módulo com um `app.core.database` falso: o real exige DATABASE_URL."""
    banco = banco or BancoFalso()
    falso = types.ModuleType("app.core.database")
    falso.user_db = banco
    monkeypatch.setitem(sys.modules, "app.core.database", falso)
    for nome in ("app.core.auth", nome_modulo):
        sys.modules.pop(nome, None)
    return importlib.import_module(nome_modulo)


class BancoDoPatch(BancoFalso):
    def __init__(self, doc):
        super().__init__([doc])
        self.gravado = None

    def update_document(self, **kwargs):
        self.gravado = kwargs
        return self.documentos[kwargs["document_id"]]


def documento_do_patch(**campos):
    return types.SimpleNamespace(
        **{
            "id": "doc1", "uploaded_by_user_id": "clinica", "reviewed_by": None,
            "validation_status": "pending", "result_payload": {}, "clinic_id": "c1",
            "clinic_name": "Clínica 1", **campos,
        }
    )
