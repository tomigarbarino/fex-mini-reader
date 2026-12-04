# FEX 1 · Mini Reader como producto

Mini Reader toma el OCR de una factura argentina y devuelve datos estructurados para el sistema que la procesa. Un segundo servicio aprovecha las correcciones aprobadas para reducir errores repetidos en lecturas posteriores. El comparador local permite cargar un comprobante, revisar su texto y ver el efecto de las reglas. El sistema anfitrión se encarga de aprobar las correcciones.

## Usuarios y funciones

| Función | Quién la usa | Qué recibe y qué entrega |
| --- | --- | --- |
| Extraer una factura | El backend que procesa comprobantes | Recibe `documentText` con el OCR, `providerCuit` resuelto por el cliente de la API, `clientCuit` como dato de contexto y `readAttemptId` para trazabilidad. Devuelve proveedor, fecha, número, moneda, total y líneas como JSON. El lector conserva `clientCuit` en el contrato de entrada. La solicitud al modelo contiene OCR y CUIT del proveedor. |
| Revisar y corregir | La persona que valida facturas en FEX | El ejercicio representa la primera lectura como snapshot `v1` y el resultado aprobado como `v2`. El loader local reproduce cuatro pares en memoria. La interfaz humana, la aprobación y la base productiva quedan a cargo del sistema anfitrión. |
| Aprender del historial | Un operador local o un programador de tareas | `POST /` en el servicio batch compara los campos de cada par, calcula cuántas facturas se corrigieron y publica un archivo versionado con reglas vigentes. La respuesta expone los conteos por campo y las reglas publicadas por tipo. Se ejecuta sin API de IA. |
| Aplicar lo aprendido | El backend, en la próxima extracción | El lector valida primero la respuesta de Claude. Después aplica las reglas compatibles con el proveedor y el OCR. La respuesta conserva los mismos campos y tipos. El lector toma la versión publicada en la siguiente extracción. |
| Comprobar disponibilidad | Operación o QA | `GET /health` en ambos servicios responde con `{"status":"ok"}` cuando la aplicación atiende. La salud responde aunque falte la clave de Anthropic o el archivo de reglas. |
| Medir la mejora | QA y equipo de producto | El corpus sintético compara la misma respuesta basal de Claude antes y después de entrenar con otros comprobantes. Mide facturas exactas, campos objetivo y regresiones en controles correctos. |
| Revisar una extracción lado a lado | Una persona que prueba el lector | El comparador local carga el archivo, deja verificar el OCR y muestra una única extracción antes y después de aplicar las reglas del proveedor. También acepta una salida basal como JSON. |

## Cómo aprende

El batch proyecta los snapshots al contrato del lector y cuenta cambios por campo `provider_name`, `provider_cuit`, `invoice_number`, `date`, `currency`, `total_amount` y `line_items`. `provider_id` es una referencia interna que queda fuera del diff. Los duplicados idénticos cuentan una vez. Si un mismo ID llega con dos pares distintos, el batch omite todo ese ID y lo informa en `conflicting_invoice_count`.

- **Nombre legal del proveedor.** Cada alias anterior exige al menos dos facturas distintas corregidas al mismo nombre aprobado. Se usa el CUIT para agrupar el historial y se descarta el proveedor si hay nombres aprobados contradictorios. En lectura, la regla exige el mismo CUIT en el dato upstream y en la salida de Claude, y que el error coincida con un alias conocido. La comparación del alias ignora mayúsculas y espacios repetidos.
- **Moneda.** Aprende una transición dentro de un CUIT si la descripción aprobada de las líneas contiene una marca explícita de la moneda corregida. En una factura futura exige el CUIT coincidente, la moneda de origen prevista y una sola moneda explícita en el OCR, respaldada por una línea de moneda o total. Reconoce `ARS`, `USD`, `EUR`, `US$`, `U$S` y `€`. Un signo `$` solo, varias monedas explícitas o una moneda mencionada únicamente en los datos bancarios conservan la salida basal. Cambia únicamente el código de moneda.
- **Otros campos.** Se reportan como señales para orientar nuevas reglas. Fechas, importes y números de comprobante son propios de cada factura. El diff de líneas detecta que la colección cambió; queda pendiente identificar qué línea corresponde a cuál ante inserciones o reordenamientos.

## Flujo y componentes

```mermaid
flowchart LR
    A["OCR y CUIT upstream"] --> B["Lector HTTP"]
    B --> C["Claude y validación JSON"]
    C --> D["Aplicar reglas del proveedor"]
    D --> E["Factura estructurada"]
    F["Snapshots v1 y v2 aprobados"] --> G["Batch HTTP"]
    G --> H["Diff, evidencia y reglas"]
    H --> I["Archivo local de reglas por proveedor"]
    I --> D
```

| Archivo | Responsabilidad |
| --- | --- |
| `main.py` | Expone las dos funciones al Functions Framework. |
| `mini_reader/main.py` | Contratos HTTP, validación de entrada, ejecución del batch, publicación y métricas. |
| `mini_reader/extract.py` | Construye la entrada del modelo, valida su salida y aplica las correcciones. |
| `mini_reader/claude.py` y `mini_reader/prompts.py` | Adaptador de Anthropic, configuración del modelo y prompt base de extracción. |
| `mini_reader/schemas.py` y `mini_reader/snapshots.py` | Contrato de extracción, versiones revisadas de una factura y conjunto de entrenamiento local. |
| `mini_reader/learn.py` | Proyecta snapshots, contabiliza diffs y deriva reglas a partir de evidencia aprobada. |
| `mini_reader/corrections.py` | Contrato versionado, persistencia atómica, normalización de señales y aplicación por proveedor. |
| `mini_reader/review.py` y `mini_reader/review_ui/` | Pantalla local, ejemplos y API de comparación. Reutilizan la extracción basal del lector o validan un JSON pegado. |
| `mini_reader/document_ocr.py` y `mini_reader/ocr_windows.ps1` | Lectura local de documentos con texto, PDF y escaneos. Los archivos de entrada viven en temporales durante la lectura. |
| `tests/test_learning.py` y `tests/fixtures/held_out.json` | Pruebas automatizadas y corpus sintético con resultados esperados y basales. |

## Operación

Cada batch reconstruye las reglas desde los snapshots y publica un JSON mediante reemplazo atómico. El lector, el batch y el comparador comparten la ruta `FEX_LEARNING_RULES_PATH` cuando se configura. Si el archivo está ausente o es inválido, el lector conserva la extracción basal. La pantalla escucha en loopback y calcula sus ejemplos a partir de los fixtures. También permite pegar el JSON de una extracción.

## Validación

La suite ejecuta pruebas del lector, el batch y el comparador local. La ruta automática del comparador usa una respuesta inyectada en las pruebas para comprobar que hace una sola extracción y comparte su resultado entre las dos columnas.

La evaluación reutiliza las ocho facturas reservadas para comparar el lector antes y después de indexar los pares de entrenamiento en una cuenta de prueba. Los IDs y números de comprobante de evaluación son distintos de los de entrenamiento. Los controles comprueban moneda local explícita, pesos sin código ISO, un proveedor nuevo y cotización en USD acompañada de un total en ARS.

| Métrica | Basal | Con reglas |
| --- | ---: | ---: |
| Facturas con todos sus campos correctos | 4/8 | 8/8 |
| Nombres de proveedor correctos | 6/8 | 8/8 |
| Monedas correctas | 6/8 | 8/8 |
| Controles correctos | 4/4 | 4/4 |

Los resultados aíslan el efecto de las reglas sobre respuestas simuladas de Claude. Los ocho casos fueron diseñados para comprobar el comportamiento esperado. Para medir precisión en producción hace falta un corpus representativo de OCR real con resultados aprobados y una ejecución con el modelo habilitado. El esquema actual valida tipos y permite formatos de CUIT, fecha y moneda inválidos si llegan como cadenas; la coincidencia de CUIT y las marcas de moneda se comprueban al aplicar las reglas.

Para reproducir la instalación, las pruebas y el uso local, consultá el [README](README.md).
