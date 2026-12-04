# FEX 1 · Mini Reader

Mini Reader extrae información de facturas argentinas a partir del OCR. El challenge agrega un batch que aprende de facturas revisadas y un lector que aplica las correcciones respaldadas por el historial. El [relevamiento de producto](PRODUCTO.md) describe las funciones, quién las usa, la arquitectura y la evaluación.

## Instalar en Windows

Desde la raíz del proyecto, en PowerShell con Python 3.12 de 64 bits:

```powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m pip check
```

## Levantar y ejecutar

### Pantalla de comparación

Desde la raíz del proyecto:

~~~powershell
& .\.venv\Scripts\python.exe -m mini_reader.review --port 8792
~~~

Abrí [el comparador local](http://127.0.0.1:8792/). Podés cargar un PDF, JPG, PNG o TXT de hasta 20 MB, o pegar el OCR. El PDF admite hasta 12 páginas. Después confirmá el CUIT del emisor. El panel muestra el resultado basal y el resultado con las reglas de la cuenta. Con Claude configurado, el comparador hace una única extracción. También podés pegar la respuesta basal en **Usar una extracción JSON**. Para PDF se usa Poppler. Las imágenes y páginas escaneadas pasan por el OCR de Windows. La carga se procesa localmente. Cuando elegís extracción con Claude, el lector envía el texto y el CUIT al modelo.

Los botones **Moneda** y **Nombre** usan facturas sintéticas y funcionan sin clave. Compará el mismo ejemplo en Cliente A y Cliente B para comprobar la separación de conocimiento.

### Observabilidad de la revisión

Abrí **Observabilidad local** al pie de la pantalla para ver carga y OCR, entrada, Claude, validación y comparación. El mismo identificador de traza vincula la carga con la comparación. Cada operación registra estado HTTP, duración, invocaciones al SDK, resultado de las reglas y avisos. Las comparaciones distinguen Claude configurado, JSON manual y ejemplos. El resumen usa las últimas 100 operaciones y la tabla muestra las 20 más recientes.

El registro local en SQLite conserva hasta 1.000 operaciones. Por defecto usa `var/review-observability.sqlite3`; se puede definir la ruta con `FEX_OBSERVABILITY_DB_PATH`. El [endpoint local de observabilidad](http://127.0.0.1:8792/api/observability) entrega los mismos datos estructurados. La telemetría excluye texto de factura, archivos, CUIT e IDs de cuenta. Los avisos semánticos son señales de revisión, como fecha imposible, CUIT extraído distinto del confirmado, moneda ambigua o diferencia en el total; la salida comparada conserva los campos extraídos.

Un modal explica cómo volver a la carga, corregir el JSON o identificar al emisor ante un problema. Un total ausente o contradictorio, una fecha imposible y un CUIT cruzado abren **La factura requiere revisión**. La comparación queda disponible para inspección con sus avisos.

### Lector y batch

Desde dos terminales en la raíz del proyecto, iniciar un servicio en cada una. Los comandos corresponden a los puertos usados en la demo local. Si ya hay instancias en esos puertos, podés consultar las existentes.

```powershell
& .\.venv\Scripts\functions-framework.exe --target process_purchase_document --host 127.0.0.1 --port 8783
& .\.venv\Scripts\functions-framework.exe --target improve_extraction_from_corrections --host 127.0.0.1 --port 8784
```

```powershell
Invoke-RestMethod http://127.0.0.1:8783/health
Invoke-RestMethod http://127.0.0.1:8784/health
Invoke-RestMethod http://127.0.0.1:8784/ -Method Post
```

El lote original contiene cuatro pares de snapshots sin organización, cliente ni ID de entrada. El batch muestra las dos reglas de diagnóstico de la muestra y el índice de cuentas omite esos cuatro pares. Un origen que aporte `organization_id`, `client_id` e `input_id` puede guardar evidencia en el índice SQLite local. Configurá `FEX_KNOWLEDGE_DB_PATH` con la misma ruta absoluta para batch, lector y comparador. `FEX_ORGANIZATION_ID` y `FEX_CLIENT_ID` definen la cuenta del proceso local de lectura.

### Extraer una factura real

Para ejecutar el lector con Claude seteá `ANTHROPIC_API_KEY` mediante tu entorno autorizado y `FEX_ANTHROPIC_MODEL` con un ID habilitado en esa cuenta, antes de iniciar el lector. El alias `claude-sonnet-4-5` que trae el ZIP fue retirado de la API de Anthropic el 30/11/2026. El batch y la suite de evaluación funcionan sin clave. [Registro de retiro de Anthropic](https://platform.claude.com/docs/en/about-claude/model-deprecations)

```powershell
$factura = @{
    readAttemptId = 'ejemplo-local'
    documentText = 'Factura A 0003-00019003. Fecha 09/06/2026. Importe total ARS 363,00.'
    providerCuit = '30546741253'
}
Invoke-RestMethod http://127.0.0.1:8783/ -Method Post -ContentType 'application/json' -Body ($factura | ConvertTo-Json)
```

El lector devuelve `200` con una factura estructurada o con `errorMsg`, siguiendo su contrato original. El batch devuelve `405` por un método distinto de POST fuera de la consulta de salud, y `503` si el archivo de reglas no se puede publicar.

## Reproducir la evaluación

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Las ocho facturas sintéticas de evaluación están en [held_out.json](tests/fixtures/held_out.json), con OCR, respuesta basal de Claude simulada y resultado esperado. El mismo lector pasó de **4/8 a 8/8 facturas exactas** al activar las reglas publicadas por el batch. Los cuatro controles correctos se conservaron. La precisión con Claude y facturas reales queda pendiente de evaluación.

El [batch de 15 facturas](tests/fixtures/review_batch/GUIA.md) incluye casos válidos, fallos de OCR y situaciones que requieren revisión. Su runner compara el estado HTTP y los avisos esperados con lo que devuelve el comparador local.

El proyecto parte del ZIP `exercise-mini-reader.zip` de FEX, que incluye el esqueleto del lector y los snapshots sintéticos originales. El [estado actual, las decisiones y el roadmap](PRODUCTO.md) describen el alcance de esta entrega.
