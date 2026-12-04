-- ============================================================
-- consultas.sql : suite de demostracion de SQL2Mongo v2
-- ============================================================

-- 1. Proyeccion con filtro simple
SELECT name, age FROM users WHERE age > 18;

-- 2. Logica compuesta con AND / OR / NOT y parentesis
SELECT name, salary FROM users
WHERE city = "Tegucigalpa" AND (vip = true OR salary >= 20000);

-- 3. LIKE + alias con AS + ORDER BY + LIMIT
SELECT name AS nombre, age AS edad FROM users
WHERE name LIKE "Mar%" ORDER BY edad DESC LIMIT 3;

-- 4. BETWEEN e IS NOT NULL
SELECT name, age, phone FROM users
WHERE age BETWEEN 18 AND 30 AND phone IS NOT NULL;

-- 5. IN y NOT IN
SELECT name, city FROM users
WHERE city IN ["Tegucigalpa", "Choloma"] AND age NOT IN [22, 52];

-- 6. SELECT DISTINCT
SELECT DISTINCT city FROM users ORDER BY city;

-- 7. GROUP BY con agregados y alias
SELECT city, COUNT(*) AS total, AVG(age) AS edad_promedio, MAX(salary)
FROM users GROUP BY city ORDER BY total DESC;

-- 8. HAVING sobre un alias de agregado
SELECT city, COUNT(*) AS total FROM users
GROUP BY city HAVING total >= 2;

-- 9. HAVING con un agregado que no esta en el SELECT
SELECT city, COUNT(*) AS total FROM users
GROUP BY city HAVING AVG(salary) > 15000;

-- 10. Agregados globales sin GROUP BY
SELECT COUNT(*) AS empleados, SUM(salary) AS planilla, MIN(age), MAX(age)
FROM users WHERE salary > 0;

-- 11. Paginacion: LIMIT con OFFSET
SELECT name, age FROM users ORDER BY age ASC LIMIT 3 OFFSET 2;
