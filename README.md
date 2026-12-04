# FEX 1 · Mini Reader

Mini Reader extrae información de facturas argentinas a partir del OCR. El challenge agrega un batch que aprende de facturas revisadas y un lector que aplica las correcciones respaldadas por el historial. El [relevamiento de producto](PRODUCTO.md) describe las funciones, quién las usa, la arquitectura y la evaluación.

## Instalar en Windows

Desde la raíz del proyecto, en PowerShell, con Python 3.12 de 64 bits:

```powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m pip check
```

## Levantar y ejecutar

### Pantalla de comparación

Desde la raíz del proyecto:

~~~powershell
& .\.venv\Scripts\python.exe -m mini_reader.review --port 8782
~~~

Abrí [el comparador local](http://127.0.0.1:8782/). Podés cargar un PDF, JPG, PNG o TXT de hasta 20 MB, o pegar el OCR. El PDF admite hasta 12 páginas. Después confirmá el CUIT del emisor. El panel muestra el resultado basal y el resultado con las reglas aprendidas para el proveedor. Con Claude configurado, el comparador hace una única extracción. También podés pegar la respuesta basal en **Usar una extracción JSON**. Para PDF se necesita Poppler en el PATH. Las imágenes y páginas escaneadas pasan por el OCR de Windows. La carga se procesa localmente. Cuando elegís extracción con Claude, el lector envía el texto y el CUIT al modelo.

Los botones **Moneda** y **Nombre** usan facturas sintéticas y funcionan sin clave. Para aplicar las reglas del lote a una factura propia, ejecutá el batch.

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

El lote trae cuatro pares de snapshots sintéticos. El batch publica dos reglas en `var/learning-rules.json`. Para cambiar la ubicación, configurá `FEX_LEARNING_RULES_PATH` con la misma ruta absoluta en el batch, el lector y el comparador.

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

El proyecto parte del ZIP `exercise-mini-reader.zip` de FEX, que incluye los snapshots sintéticos de entrenamiento y el esqueleto del lector.
