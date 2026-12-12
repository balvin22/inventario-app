# 📦 Inventario App — API

API REST para gestionar el inventario de una bodega que despacha productos por rutas: controla entradas y salidas por periodo y semana, calcula existencias y genera reportes en Excel y actas de entrega en PDF.

> Frontend: [inventario-app-front](https://github.com/balvin22/inventario-app-front) · Demo: [inventario-app-front.vercel.app](https://inventario-app-front.vercel.app)

## ✨ Funcionalidades

- **Productos** por categoría (grano, galería, aseo), con estadísticas y paginación.
- **Movimientos** de entrada y salida; las salidas registran su destino (una ruta o un tercero).
- **Periodos y semanas** para organizar la operación mes a mes.
- **Catálogo de rutas** de distribución.
- **Reportes e indicadores:** inventario paginado, matriz global y por periodo, consumo por ruta.
- **Exportación a Excel** (pandas + openpyxl).
- **Actas de entrega en PDF** generadas desde una plantilla HTML (Jinja2 + WeasyPrint).
- **Datos de prueba** con `seed.py` (Faker en español de Colombia).

## 🛠️ Stack

| Capa | Tecnología |
|---|---|
| Framework | FastAPI · Uvicorn |
| ORM y validación | SQLModel (SQLAlchemy 2 + Pydantic 2) |
| Base de datos | PostgreSQL en producción · SQLite en local |
| Reportes | pandas · openpyxl · Jinja2 · WeasyPrint |
| Configuración | pydantic-settings (`.env`) |
| Despliegue | Render |

## 🗂️ Estructura

```
app/
├── core/        # configuración y paginación
├── db/          # sesión y creación de tablas
├── models/      # tablas SQLModel: Periodo, Semana, Producto, Movimiento, Ruta
├── schemas/     # modelos de entrada y salida
├── routers/     # periodos, productos, movimientos, rutas, reportes
├── services/    # generación de PDF
└── templates/   # plantilla HTML del acta de entrega
seed.py          # carga datos de prueba
```

## 🔌 Endpoints principales

| Recurso | Rutas |
|---|---|
| Productos | `GET/POST /productos` · `PUT/DELETE /productos/{id}` · `GET /productos/stats` |
| Movimientos | `GET/POST /movimientos` · `PATCH/DELETE /movimientos/{id}` |
| Periodos | `GET/POST /periodos` · `GET/POST /periodos/{id}/semanas` |
| Rutas | `GET/POST /rutas` · `PUT/DELETE /rutas/{id}` |
| Reportes | `/reportes/inventario-paginado` · `/reportes/dashboard/matrix/global` · `/reportes/consumo-ruta` · `/reportes/exportar-excel` · `/reportes/descargar-acta-pdf` |

La documentación interactiva completa queda en `/docs` (Swagger) al levantar la API.

## 🚀 Cómo ejecutarlo

```bash
git clone https://github.com/balvin22/inventario-app.git
cd inventario-app
python -m venv venv
source venv/bin/activate        # En Windows: venv\Scripts\activate
pip install -r requirements.txt

uvicorn app.main:app --reload
```

La API queda en `http://127.0.0.1:8000` y la documentación en `http://127.0.0.1:8000/docs`.

Por defecto usa SQLite. Para usar PostgreSQL, crea un archivo `.env`:

```env
DATABASE_URL=postgresql://usuario:clave@localhost:5432/inventario
```

Para cargar datos de prueba: `pip install faker` y luego `python seed.py`.

> WeasyPrint necesita algunas librerías del sistema para generar PDF. Consulta su [guía de instalación](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html).

## 👤 Autor

**Sebastián Balvín** · [GitHub](https://github.com/balvin22)
