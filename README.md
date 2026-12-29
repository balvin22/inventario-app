# 📦 Inventario App — API

API REST para gestionar el inventario de una bodega que despacha productos por rutas: controla entradas y salidas por periodo y semana, calcula existencias y genera reportes en Excel y actas de entrega en PDF.

> Frontend: [inventario-app-front](https://github.com/balvin22/inventario-app-front) · Demo: [inventario-app-front.vercel.app](https://inventario-app-front.vercel.app)

## ✨ Funcionalidades

- **Inicio de sesión con cuatro roles** (administrador, jefe de bodega, operador y consulta) y registro de quién hizo cada movimiento.
- **Productos** por categoría (grano, galería, aseo), con estadísticas y paginación.
- **Movimientos** de entrada y salida; las salidas registran su destino (una ruta o un tercero). La API valida cantidades, periodos y semanas, y ofrece el stock por producto.
- **Periodos y semanas** para organizar la operación mes a mes.
- **Catálogo de rutas** de distribución.
- **Reportes e indicadores:** inventario paginado, matriz global y por periodo, consumo por ruta.
- **Exportación a Excel** (openpyxl): existencias con su equivalente en empaques, y una segunda hoja por periodo.
- **Actas de entrega en PDF** generadas desde una plantilla HTML (Jinja2 + WeasyPrint).
- **Datos de prueba** con `seed.py` (Faker en español de Colombia).

## 🛠️ Stack

| Capa | Tecnología |
|---|---|
| Framework | FastAPI · Uvicorn |
| ORM y validación | SQLModel (SQLAlchemy 2 + Pydantic 2) |
| Base de datos | PostgreSQL en producción · SQLite en local |
| Reportes | openpyxl · Jinja2 · WeasyPrint |
| Autenticación | Sesiones con token en la base de datos · contraseñas con scrypt |
| Pruebas | pytest · GitHub Actions |
| Configuración | pydantic-settings (`.env`) |
| Despliegue | Render |

## 🗂️ Estructura

```
app/
├── core/        # configuración, seguridad, permisos y paginación
├── db/          # sesión y creación de tablas
├── models/      # tablas SQLModel: Periodo, Semana, Producto, Movimiento, Ruta, Usuario, Sesion
├── schemas/     # modelos de entrada y salida
├── routers/     # auth, usuarios, periodos, productos, movimientos, rutas, reportes
├── services/    # generación de PDF y Excel
├── static/      # tipografía Inter del acta (licencia OFL)
└── templates/   # plantilla HTML del acta de entrega
tests/           # pruebas automáticas
seed.py          # carga datos de prueba
```

## 🔐 Usuarios y permisos

Salvo `/` y `/auth/login`, todas las rutas exigen la cabecera `Authorization: Bearer <token>`.

| Acción | Administrador | Jefe de bodega | Operador | Consulta |
|---|:---:|:---:|:---:|:---:|
| Consultar inventario y descargar reportes | ✅ | ✅ | ✅ | ✅ |
| Registrar movimientos y despachos | ✅ | ✅ | ✅ | — |
| Editar movimientos | ✅ | ✅ | Los suyos, 24 horas | — |
| Anular y restaurar movimientos, y ajustar existencias | ✅ | ✅ | — | — |
| Gestionar productos, periodos, semanas y rutas | ✅ | ✅ | — | — |
| Ver el historial | ✅ | ✅ | — | — |
| Gestionar usuarios y ver el resumen de ajustes y anulaciones | ✅ | — | — | — |

El primer administrador se crea al arrancar, a partir de `ADMIN_USUARIO` y `ADMIN_PASSWORD`, **solo si todavía no hay usuarios**. Después, las contraseñas se cambian desde la aplicación.

## 📏 Reglas de inventario

- **Grano:** se registra por periodo, sin semana. Admite varias entradas por periodo.
- **Galería:** las entradas siempre requieren semana.
- **Aseo:** las entradas requieren semana solo si el periodo tiene semanas creadas.
- Cada registro lleva un identificador de envío (`envio_id`): si se corta la conexión y se vuelve a enviar, no se guarda dos veces.
- Un **ajuste** deja las existencias en lo que se contó en bodega: guarda la diferencia como un movimiento aparte, con motivo, autor y cantidad contada. Los reportes no lo mezclan con entradas ni salidas. No se edita: se anula y se registra otro.
- Un **despacho** registra la salida de varios productos a un mismo destino: se guardan todos o ninguno.
- El saldo de un periodo parte del saldo final de los anteriores, ordenados por fecha de inicio.
- Las cantidades se guardan siempre en la **unidad** del producto (bolsa, libra…). Un movimiento puede combinar varios **empaques** y unidades sueltas (10 cajas × 24 + 5 cajas × 12 + 3): se guarda el total y, aparte, cómo se contó.
- Las cantidades deben ser mayores que cero. Una salida puede superar el stock: la interfaz lo advierte, pero no lo impide.
- Los movimientos no se borran: se **anulan** con un motivo, dejan de contar en existencias y reportes, y se pueden restaurar.
- Productos, periodos, rutas y usuarios se **desactivan** y se pueden reactivar. Un producto inactivo sigue en el inventario mientras tenga existencias. Solo se borran semanas, y sin movimientos.
- Cada edición, anulación, desactivación o borrado de movimientos, productos, periodos, semanas y rutas queda en el **historial**, con su autor y los valores anteriores.
- El arranque solo crea tablas y añade columnas que admiten vacío: no modifica datos guardados.
- Las fechas de los movimientos se guardan y se devuelven en UTC.

## 🔌 Endpoints principales

| Recurso | Rutas |
|---|---|
| Sesión | `POST /auth/login` · `POST /auth/logout` · `GET /auth/me` · `POST /auth/cambiar-password` |
| Historial | `GET /historial` · `GET /historial/resumen` (administrador) |
| Usuarios | `GET/POST /usuarios` · `PATCH /usuarios/{id}` |
| Productos | `GET/POST /productos` · `PUT /productos/{id}` · `POST /productos/{id}/desactivar` y `/reactivar` · `GET /productos/stats` · `GET /productos/stock` · `GET /productos/{id}/stock` |
| Movimientos | `GET/POST /movimientos` · `PATCH /movimientos/{id}` · `POST /movimientos/{id}/anular` y `/restaurar` · `POST /movimientos/despacho` · `POST /movimientos/ajuste` |
| Periodos | `GET/POST /periodos` · `PUT /periodos/{id}` · `POST /periodos/{id}/desactivar` y `/reactivar` · `GET/POST /periodos/{id}/semanas` · `PUT/DELETE /periodos/semanas/{id}` |
| Rutas | `GET/POST /rutas` · `PUT /rutas/{id}` · `POST /rutas/{id}/desactivar` y `/reactivar` |
| Reportes | `/reportes/inventario-paginado` · `/reportes/dashboard/matrix/global` · `/reportes/consumo-ruta` · `/reportes/exportar-excel` · `/reportes/descargar-acta-pdf` |

La documentación interactiva completa queda en `/docs` (Swagger) al levantar la API.

## 🚀 Cómo ejecutarlo

```bash
git clone https://github.com/balvin22/inventario-app.git
cd inventario-app
python -m venv venv
source venv/bin/activate        # En Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # y define ADMIN_PASSWORD (mínimo 8 caracteres)

uvicorn app.main:app --reload
```

La API queda en `http://127.0.0.1:8000` y la documentación en `http://127.0.0.1:8000/docs`.

### Variables de entorno

| Variable | Para qué sirve | Por defecto |
|---|---|---|
| `DATABASE_URL` | Conexión a la base de datos | SQLite local (`database.db`) |
| `ADMIN_USUARIO` | Usuario del primer administrador | `admin` |
| `ADMIN_PASSWORD` | Contraseña del primer administrador. Sin ella no se crea | — |
| `CORS_ORIGINS` | Dominios del frontend, separados por comas | `http://localhost:5173,http://127.0.0.1:5173` |
| `SESION_HORAS` | Duración de la sesión | `12` |
| `ZONA_HORARIA` | Zona de las fechas que se imprimen en el acta | `America/Bogota` |
| `SQL_ECHO` | Muestra las consultas SQL en consola | `false` |

Para cargar datos de prueba: `pip install -r requirements-dev.txt` y luego `python seed.py`. El script puede borrar el contenido de la base, por eso solo funciona con SQLite local.

> WeasyPrint necesita algunas librerías del sistema para generar PDF. Consulta su [guía de instalación](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html).

## 🧪 Pruebas

```bash
pip install -r requirements-dev.txt
pytest
```

Usan un SQLite temporal y no tocan tu base local. Para ejecutarlas en PostgreSQL, indica una base **vacía cuyo nombre contenga `test`**, porque borran todas sus tablas:

```bash
TEST_DATABASE_URL=postgresql://usuario:clave@localhost:5432/inventario_test pytest
```

GitHub Actions las ejecuta en ambos motores en cada pull request.

## 🚢 Despliegue

En Render, define `DATABASE_URL`, `ADMIN_PASSWORD` y `CORS_ORIGINS` antes del primer arranque. Al iniciar, la aplicación crea las tablas que falten y actualiza las bases anteriores a la autenticación; haz una copia antes de actualizar.

La versión de Python sale de `.python-version`, tanto en Render como en las pruebas.

## 👤 Autor

**Sebastián Balvín** · [GitHub](https://github.com/balvin22)
