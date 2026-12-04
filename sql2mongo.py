"""
 SINTAXIS SOPORTADA:

   SELECT [DISTINCT] columnas | * | agregados [AS alias]
   FROM coleccion
   [WHERE condicion]            =, !=, >, >=, <, <=, LIKE, IN, NOT IN,
                                BETWEEN..AND, IS NULL, IS NOT NULL,
                                AND, OR, NOT, parentesis
   [GROUP BY col1, col2, ...]
   [HAVING condicion]           sobre agregados o sus alias
   [ORDER BY col [ASC|DESC], ...]
   [LIMIT n [OFFSET m]] ;
   
   

 Agregados: COUNT(*), COUNT(col), SUM(col), AVG(col), MIN(col), MAX(col)

 EJEMPLOS:
   SELECT name, age FROM users WHERE age > 18;
   SELECT DISTINCT city FROM users;
   SELECT name AS nombre FROM users WHERE name LIKE "Mar%" ORDER BY age DESC;      
   SELECT city, COUNT(*) AS total, AVG(age) FROM users
       GROUP BY city HAVING total >= 2 ORDER BY total DESC;
   SELECT * FROM users WHERE age BETWEEN 18 AND 30 AND phone IS NOT NULL;

 SALIDA: pipeline de agregacion de MongoDB listo para
         db.<coleccion>.aggregate([...]).
         Con --run datos.json ejecuta el pipeline sobre un JSON local.
----------------------------------------------------------------------------------------
USO:
    python sql2mongo.py "SELECT ... ;"              consulta directa
    python sql2mongo.py consultas.sql               archivo de consultas
    python sql2mongo.py consultas.sql --run datos.json
    python sql2mongo.py consultas.sql --tokens      muestra analisis lexico
    python sql2mongo.py consultas.sql --tree        muestra arbol sintactico
    python sql2mongo.py                             modo interactivo (REPL)
"""

import sys
import json
import re
from lark import Lark, Transformer, v_args, Tree, Token, UnexpectedInput, UnexpectedToken, UnexpectedCharacters


# 1) ANALISIS LEXICO + SINTACTICO (gramatica LALR)

GRAMMAR = r"""
    start: query+

    query: "SELECT"i [DISTINCT] select_list "FROM"i NAME \
           [where_clause] [group_clause] [having_clause] \
           [order_clause] [limit_clause] ";"

    DISTINCT: "DISTINCT"i

    // ---------------- SELECT ----------------
    select_list: STAR                        -> select_all
               | select_item ("," select_item)*
    STAR: "*"
    ?select_item: aggregate ["AS"i NAME]     -> agg_item
                | NAME ["AS"i NAME]          -> col_item
    aggregate: AGG_FUNC "(" (STAR | NAME) ")"
    AGG_FUNC.2: "COUNT"i | "SUM"i | "AVG"i | "MIN"i | "MAX"i

    // ---------------- WHERE / HAVING ----------------
    where_clause: "WHERE"i condition
    having_clause: "HAVING"i condition

    ?condition: or_cond
    ?or_cond: and_cond
            | or_cond "OR"i and_cond         -> cond_or
    ?and_cond: not_cond
             | and_cond "AND"i not_cond      -> cond_and
    ?not_cond: predicate
             | "NOT"i not_cond               -> cond_not
             | "(" condition ")"

    ?predicate: operand "="  value           -> p_eq
              | operand "!=" value           -> p_ne
              | operand ">"  value           -> p_gt
              | operand ">=" value           -> p_ge
              | operand "<"  value           -> p_lt
              | operand "<=" value           -> p_le
              | operand "LIKE"i STRING       -> p_like
              | operand "IN"i "[" value ("," value)* "]"          -> p_in
              | operand "NOT"i "IN"i "[" value ("," value)* "]"   -> p_nin
              | operand "BETWEEN"i value "AND"i value             -> p_between
              | operand "IS"i "NULL"i        -> p_isnull
              | operand "IS"i "NOT"i "NULL"i -> p_isnotnull
    ?operand: NAME                           -> op_field
            | aggregate                      -> op_agg

    // ---------------- GROUP / ORDER / LIMIT ----------------
    group_clause: "GROUP"i "BY"i NAME ("," NAME)*
    order_clause: "ORDER"i "BY"i order_item ("," order_item)*
    order_item: NAME [DIRECTION]
    DIRECTION.2: "ASC"i | "DESC"i
    limit_clause: "LIMIT"i INT ["OFFSET"i INT]

    // ---------------- Valores ----------------
    ?value: NUMBER                           -> v_number
          | STRING                           -> v_string
          | "true"i                          -> v_true
          | "false"i                         -> v_false
          | "NULL"i                          -> v_null

    // ---------------- Terminales ----------------
    NAME: /[a-zA-Z_][a-zA-Z0-9_.]*/
    NUMBER: /-?\d+(\.\d+)?/
    INT: /\d+/
    STRING: /"[^"]*"/
    COMMENT: /--[^\n]*/ 

    %import common.WS
    %ignore WS
    %ignore COMMENT
"""

parser = Lark(GRAMMAR, parser="lalr", lexer="contextual",
              maybe_placeholders=True)
# Lexer independiente solo para la opcion --tokens (demostracion didactica)
lexer_only = Lark(GRAMMAR, parser="lalr", lexer="basic",
                  maybe_placeholders=True)


class CompileError(Exception):
    """Error semantico detectado durante la compilacion."""



# 2) REGLAS SEMANTICAS: transformar el arbol sintactico en pipeline Mongo

AGG_SENTINEL = "\x00AGG\x00"   # marcador interno para agregados en HAVING


def canonical_agg_name(func, field):
    """Nombre de salida por defecto para un agregado: avg_age, count_total."""
    return f"{func.lower()}_{field if field != '*' else 'total'}"


@v_args(inline=True)
class MongoCompiler(Transformer):
    """Cada metodo es la regla semantica asociada a una produccion."""

    # ------------------ valores literales ------------------
    def v_number(self, tok):
        t = str(tok)
        return float(t) if "." in t else int(t)
    def v_string(self, tok): return str(tok)[1:-1]
    def v_true(self): return True
    def v_false(self): return False
    def v_null(self): return None

    # ------------------ operandos de predicado ------------------
    def op_field(self, tok): return str(tok)
    def op_agg(self, agg):
        _, func, field = agg
        return f"{AGG_SENTINEL}{func}|{field}"

    # ------------------ predicados -> operadores Mongo ------------------
    def p_eq(self, f, v): return {f: v}
    def p_ne(self, f, v): return {f: {"$ne": v}}
    def p_gt(self, f, v): return {f: {"$gt": v}}
    def p_ge(self, f, v): return {f: {"$gte": v}}
    def p_lt(self, f, v): return {f: {"$lt": v}}
    def p_le(self, f, v): return {f: {"$lte": v}}
    def p_between(self, f, a, b): return {f: {"$gte": a, "$lte": b}}
    def p_isnull(self, f): return {f: None}
    def p_isnotnull(self, f): return {f: {"$ne": None}}
    def p_in(self, f, *vals): return {f: {"$in": list(vals)}}
    def p_nin(self, f, *vals): return {f: {"$nin": list(vals)}}

    def p_like(self, f, pattern):
        """LIKE "Mar%"  ->  {"$regex": "^Mar.*$", "$options": "i"}
           (% equivale a .*   y   _ equivale a .)"""
        p = str(pattern)[1:-1]
        regex = "^" + re.escape(p).replace("%", ".*").replace("_", ".") + "$"
        return {f: {"$regex": regex, "$options": "i"}}

    def cond_and(self, a, b): return {"$and": [a, b]}
    def cond_or(self, a, b):  return {"$or": [a, b]}
    def cond_not(self, c):    return {"$nor": [c]}

    def where_clause(self, cond):  return ("where", cond)
    def having_clause(self, cond): return ("having", cond)

    # ------------------ lista SELECT ------------------
    def aggregate(self, func, field):
        return ("agg", str(func).upper(), str(field))
    def agg_item(self, agg, alias=None):
        _, func, field = agg
        return {"type": "agg", "func": func, "field": field,
                "out": str(alias) if alias else canonical_agg_name(func, field)}
    def col_item(self, name, alias=None):
        return {"type": "col", "field": str(name),
                "out": str(alias) if alias else str(name)}
    def select_all(self, star): return [{"type": "all"}]
    def select_list(self, *items): return list(items)

    # ------------------ GROUP / ORDER / LIMIT ------------------
    def group_clause(self, *names): return ("group", [str(n) for n in names])
    def order_item(self, name, direction=None):
        d = -1 if direction and str(direction).upper() == "DESC" else 1
        return (str(name), d)
    def order_clause(self, *items): return ("order", list(items))
    def limit_clause(self, n, offset=None):
        return ("limit", int(n), int(offset) if offset is not None else None)


    # REGLA SEMANTICA PRINCIPAL: ensamblar el pipeline de la consulta

    def query(self, distinct, select, table, *clauses):
        where = group = having = order = None
        limit = offset = None
        for c in clauses:
            if c is None:
                continue
            if c[0] == "where":  where = c[1]
            elif c[0] == "group": group = c[1]
            elif c[0] == "having": having = c[1]
            elif c[0] == "order": order = c[1]
            elif c[0] == "limit": limit, offset = c[1], c[2]

        cols = [s for s in select if s.get("type") == "col"]
        aggs = [s for s in select if s.get("type") == "agg"]
        select_star = any(s.get("type") == "all" for s in select)

        # ----------------- VALIDACIONES SEMANTICAS -----------------
        if where and self._contains_sentinel(where):
            raise CompileError(
                "No se permiten funciones de agregacion en WHERE; "
                "use HAVING despues de GROUP BY.")
        if having and not group:
            raise CompileError("HAVING requiere una clausula GROUP BY.")
        if distinct and aggs:
            raise CompileError(
                "SELECT DISTINCT no puede combinarse con funciones "
                "de agregacion.")
        if distinct and select_star:
            raise CompileError(
                "SELECT DISTINCT requiere columnas explicitas, no '*'.")
        if group:
            fuera = [c["field"] for c in cols if c["field"] not in group]
            if fuera:
                raise CompileError(
                    f"Columna(s) {', '.join(fuera)} en SELECT no estan en "
                    f"GROUP BY ni dentro de una funcion de agregacion.")
            if select_star:
                raise CompileError(
                    "SELECT * no es valido con GROUP BY; "
                    "liste las columnas agrupadas y/o agregados.")
        elif aggs and cols:
            raise CompileError(
                f"Columna(s) {', '.join(c['field'] for c in cols)} deben "
                f"estar en GROUP BY para combinarse con agregados.")

        # ----------------- CONSTRUCCION DEL PIPELINE -----------------
        pipeline = []
        if where:
            pipeline.append({"$match": where})

        if group or aggs:
            self._build_grouped(pipeline, cols, aggs, group or [],
                                having, order, limit, offset)
        elif distinct:
            self._build_distinct(pipeline, cols, order, limit, offset)
        else:
            self._build_plain(pipeline, cols, select_star,
                              order, limit, offset)

        return {"collection": str(table), "pipeline": pipeline}

    # ---------- pipeline simple: $match/$sort/$skip/$limit/$project ----------
    def _build_plain(self, pipeline, cols, select_star, order, limit, offset):
        alias_of = {c["out"]: c["field"] for c in cols}
        if order:
            sort = {alias_of.get(name, name): d for name, d in order}
            pipeline.append({"$sort": sort})
        self._skip_limit(pipeline, limit, offset)
        if cols and not select_star:
            proj = {}
            for c in cols:
                proj[c["out"]] = 1 if c["out"] == c["field"] else f"${c['field']}"
            proj["_id"] = 0
            pipeline.append({"$project": proj})

    # ---------- pipeline DISTINCT: $group por columnas + $project ----------
    def _build_distinct(self, pipeline, cols, order, limit, offset):
        gid = {c["out"]: f"${c['field']}" for c in cols}
        pipeline.append({"$group": {"_id": gid}})
        proj = {c["out"]: f"$_id.{c['out']}" for c in cols}
        proj["_id"] = 0
        pipeline.append({"$project": proj})
        if order:
            pipeline.append({"$sort": {name: d for name, d in order}})
        self._skip_limit(pipeline, limit, offset)

    # ---------- pipeline con GROUP BY / agregados ----------
    def _build_grouped(self, pipeline, cols, aggs, group,
                       having, order, limit, offset):
        # Etapa $group
        if not group:
            gid = None
        elif len(group) == 1:
            gid = f"${group[0]}"
        else:
            gid = {g: f"${g}" for g in group}
        g_stage = {"_id": gid}
        out_by_sig = {}
        for a in aggs:
            g_stage[a["out"]] = self._agg_expr(a["func"], a["field"])
            out_by_sig[(a["func"], a["field"])] = a["out"]

        # HAVING: sustituir agregados por su nombre de salida
        # (agregando al $group los que no estaban en el SELECT)
        if having:
            having = self._resolve_having(having, g_stage, out_by_sig)

        pipeline.append({"$group": g_stage})
        if having:
            pipeline.append({"$match": having})

        # $project: renombrar _id -> columnas agrupadas + exponer agregados
        proj = {}
        for g in group:
            proj[g] = "$_id" if len(group) == 1 else f"$_id.{g}"
        for a in aggs:
            proj[a["out"]] = 1
        proj["_id"] = 0
        pipeline.append({"$project": proj})

        if order:
            pipeline.append({"$sort": {name: d for name, d in order}})
        self._skip_limit(pipeline, limit, offset)

    # ------------------ auxiliares ------------------
    @staticmethod
    def _agg_expr(func, field):
        if func == "COUNT":
            return {"$sum": 1}
        op = {"SUM": "$sum", "AVG": "$avg", "MIN": "$min", "MAX": "$max"}[func]
        return {op: f"${field}"}

    def _skip_limit(self, pipeline, limit, offset):
        if offset:
            pipeline.append({"$skip": offset})
        if limit is not None:
            pipeline.append({"$limit": limit})

    def _contains_sentinel(self, cond):
        if isinstance(cond, dict):
            return any(k.startswith(AGG_SENTINEL) or
                       self._contains_sentinel(v) for k, v in cond.items())
        if isinstance(cond, list):
            return any(self._contains_sentinel(c) for c in cond)
        return False

    def _resolve_having(self, cond, g_stage, out_by_sig):
        """Reemplaza los marcadores de agregado del HAVING por el nombre
        de salida correspondiente (alias del SELECT o nombre canonico)."""
        if isinstance(cond, list):
            return [self._resolve_having(c, g_stage, out_by_sig) for c in cond]
        if not isinstance(cond, dict):
            return cond
        new = {}
        for k, v in cond.items():
            if k.startswith(AGG_SENTINEL):
                func, field = k[len(AGG_SENTINEL):].split("|")
                out = out_by_sig.get((func, field))
                if out is None:                      # agregado solo en HAVING
                    out = canonical_agg_name(func, field)
                    g_stage[out] = self._agg_expr(func, field)
                    out_by_sig[(func, field)] = out
                new[out] = self._resolve_having(v, g_stage, out_by_sig)
            else:
                new[k] = self._resolve_having(v, g_stage, out_by_sig)
        return new

    def start(self, *queries): return list(queries)


def compile_sql(source):
    """Compila el codigo fuente SQL y devuelve las consultas Mongo."""
    from lark.exceptions import VisitError
    tree = parser.parse(source)
    try:
        return MongoCompiler().transform(tree), tree
    except VisitError as e:
        # Desempaquetar errores semanticos lanzados dentro del Transformer
        if isinstance(e.orig_exc, CompileError):
            raise e.orig_exc from None
        raise



# 3) MOTOR DE EJECUCION LOCAL: aplica el pipeline sobre un archivo JSON
#    (simula la coleccion de MongoDB para la demostracion, sin servidor)

def get_path(doc, path):
    """Resuelve rutas con punto: '_id.city' -> doc['_id']['city']"""
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def match_doc(doc, cond):
    """Evalua un filtro estilo $match sobre un documento."""
    for key, val in cond.items():
        if key == "$and":
            if not all(match_doc(doc, c) for c in val): return False
        elif key == "$or":
            if not any(match_doc(doc, c) for c in val): return False
        elif key == "$nor":
            if any(match_doc(doc, c) for c in val): return False
        else:
            fv = get_path(doc, key)
            if isinstance(val, dict) and any(k.startswith("$") for k in val):
                for op, arg in val.items():
                    if op == "$options":
                        continue
                    if op == "$ne":
                        if not (fv != arg): return False
                    elif op == "$gt":
                        if fv is None or not (fv > arg): return False
                    elif op == "$gte":
                        if fv is None or not (fv >= arg): return False
                    elif op == "$lt":
                        if fv is None or not (fv < arg): return False
                    elif op == "$lte":
                        if fv is None or not (fv <= arg): return False
                    elif op == "$in":
                        if fv not in arg: return False
                    elif op == "$nin":
                        if fv in arg: return False
                    elif op == "$regex":
                        flags = re.I if val.get("$options") == "i" else 0
                        if fv is None or not re.search(arg, str(fv), flags):
                            return False
            else:
                if fv != val: return False
    return True


def eval_value(doc, expr):
    """Evalua una expresion de $project: 1, '$campo' o '$_id.x'."""
    if isinstance(expr, str) and expr.startswith("$"):
        return get_path(doc, expr[1:])
    return None  # (el 1 se maneja aparte)


def run_pipeline(docs, pipeline):
    """Ejecuta las etapas del pipeline sobre una lista de documentos."""
    result = [dict(d) for d in docs]
    for stage in pipeline:
        (op, spec), = stage.items()

        if op == "$match":
            result = [d for d in result if match_doc(d, spec)]

        elif op == "$project":
            new = []
            for d in result:
                row = {}
                for out, expr in spec.items():
                    if expr == 0:
                        continue
                    row[out] = get_path(d, out) if expr == 1 else eval_value(d, expr)
                new.append(row)
            result = new

        elif op == "$sort":
            for field, direction in reversed(list(spec.items())):
                result.sort(
                    key=lambda d: (get_path(d, field) is None, get_path(d, field)),
                    reverse=(direction == -1))

        elif op == "$skip":
            result = result[spec:]

        elif op == "$limit":
            result = result[:spec]

        elif op == "$group":
            groups, order_keys = {}, []
            gid_spec = spec["_id"]
            for d in result:
                if gid_spec is None:
                    key = None
                elif isinstance(gid_spec, str):
                    key = get_path(d, gid_spec[1:])
                else:  # dict de campos
                    key = tuple((k, get_path(d, v[1:]))
                                for k, v in gid_spec.items())
                if key not in groups:
                    groups[key] = []
                    order_keys.append(key)
                groups[key].append(d)
            out = []
            for key in order_keys:
                members = groups[key]
                if isinstance(gid_spec, dict):
                    row = {"_id": {k: v for k, v in key}}
                else:
                    row = {"_id": key}
                for out_name, expr in spec.items():
                    if out_name == "_id":
                        continue
                    (aop, arg), = expr.items()
                    if aop == "$sum" and arg == 1:
                        row[out_name] = len(members)
                    else:
                        field = arg[1:]
                        vals = [get_path(m, field) for m in members
                                if get_path(m, field) is not None]
                        if not vals:
                            row[out_name] = None
                        elif aop == "$sum":
                            row[out_name] = sum(vals)
                        elif aop == "$avg":
                            row[out_name] = round(sum(vals) / len(vals), 2)
                        elif aop == "$min":
                            row[out_name] = min(vals)
                        elif aop == "$max":
                            row[out_name] = max(vals)
                out.append(row)
            result = out
    return result


# 4) MANEJO DE ERRORES CON MENSAJES CLAROS
def format_syntax_error(e, source):
    lines = ["[Error de sintaxis]"]
    if isinstance(e, UnexpectedCharacters):
        lines.append(f"  Caracter no reconocido en la linea {e.line}, "
                     f"columna {e.column}.")
    elif isinstance(e, UnexpectedToken):
        tok = e.token
        if tok.type == "$END":
            lines.append("  La consulta termino de forma inesperada "
                         "(¿falta ';' o una parte de la clausula?).")
        else:
            lines.append(f"  Token inesperado '{tok}' en la linea {e.line}, "
                         f"columna {e.column}.")
        esperados = sorted(t for t in (e.accepts or e.expected or [])
                           if not t.startswith("__"))
        if esperados:
            legible = ", ".join(esperados[:8])
            lines.append(f"  Se esperaba alguno de: {legible}")
    try:
        lines.append("  Contexto:")
        for ln in e.get_context(source, span=40).rstrip().splitlines():
            lines.append("    " + ln)
    except Exception:
        pass
    return "\n".join(lines)



# 5) INTERFAZ DE LINEA DE COMANDOS
def _tree_label(node):
    """Etiqueta a mostrar en cada nodo del arbol visual."""
    if isinstance(node, Tree):
        return node.data
    elif isinstance(node, Token):
        return str(node.value)
    else:
        return str(node)


def _tree_children(node):
    """Hijos de un nodo, omitiendo las clausulas opcionales no usadas
    (None) para que el arbol quede compacto y legible."""
    if isinstance(node, Tree):
        return [c for c in node.children if c is not None]
    return []


def _build_tree_box(node, gap=3):
    """Arma recursivamente un 'cuadro' de texto (lista de lineas) que
    dibuja el subarbol con conectores tipo organigrama: un solo hijo
    baja con una linea vertical; varios hijos se conectan con una
    barra horizontal con "codos" (|) en cada punto de bajada, en vez
    de una diagonal larga que queda "flotando" cuando el hijo esta
    lejos:

                        query
                          |
        |-----------------|------------------|
        |                 |                  |
    select_list         users          where_clause
        |                                    |
    col_item                                p_gt
        |                              |----------|
       name                        op_field    v_number
                                        |            |
                                       age           18

    Devuelve un dict con: lines (las lineas de texto), width (ancho
    total) y center (columna donde esta centrada la etiqueta raiz).
    """
    label = _tree_label(node)
    children = _tree_children(node)

    if not children:
        return {"lines": [label], "width": len(label), "center": len(label) // 2}

    child_boxes = [_build_tree_box(c, gap) for c in children]
    max_height = max(len(b["lines"]) for b in child_boxes)

    # posicion horizontal donde arranca cada caja hija
    offsets, offset = [], 0
    for b in child_boxes:
        offsets.append(offset)
        offset += b["width"] + gap
    total_width = offset - gap

    # combinar las lineas de todas las cajas hijas, lado a lado
    merged_lines = []
    for row in range(max_height):
        row_chars = [" "] * total_width
        for b, off in zip(child_boxes, offsets):
            line = b["lines"][row] if row < len(b["lines"]) else " " * b["width"]
            for i, ch in enumerate(line):
                row_chars[off + i] = ch
        merged_lines.append("".join(row_chars))

    # centro de cada hijo, y centro del padre (punto medio entre
    # el primer y el ultimo hijo)
    centers = [off + b["center"] for off, b in zip(offsets, child_boxes)]
    root_center = centers[0] if len(centers) == 1 else (centers[0] + centers[-1]) // 2

    if len(centers) == 1:
        # un solo hijo: basta una linea vertical, sin barra horizontal
        stem = [" "] * total_width
        stem[centers[0]] = "|"
        connector_rows = ["".join(stem)]
    else:
        # varios hijos: vastago vertical desde la etiqueta del padre,
        # luego una barra horizontal con un codo "|" en cada hijo
        # (y en el centro del padre), y una caida final hacia cada hijo
        lo, hi = min(centers), max(centers)
        stem = [" "] * total_width
        stem[root_center] = "|"
        bar = ["-" if lo <= i <= hi else " " for i in range(total_width)]
        for c in centers:
            bar[c] = "|"
        bar[root_center] = "|"
        drops = [" "] * total_width
        for c in centers:
            drops[c] = "|"
        connector_rows = ["".join(stem), "".join(bar), "".join(drops)]

    # si la etiqueta del padre es mas ancha que la estructura de abajo,
    # se expande todo el cuadro para que quede centrada
    label_start = root_center - len(label) // 2
    pad_left = max(0, -label_start)
    pad_right = max(0, (label_start + len(label)) - total_width)
    if pad_left or pad_right:
        total_width += pad_left + pad_right
        root_center += pad_left
        connector_rows = [(" " * pad_left) + r + (" " * pad_right) for r in connector_rows]
        merged_lines = [(" " * pad_left) + ln + (" " * pad_right) for ln in merged_lines]
        label_start += pad_left

    label_line = (" " * label_start) + label + (" " * (total_width - label_start - len(label)))

    return {"lines": [label_line] + connector_rows + merged_lines,
            "width": total_width, "center": root_center}


def print_syntax_tree(tree):
    """Imprime el arbol sintactico con conectores tipo organigrama."""
    box = _build_tree_box(tree)
    print("\n".join(box["lines"]))


def show_tokens(source):
    print("=" * 70)
    print("ANALISIS LEXICO (token  <-  lexema)")
    print("=" * 70)
    for tok in lexer_only.lex(source):
        print(f"  {tok.type:<12} <-  {tok.value!r}   (linea {tok.line}, col {tok.column})")


def fmt_cell(value):
    """Formatea un valor de celda al estilo SQL*Plus / SQL Developer."""
    if value is None:
        return ""
    if value is True:
        return "1"
    if value is False:
        return "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def print_sql_table(rows):
    """Imprime una lista de dicts como una tabla de resultados,
    igual que la consola de SQL Developer / SQL*Plus:

        NAME            AGE
        --------------- ---
        Maria Lopez     22
        Ana Martinez    30

        2 rows selected.
    """
    if not rows:
        print("no rows selected")
        return

    # columnas en el orden en que aparecen (unión de todas las filas)
    columns = []
    for r in rows:
        for k in r.keys():
            if k not in columns:
                columns.append(k)

    cells = [[fmt_cell(r.get(c)) for c in columns] for r in rows]
    widths = [max(len(col), *(len(row[i]) for row in cells)) for i, col in enumerate(columns)]

    header = " ".join(col.upper().ljust(w) for col, w in zip(columns, widths))
    sep = " ".join("-" * w for w in widths)
    print(header.rstrip())
    print(sep)
    for row in cells:
        print(" ".join(val.ljust(w) for val, w in zip(row, widths)).rstrip())

    n = len(rows)
    print()
    print(f"{n} row{'s' if n != 1 else ''} selected.")


def process(source, data_file=None, tokens=False, tree_flag=False):
    if tokens:
        show_tokens(source)

    queries, tree = compile_sql(source)
    # 'tree' es el nodo "start"; cada hijo es el arbol de UNA consulta.
    # Se imprime cada uno por separado (no todos juntos bajo "start")
    # para que el ancho de cada arbol se mantenga legible en la terminal.
    query_trees = tree.children

    docs = None
    if data_file:
        with open(data_file, encoding="utf-8") as f:
            docs = json.load(f)

    for i, q in enumerate(queries, 1):
        print("=" * 70)
        print(f"CONSULTA {i}  |  coleccion: {q['collection']}")
        print("-" * 70)
        if tree_flag:
            print("ARBOL SINTACTICO:")
            print()
            print_syntax_tree(query_trees[i - 1])
            print()
            print("-" * 70)
        print(f"db.{q['collection']}.aggregate(")
        print(json.dumps(q["pipeline"], indent=4, ensure_ascii=False))
        print(")")
        if docs is not None:
            print("-" * 70)
            rows = run_pipeline(docs, q["pipeline"])
            print_sql_table(rows)
    print("=" * 70)


def repl(data_file=None):
    print("SQL2Mongo v2 - escribe una consulta terminada en ';'")
    print("Comandos: 'exit' salir | 'tokens on/off' | 'tree on/off'")
    tokens = tree_f = False
    buffer = ""
    while True:
        try:
            line = input("sql> " if not buffer else "...> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        cmd = line.strip().lower()
        if cmd == "exit":
            break
        if cmd in ("tokens on", "tokens off", "tree on", "tree off"):
            if cmd.startswith("tokens"): tokens = cmd.endswith("on")
            else: tree_f = cmd.endswith("on")
            print(f"  [{cmd}]")
            continue
        buffer += line + "\n"
        if ";" not in line:
            continue
        try:
            process(buffer, data_file, tokens, tree_f)
        except CompileError as e:
            print(f"[Error semantico] {e}")
        except UnexpectedInput as e:
            print(format_syntax_error(e, buffer))
        except Exception as e:
            print(f"[Error] {e}")
        buffer = ""


def main():
    args = sys.argv[1:]
    data_file = None
    if "--run" in args:
        i = args.index("--run")
        if i + 1 >= len(args):
            print("[Error] --run requiere la ruta de un archivo JSON")
            sys.exit(1)
        data_file = args[i + 1]
        args = args[:i] + args[i + 2:]
    tokens = "--tokens" in args
    tree_f = "--tree" in args
    args = [a for a in args if not a.startswith("--")]

    if not args:
        repl(data_file)
        return

    src = args[0]
    if src.lower().endswith(".sql"):
        try:
            with open(src, encoding="utf-8") as f:
                src = f.read()
        except FileNotFoundError:
            print(f"[Error] No se encontro el archivo: {src}")
            sys.exit(1)

    try:
        process(src, data_file, tokens, tree_f)
    except CompileError as e:
        print(f"[Error semantico] {e}")
        sys.exit(1)
    except UnexpectedInput as e:
        print(format_syntax_error(e, src))
        sys.exit(1)
    except FileNotFoundError as e:
        print(f"[Error] No se encontro el archivo: {e.filename}")
        sys.exit(1)


if __name__ == "__main__":
    main()
