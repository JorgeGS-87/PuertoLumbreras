"""Colección de usuarios de MongoDB simulada en memoria para los tests (sin tocar la base real).

Cubre solo lo que usan auth_bp.py y auth_utils.py: find (con proyección de exclusión),
find_one, insert_one, update_one ($set) y delete_one, con índices únicos en username y email
(DuplicateKeyError como en la colección real)."""
import copy
from types import SimpleNamespace

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

UNICOS = ('username', 'email')


class ColeccionFalsa:
    def __init__(self):
        self.docs = []

    @staticmethod
    def _coincide(doc, filtro):
        return all(doc.get(k) == v for k, v in (filtro or {}).items())

    @staticmethod
    def _proyectar(doc, proyeccion):
        d = copy.deepcopy(doc)
        for k, v in (proyeccion or {}).items():
            if not v:
                d.pop(k, None)
        return d

    def _duplicado(self, nuevo, excepto=None):
        for d in self.docs:
            if d is excepto:
                continue
            for k in UNICOS:
                if k in nuevo and d.get(k) == nuevo[k]:
                    raise DuplicateKeyError(f'E11000 duplicate key: {k}')

    def find(self, filtro=None, proyeccion=None):
        return [self._proyectar(d, proyeccion) for d in self.docs if self._coincide(d, filtro)]

    def find_one(self, filtro=None, proyeccion=None):
        for d in self.docs:
            if self._coincide(d, filtro):
                return self._proyectar(d, proyeccion)
        return None

    def insert_one(self, doc):
        self._duplicado(doc)
        doc = copy.deepcopy(doc)
        doc.setdefault('_id', ObjectId())
        self.docs.append(doc)
        return SimpleNamespace(inserted_id=doc['_id'])

    def update_one(self, filtro, cambios):
        for d in self.docs:
            if self._coincide(d, filtro):
                nuevos = cambios.get('$set', {})
                self._duplicado(nuevos, excepto=d)
                d.update(copy.deepcopy(nuevos))
                return SimpleNamespace(matched_count=1, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    def delete_one(self, filtro):
        for i, d in enumerate(self.docs):
            if self._coincide(d, filtro):
                del self.docs[i]
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)
