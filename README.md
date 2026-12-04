# SQL2Mongo

Traductor de consultas **SQL** a **pipelines de agregación de MongoDB**, construido como un compilador: análisis léxico, análisis sintáctico LALR, análisis semántico y generación de código. Proyecto de la clase de Compiladores de la Universidad Nacional Autónoma de Honduras (UNAH).

*English: a compiler that translates SQL queries into MongoDB aggregation pipelines (lexer, LALR parser, semantic checks and code generation), written in Python with Lark.*

## Ejemplo

```sql
SELECT city, COUNT(*) AS total, AVG(age) AS edad_promedio
FROM users
WHERE age >= 18
GROUP BY city HAVING total >= 2
ORDER BY total DESC;
```

se traduce a:

```js
db.users.aggregate([
  { "$match":   { "age": { "$gte": 18 } } },
  { "$group":   { "_id": "$city", "total": { "$sum": 1 }, "edad_promedio": { "$avg": "$age" } } },
  { "$match":   { "total": { "$gte": 2 } } },
  { "$project": { "city": "$_id", "total": 1, "edad_promedio": 1, "_id": 0 } },
  { "$sort":    { "total": -1 } }
])
```

## Qué soporta

- `SELECT [DISTINCT]` con columnas, `*`, alias `AS` y agregados: `COUNT(*)`, `COUNT`, `SUM`, `AVG`, `MIN`, `MAX`.
- `WHERE` con `=`, `!=`, `>`, `>=`, `<`, `<=`, `LIKE`, `IN`, `NOT IN`, `BETWEEN … AND`, `IS [NOT] NULL`, `AND`, `OR`, `NOT` y paréntesis.
- `GROUP BY`, `HAVING` (sobre agregados o sus alias), `ORDER BY … ASC|DESC`, `LIMIT` y `OFFSET`.
- Mensajes de error con línea, columna, contexto y los tokens esperados.
- Ejecución del pipeline sobre un archivo JSON local, sin necesidad de un servidor MongoDB.

## Cómo está construido

```
Consulta SQL → análisis léxico (tokens) → análisis sintáctico LALR (árbol)
             → análisis semántico → generación del pipeline de MongoDB
```

- **Python** y **[Lark](https://github.com/lark-parser/lark)** para la gramática y el parser LALR.
- Un `Transformer` recorre el árbol y genera las etapas `$match`, `$group`, `$project`, `$sort`, `$skip` y `$limit`.
- Las palabras clave como `COUNT` o `DESC` tienen prioridad léxica sobre los identificadores para resolver el conflicto entre ambos patrones.

## Uso

```bash
pip install lark
python sql2mongo.py                                    # modo interactivo
python sql2mongo.py ejemplos/consultas.sql             # traducir un archivo de consultas
python sql2mongo.py ejemplos/consultas.sql --run ejemplos/users.json   # traducir y ejecutar sobre JSON
python sql2mongo.py ejemplos/consultas.sql --tokens    # ver el análisis léxico
```

`ejemplos/consultas.sql` trae consultas que cubren todas las características, y `ejemplos/users.json` es un conjunto de datos ficticio para probarlas.

---

Desarrollado por **Isaac Carranza** · [Portafolio](https://isaac-carranza.vercel.app) · [LinkedIn](https://www.linkedin.com/in/isaac-carranza-dev)
