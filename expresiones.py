"""
expresiones.py
Intérprete propio de expresiones tipo QGIS para /tabla (selección y filtro).

No ejecuta código: el texto se trocea (tokens), se analiza con un analizador
descendente recursivo a un árbol de nodos y ese árbol se evalúa sobre las
columnas de un DataFrame (vectorizado con pandas). Nada de eval, exec, SQL ni
DataFrame.query. Todo lo que no está en la gramática es un error con posición.

Gramática (subconjunto de QGIS):
    "campo" o campo, 'texto' ('' dentro = comilla), números, NULL, TRUE, FALSE
    = != <> < <= > >=   [NOT] LIKE / ILIKE 'patrón' (% y _)   [NOT] IN (lit, …)
    IS [NOT] NULL   AND  OR  NOT   ( )   + - * /   || (unir textos)
    funciones: lower(x) upper(x) length(x) abs(x) round(x[, n]) coalesce(a, b, …)
    variables: $id (fid del objeto), $length y $area (metros, en EPSG:25830)

Lógica de tres valores como SQL/QGIS: comparar con NULL da NULL, y al final
NULL cuenta como falso.
"""
import re

import numpy as np
import pandas as pd

MAX_LONGITUD = 500
MAX_PROFUNDIDAD = 20
MAX_LISTA = 200
SRC_METRICO = 'EPSG:25830'


class ErrorExpresion(ValueError):
    def __init__(self, mensaje, pos=None):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.pos = pos

    def como_dict(self):
        return {'error': self.mensaje, 'posicion': self.pos}


# ── Tokens ───────────────────────────────────────────────────────────────────

_PALABRAS = {'AND', 'OR', 'NOT', 'LIKE', 'ILIKE', 'IN', 'IS', 'NULL', 'TRUE', 'FALSE'}
_FUNCIONES = {'lower': (1, 1), 'upper': (1, 1), 'length': (1, 1), 'abs': (1, 1),
              'round': (1, 2), 'coalesce': (1, 20)}
_VARIABLES = {'$id', '$length', '$area'}
_RE_NUMERO = re.compile(r'\d+(?:\.\d+)?(?:[eE][+-]?\d+)?')
_RE_IDENT = re.compile(r'[^\W\d]\w*', re.UNICODE)
_OPERADORES = ['<=', '>=', '<>', '!=', '||', '=', '<', '>', '+', '-', '*', '/', '(', ')', ',']


def _tokens(texto):
    out, i, n = [], 0, len(texto)
    while i < n:
        c = texto[i]
        if c.isspace():
            i += 1
            continue
        if c == "'":
            j, partes = i + 1, []
            while True:
                if j >= n:
                    raise ErrorExpresion('Texto sin cerrar: falta una comilla simple', i)
                if texto[j] == "'":
                    if j + 1 < n and texto[j + 1] == "'":
                        partes.append("'")
                        j += 2
                        continue
                    break
                partes.append(texto[j])
                j += 1
            out.append(('texto', ''.join(partes), i))
            i = j + 1
            continue
        if c == '"':
            j = texto.find('"', i + 1)
            if j < 0:
                raise ErrorExpresion('Nombre de campo sin cerrar: falta una comilla doble', i)
            nombre = texto[i + 1:j]
            if not nombre:
                raise ErrorExpresion('Nombre de campo vacío', i)
            out.append(('campo', nombre, i))
            i = j + 1
            continue
        if c == '$':
            m = _RE_IDENT.match(texto, i + 1)
            nombre = '$' + (m.group(0).lower() if m else '')
            if nombre not in _VARIABLES:
                raise ErrorExpresion(f'Variable desconocida «{nombre}» (se admiten $id, $length y $area)', i)
            out.append(('variable', nombre, i))
            i = m.end()
            continue
        m = _RE_NUMERO.match(texto, i)
        if m:
            v = m.group(0)
            out.append(('numero', float(v) if any(x in v for x in '.eE') else int(v), i))
            i = m.end()
            continue
        m = _RE_IDENT.match(texto, i)
        if m:
            palabra = m.group(0)
            if palabra.upper() in _PALABRAS:
                out.append(('palabra', palabra.upper(), i))
            else:
                out.append(('ident', palabra, i))
            i = m.end()
            continue
        for op in _OPERADORES:
            if texto.startswith(op, i):
                out.append(('op', op, i))
                i += len(op)
                break
        else:
            raise ErrorExpresion(f'Carácter no permitido «{c}»', i)
    out.append(('fin', None, n))
    return out


# ── Análisis (árbol de tuplas) ───────────────────────────────────────────────

class _Analizador:
    def __init__(self, texto):
        self.t = _tokens(texto)
        self.i = 0
        self.prof = 0

    def ver(self):
        return self.t[self.i]

    def tomar(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def es(self, tipo, valor=None):
        tok = self.t[self.i]
        return tok[0] == tipo and (valor is None or tok[1] == valor)

    def esperar(self, tipo, valor, mensaje):
        if not self.es(tipo, valor):
            raise ErrorExpresion(mensaje, self.ver()[2])
        return self.tomar()

    def entrar(self):
        self.prof += 1
        if self.prof > MAX_PROFUNDIDAD:
            raise ErrorExpresion(f'Expresión demasiado anidada (máximo {MAX_PROFUNDIDAD} niveles)', self.ver()[2])

    def salir(self):
        self.prof -= 1

    def analizar(self):
        if self.es('fin'):
            raise ErrorExpresion('Escribe una expresión', 0)
        nodo = self.o()
        if not self.es('fin'):
            tok = self.ver()
            raise ErrorExpresion(f'Sobra «{tok[1]}»: ¿falta AND u OR?', tok[2])
        return nodo

    def o(self):
        self.entrar()
        nodo = self.y()
        while self.es('palabra', 'OR'):
            self.tomar()
            nodo = ('or', nodo, self.y())
        self.salir()
        return nodo

    def y(self):
        nodo = self.no()
        while self.es('palabra', 'AND'):
            self.tomar()
            nodo = ('and', nodo, self.no())
        return nodo

    def no(self):
        if self.es('palabra', 'NOT'):
            self.tomar()
            self.entrar()
            nodo = ('not', self.no())
            self.salir()
            return nodo
        return self.comparacion()

    def comparacion(self):
        izq = self.suma()
        tok = self.ver()
        if tok[0] == 'op' and tok[1] in ('=', '!=', '<>', '<', '<=', '>', '>='):
            self.tomar()
            op = '!=' if tok[1] == '<>' else tok[1]
            return ('cmp', op, izq, self.suma())
        negar = False
        if self.es('palabra', 'NOT'):
            sig = self.t[self.i + 1]
            if sig[0] == 'palabra' and sig[1] in ('LIKE', 'ILIKE', 'IN'):
                self.tomar()
                negar = True
        if self.es('palabra', 'LIKE') or self.es('palabra', 'ILIKE'):
            op = self.tomar()[1]
            pat = self.ver()
            if pat[0] != 'texto':
                raise ErrorExpresion(f'{op} necesita un patrón entre comillas simples', pat[2])
            self.tomar()
            nodo = ('like', izq, pat[1], op == 'ILIKE')
            return ('not', nodo) if negar else nodo
        if self.es('palabra', 'IN'):
            self.tomar()
            self.esperar('op', '(', 'IN necesita una lista entre paréntesis', )
            valores = []
            while True:
                valores.append(self.literal('IN solo admite valores fijos (números o textos)'))
                if len(valores) > MAX_LISTA:
                    raise ErrorExpresion(f'Lista demasiado larga (máximo {MAX_LISTA})', self.ver()[2])
                if self.es('op', ','):
                    self.tomar()
                    continue
                self.esperar('op', ')', 'Falta cerrar el paréntesis de IN')
                break
            nodo = ('in', izq, valores)
            return ('not', nodo) if negar else nodo
        if self.es('palabra', 'IS'):
            self.tomar()
            no = False
            if self.es('palabra', 'NOT'):
                self.tomar()
                no = True
            self.esperar('palabra', 'NULL', 'Tras IS va NULL o NOT NULL')
            return ('isnull', izq, no)
        return izq

    def literal(self, mensaje):
        neg = False
        if self.es('op', '-'):
            self.tomar()
            neg = True
        tok = self.ver()
        if tok[0] == 'numero':
            self.tomar()
            return -tok[1] if neg else tok[1]
        if tok[0] == 'texto' and not neg:
            self.tomar()
            return tok[1]
        if tok[0] == 'palabra' and tok[1] == 'NULL' and not neg:
            self.tomar()
            return None
        raise ErrorExpresion(mensaje, tok[2])

    def suma(self):
        nodo = self.producto()
        while self.es('op', '+') or self.es('op', '-') or self.es('op', '||'):
            op = self.tomar()[1]
            nodo = ('arit', op, nodo, self.producto())
        return nodo

    def producto(self):
        nodo = self.unario()
        while self.es('op', '*') or self.es('op', '/'):
            op = self.tomar()[1]
            nodo = ('arit', op, nodo, self.unario())
        return nodo

    def unario(self):
        if self.es('op', '-'):
            self.tomar()
            self.entrar()
            nodo = ('neg', self.unario())
            self.salir()
            return nodo
        return self.primario()

    def primario(self):
        tok = self.tomar()
        tipo, valor, pos = tok
        if tipo == 'numero' or tipo == 'texto':
            return ('lit', valor)
        if tipo == 'palabra' and valor in ('NULL', 'TRUE', 'FALSE'):
            return ('lit', {'NULL': None, 'TRUE': True, 'FALSE': False}[valor])
        if tipo == 'campo':
            return ('campo', valor, pos)
        if tipo == 'variable':
            return ('var', valor)
        if tipo == 'ident':
            if self.es('op', '('):
                nombre = valor.lower()
                if nombre not in _FUNCIONES:
                    raise ErrorExpresion(f'Función desconocida «{valor}»', pos)
                self.tomar()
                args = []
                if not self.es('op', ')'):
                    while True:
                        args.append(self.o())
                        if self.es('op', ','):
                            self.tomar()
                            continue
                        break
                self.esperar('op', ')', f'Falta cerrar el paréntesis de {nombre}()')
                minimo, maximo = _FUNCIONES[nombre]
                if not (minimo <= len(args) <= maximo):
                    raise ErrorExpresion(f'{nombre}() admite {minimo}' + (f' a {maximo}' if maximo != minimo else '') + ' argumento(s)', pos)
                return ('func', nombre, args)
            return ('campo', valor, pos)          # campo sin comillas, como en QGIS
        if tipo == 'op' and valor == '(':
            self.entrar()
            nodo = self.o()
            self.salir()
            self.esperar('op', ')', 'Falta cerrar un paréntesis')
            return nodo
        if tipo == 'fin':
            raise ErrorExpresion('La expresión está incompleta', pos)
        raise ErrorExpresion(f'No se esperaba «{valor}»', pos)


def analizar(texto):
    """Devuelve el árbol de la expresión o lanza ErrorExpresion."""
    if not isinstance(texto, str):
        raise ErrorExpresion('La expresión debe ser un texto')
    if len(texto) > MAX_LONGITUD:
        raise ErrorExpresion(f'Expresión demasiado larga (máximo {MAX_LONGITUD} caracteres)')
    return _Analizador(texto).analizar()


def campos_usados(arbol):
    """Nombres de campo que aparecen en el árbol (para comprobarlos)."""
    out = []
    def visitar(n):
        if isinstance(n, tuple):
            if n[0] == 'campo':
                out.append((n[1], n[2]))
                return
            for x in n[1:]:
                if isinstance(x, (tuple, list)):
                    for y in (x if isinstance(x, list) else [x]):
                        visitar(y)
    visitar(arbol)
    return out


# ── Evaluación ───────────────────────────────────────────────────────────────

class _Evaluador:
    def __init__(self, gdf, col_id='fid'):
        self.gdf = gdf
        self.indice = gdf.index
        self.col_id = col_id
        self._metrico = None
        self.columnas = [c for c in gdf.columns if c != 'geometry']

    def serie(self, valor):
        if isinstance(valor, pd.Series):
            return valor
        return pd.Series([valor] * len(self.indice), index=self.indice, dtype=object)

    def metrico(self):
        if self._metrico is None:
            self._metrico = self.gdf.geometry.to_crs(SRC_METRICO)
        return self._metrico

    def columna(self, nombre, pos):
        if nombre in self.columnas:
            return self.gdf[nombre]
        parecidas = [c for c in self.columnas if c.lower() == nombre.lower()]
        if len(parecidas) == 1:
            return self.gdf[parecidas[0]]
        raise ErrorExpresion(f'Campo desconocido «{nombre}»', pos)

    def ev(self, n):
        tipo = n[0]
        if tipo == 'lit':
            return n[1]
        if tipo == 'campo':
            return self.columna(n[1], n[2])
        if tipo == 'var':
            if n[1] == '$id':
                return self.gdf[self.col_id]
            if n[1] == '$length':
                return self.metrico().length
            return self.metrico().area
        if tipo == 'neg':
            return -_numero(self.ev(n[1]))
        if tipo == 'arit':
            return self.arit(n[1], self.ev(n[2]), self.ev(n[3]))
        if tipo == 'cmp':
            return self.cmp(n[1], self.ev(n[2]), self.ev(n[3]))
        if tipo == 'and':
            return self.logico(n[1]) & self.logico(n[2])
        if tipo == 'or':
            return self.logico(n[1]) | self.logico(n[2])
        if tipo == 'not':
            return ~self.logico(n[1])
        if tipo == 'isnull':
            nulo = _es_nulo(self.serie(self.ev(n[1])))
            return _booleano(~nulo if n[2] else nulo)
        if tipo == 'like':
            return self.like(self.ev(n[1]), n[2], n[3])
        if tipo == 'in':
            return self.en(self.ev(n[1]), n[2])
        if tipo == 'func':
            return self.func(n[1], [self.ev(a) for a in n[2]])
        raise ErrorExpresion('Expresión no válida')

    def logico(self, n):
        v = self.ev(n)
        if isinstance(v, pd.Series) and str(v.dtype) == 'boolean':
            return v
        if isinstance(v, bool) or v is None:
            return pd.Series([v] * len(self.indice), index=self.indice, dtype='boolean')
        raise ErrorExpresion('Se esperaba una condición (por ejemplo "campo" = valor)')

    def arit(self, op, a, b):
        if op == '||':
            sa, sb = self.serie(a), self.serie(b)
            nulo = _es_nulo(sa) | _es_nulo(sb)
            r = _texto(sa) + _texto(sb)
            return r.where(~nulo, None)
        na, nb = _numero(a), _numero(b)
        if op == '+':
            return na + nb
        if op == '-':
            return na - nb
        if op == '*':
            return na * nb
        with np.errstate(divide='ignore', invalid='ignore'):
            r = na / nb
        if isinstance(r, pd.Series):
            return r.replace([np.inf, -np.inf], np.nan)
        return r

    def cmp(self, op, a, b):
        sa, sb = self.serie(a), self.serie(b)
        nulo = _es_nulo(sa) | _es_nulo(sb)
        if _parece_numero(a) or _parece_numero(b):
            xa, xb = pd.to_numeric(sa, errors='coerce'), pd.to_numeric(sb, errors='coerce')
            nulo = nulo | xa.isna() | xb.isna()
        else:
            xa, xb = _texto(sa), _texto(sb)
        r = {'=': lambda: xa == xb, '!=': lambda: xa != xb, '<': lambda: xa < xb,
             '<=': lambda: xa <= xb, '>': lambda: xa > xb, '>=': lambda: xa >= xb}[op]()
        return _booleano(r, nulo)

    def like(self, a, patron, sin_mayus):
        s = self.serie(a)
        regex = ''.join('.*' if c == '%' else '.' if c == '_' else re.escape(c) for c in patron)
        r = _texto(s).str.fullmatch(regex, case=not sin_mayus, flags=re.DOTALL)
        return _booleano(r.fillna(False).astype(bool), _es_nulo(s))

    def en(self, a, valores):
        s = self.serie(a)
        nulo = _es_nulo(s)
        numericos = [v for v in valores if isinstance(v, (int, float)) and not isinstance(v, bool)]
        textos = {str(v) for v in valores if isinstance(v, str)}
        r = pd.Series(False, index=self.indice)
        if numericos:
            r = r | pd.to_numeric(s, errors='coerce').isin(numericos)
        if textos:
            r = r | _texto(s).isin(textos)
        return _booleano(r, nulo)

    def func(self, nombre, args):
        if nombre in ('lower', 'upper'):
            s = self.serie(args[0])
            t = _texto(s)
            return (t.str.lower() if nombre == 'lower' else t.str.upper()).where(~_es_nulo(s), None)
        if nombre == 'length':
            s = self.serie(args[0])
            return _texto(s).str.len().where(~_es_nulo(s), np.nan).astype(float)
        if nombre == 'abs':
            return abs(_numero(args[0]))
        if nombre == 'round':
            n = 0 if len(args) == 1 else args[1]
            if not isinstance(n, int) or isinstance(n, bool) or not (0 <= n <= 10):
                raise ErrorExpresion('round(x, n): n debe ser un entero entre 0 y 10')
            return _numero(args[0]).round(n) if isinstance(args[0], pd.Series) else round(_numero(args[0]), n)
        # coalesce
        r = self.serie(args[0]).copy()
        for a in args[1:]:
            r = r.where(~_es_nulo(r), self.serie(a))
        return r


def _es_nulo(s):
    nulo = s.isna()
    if s.dtype == object:
        nulo = nulo | s.map(lambda v: isinstance(v, str) and v.strip().lower() in ('', 'none', 'nan', 'null'))
    return nulo.astype(bool)


def _texto(s):
    def a_texto(v):
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v)
    return s.map(a_texto)


def _parece_numero(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    return isinstance(v, pd.Series) and pd.api.types.is_numeric_dtype(v.dtype) and not pd.api.types.is_bool_dtype(v.dtype)


def _numero(v):
    if isinstance(v, pd.Series):
        return pd.to_numeric(v, errors='coerce').astype(float)
    if v is None:
        return np.nan
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return np.nan


def _booleano(r, nulo=None):
    r = pd.Series(r).astype('boolean')
    if nulo is not None:
        r = r.mask(nulo.reindex(r.index).fillna(True).astype(bool), pd.NA)
    return r


def evaluar(texto, gdf, col_id='fid'):
    """Máscara booleana (pandas Series de bool, NULL → False) de los objetos de
    gdf que cumplen la expresión. Lanza ErrorExpresion si no es válida."""
    arbol = analizar(texto)
    ev = _Evaluador(gdf, col_id)
    for nombre, pos in campos_usados(arbol):
        ev.columna(nombre, pos)                 # campo inexistente → error antes de evaluar
    try:
        r = ev.logico(arbol)
    except ErrorExpresion:
        raise
    except Exception:
        raise ErrorExpresion('No se pudo evaluar la expresión con estos datos')
    return r.fillna(False).astype(bool)


def calcular(texto, gdf, col_id='fid'):
    """Valor de la expresión para cada objeto (calculadora de campos): Series de
    objetos Python (None para NULL; las condiciones dan True/False/None)."""
    arbol = analizar(texto)
    ev = _Evaluador(gdf, col_id)
    for nombre, pos in campos_usados(arbol):
        ev.columna(nombre, pos)
    try:
        r = ev.serie(ev.ev(arbol))
    except ErrorExpresion:
        raise
    except Exception:
        raise ErrorExpresion('No se pudo evaluar la expresión con estos datos')
    if str(r.dtype) == 'boolean':
        return pd.Series([None if v is pd.NA else bool(v) for v in r], index=r.index, dtype=object)
    nulo = _es_nulo(r)
    return pd.Series([None if n else (v.item() if hasattr(v, 'item') else v) for v, n in zip(r, nulo)],
                     index=r.index, dtype=object)
