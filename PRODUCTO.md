# FEX 1 · Mini Reader como producto

Mini Reader toma el OCR de una factura argentina y devuelve datos estructurados para el sistema que la procesa. Un segundo servicio aprovecha las correcciones aprobadas para reducir errores repetidos en lecturas posteriores. El comparador local permite cargar un comprobante, revisar su texto y ver el efecto de las reglas. El sistema anfitrión sigue siendo responsable de aprobar correcciones y resolver la cuenta del lector.

## Estado actual y decisiones

Esta entrega funciona en local con dos servicios HTTP, un comparador web, un índice simulado de conocimiento en SQLite y un registro de observabilidad. El lector puede consultar Anthropic con una cuenta configurada. La demo y las pruebas reproducibles funcionan con datos sintéticos y una respuesta basal simulada.

| Cambio | Motivo |
| --- | --- |
| Comparar `v1` y `v2` y registrar evidencia por input | Conservar la corrección aprobada, descartar cambios sin valor reutilizable y poder rastrear de dónde salió una regla. |
| Vincular el índice con organización, cliente y proveedor | Separar el historial de cada cuenta. El CUIT fiscal del receptor no alcanza para resolver esa pertenencia. |
| Reutilizar una sola extracción en la comparación | Atribuir la diferencia a las reglas. Dos llamadas a un modelo podrían devolver respuestas distintas para la misma factura. |
| Mostrar un modal para errores y revisiones críticas | Distinguir un bloqueo de carga o esquema de un resultado utilizable para inspección que aún requiere revisión. Los avisos informativos siguen visibles junto a la comparación. |
| Agregar trazas sin contenido de factura | Distinguir fallos de OCR, de Claude y de validación, medir latencia y entender cuándo se aplicaron las reglas. |
| Agregar facturas variadas y casos adversos | Probar problemas de entrada y errores semánticos que pueden pasar la validación de tipos. |

## Usuarios y funciones

| Función | Quién la usa | Qué recibe y qué entrega |
| --- | --- | --- |
| Extraer una factura | El backend que procesa comprobantes | Recibe `documentText` con el OCR, `providerCuit` resuelto por el cliente de la API, `clientCuit` como dato de contexto y `readAttemptId` para trazabilidad. Devuelve proveedor, fecha, número, moneda, total y líneas como JSON. El lector conserva `clientCuit` en el contrato de entrada. La solicitud al modelo contiene OCR y CUIT del proveedor. |
| Revisar y corregir | La persona que valida facturas en FEX | El ejercicio representa la primera lectura como snapshot `v1` y el resultado aprobado como `v2`. El loader local reproduce cuatro pares en memoria. La interfaz humana, la aprobación y la base productiva quedan a cargo del sistema anfitrión. |
| Aprender del historial | Un operador local o un programador de tareas | `POST /` en el servicio batch indexa la evidencia con cuenta validada. Para la muestra original conserva conteos y un JSON de diagnóstico. El aprendizaje se ejecuta sin API de IA. |
| Aplicar lo aprendido | El backend, en la próxima extracción | El lector valida primero la respuesta de Claude. Después aplica las reglas compatibles con el proveedor y el OCR. La respuesta conserva los mismos campos y tipos. El lector toma la versión publicada en la siguiente extracción. |
| Comprobar disponibilidad | Operación o QA | `GET /health` en ambos servicios responde con `{"status":"ok"}` cuando la aplicación atiende. La salud responde aunque falte la clave de Anthropic o el archivo de reglas. |
| Medir la mejora | QA y equipo de producto | El corpus sintético compara la misma respuesta basal de Claude antes y después de entrenar con otros comprobantes. Mide facturas exactas, campos objetivo y regresiones en controles correctos. |
| Revisar una extracción lado a lado | Una persona que prueba el lector | El comparador local carga el archivo, deja verificar el OCR y compara una única extracción con las reglas recuperadas para la cuenta activa. Los ejemplos muestran el aislamiento entre dos clientes. |
| Observar la revisión | QA u operación | La pantalla agrupa trazas y muestra causas de fallo por etapa. Los fallos de carga o esquema tienen un modal con una acción de recuperación. Un total ausente o contradictorio, una fecha inválida o un CUIT cruzado abren un modal de revisión con la comparación disponible. |

## Cuenta e índice de conocimiento

El snapshot original trae el ID interno de factura, versiones de la lectura y datos fiscales del proveedor. El lector recibe `clientCuit` y `readAttemptId` de quien lo llama. El material disponible no trae una relación validada entre esos datos y un ID de organización o cliente. La integración real debe entregar `organization_id`, `client_id` e `input_id` junto al par aprobado y resolver la cuenta de lectura desde el contexto autorizado.

`knowledge.py` implementa el repositorio simulado en SQLite. Cada registro corresponde a un `input_id` dentro de una organización y un cliente. Guarda evidencia reutilizable de razón social y moneda, con las marcas de moneda reducidas a códigos. El índice compuesto permite buscar por organización, cliente y CUIT del proveedor. Las reglas se emiten únicamente a partir de los pares recuperados dentro de esa búsqueda. Repetir un `input_id` en la misma cuenta actualiza su evidencia.

`retrieve_rules` devuelve reglas estructuradas para el lector y deja disponible la misma recuperación para una futura integración en el prompt de un LLM. La comparación aplica lo recuperado después de la salida basal. La demo usa una base separada y dos clientes simulados. Solo el Cliente A recibe los snapshots de ejemplo. El almacenamiento es local y la búsqueda es por metadatos exactos.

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
    H --> I["Índice SQLite por cuenta y proveedor"]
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
| `mini_reader/knowledge.py` | Índice SQLite y recuperación de evidencia por organización, cliente y proveedor. |
| `mini_reader/review.py` y `mini_reader/review_ui/` | Pantalla local, ejemplos y API de comparación. Reutilizan la extracción basal del lector o validan un JSON pegado. |
| `mini_reader/document_ocr.py` y `mini_reader/ocr_windows.ps1` | Lectura local de documentos con texto, PDF y escaneos. Los archivos de entrada viven en temporales durante la lectura. |
| `mini_reader/review_observability.py` y `mini_reader/review_diagnostics.py` | Registro local de etapas, duración, resultados y avisos sobre la factura. |
| `tests/` y `tests/fixtures/held_out.json` | Pruebas automatizadas y corpus sintético con resultados esperados y basales. |

## Operación

Cada batch incorpora la evidencia de entradas con cuenta completa en una transacción de SQLite. También genera el JSON de diagnóstico de los fixtures originales mediante reemplazo atómico. El lector consulta SQLite por cuenta y proveedor. Una lectura sin cuenta resuelta o sin evidencia elegible conserva la extracción basal.

El lector, el batch y el comparador comparten la ruta del índice SQLite cuando operan sobre la misma evidencia. El comparador y el lector toman la organización y el cliente de la configuración del proceso. La pantalla está pensada para loopback. La demo usa un índice propio con dos clientes ficticios. Para explorar una factura sin hacer una llamada a Claude, el comparador también acepta el JSON basal. La ejecución local crea el esquema del índice cuando recibe correcciones elegibles.

## Validación

La suite actual pasó 19 pruebas. Las 15 facturas del batch cumplieron las comprobaciones de flujo con basales simulados. En el navegador se verificaron los modales de carga, CUIT, esquema y revisión, además de un caso válido y un aviso informativo. La ruta automática se verificó con una respuesta inyectada para comprobar que usa una única invocación del SDK.

La evaluación reutiliza las ocho facturas reservadas para comparar el lector antes y después de indexar los pares de entrenamiento en una cuenta de prueba. Los IDs y números de comprobante de evaluación son distintos de los de entrenamiento. Los controles comprueban moneda local explícita, pesos sin código ISO, un proveedor nuevo y cotización en USD acompañada de un total en ARS.

| Métrica | Basal | Con reglas |
| --- | ---: | ---: |
| Facturas con todos sus campos correctos | 4/8 | 8/8 |
| Nombres de proveedor correctos | 6/8 | 8/8 |
| Monedas correctas | 6/8 | 8/8 |
| Controles correctos | 4/4 | 4/4 |

Los resultados aíslan el efecto de las reglas sobre respuestas simuladas de Claude. Los ocho casos fueron diseñados para comprobar el comportamiento esperado. Para medir precisión en producción hace falta un corpus representativo de OCR real con resultados aprobados y una ejecución con el modelo habilitado. El esquema actual valida tipos y permite formatos de CUIT, fecha y moneda inválidos si llegan como cadenas; la coincidencia de CUIT y las marcas de moneda se comprueban al aplicar las reglas.

Para reproducir la instalación, las pruebas y el uso local, consultá el [README](README.md).

## Roadmap de mejora

| Paso | Entrega | Criterio para darlo por resuelto |
| --- | --- | --- |
| 1. Identidad y procedencia | Validar con el backend cómo resuelve organización, cliente e input para cada snapshot aprobado. Inyectar esos IDs desde un contexto autorizado. | Un reintento mantiene el mismo identificador y una lectura nunca puede recuperar correcciones de otra cuenta. Los registros incompletos quedan fuera. |
| 2. Medir con Claude y facturas reales | Armar un corpus aprobado con OCR real, proveedores cubiertos y proveedores de control. Reservar facturas distintas de las usadas para aprender. | Reportar cobertura, precisión por campo, errores, latencia y regresiones. Cada comparación usa la misma respuesta basal y deja constancia del modelo. |
| 3. Integrar revisión antes de exportar | Pasar de los modales locales a un estado de revisión del sistema anfitrión, con resolución de CUIT, fecha y totales contradictorios por una persona autorizada. | Un caso crítico puede inspeccionarse y solo se exporta después de una revisión registrada. Los avisos informativos conservan el circuito normal. |
| 4. Evaluar conocimiento en el prompt | Recuperar evidencia estructurada por cuenta y proveedor para un experimento controlado de contexto en el LLM. Mantener trazabilidad hasta la corrección aprobada. | Comparar basal, posprocesamiento actual y contexto en el prompt. Adoptar la variante nueva cuando mejore la precisión en el corpus reservado dentro de los límites de latencia y costo acordados. |
| 5. Preparar operación compartida | Versionar reglas, definir rollback y retención, y mover el almacenamiento local a infraestructura compartida si el piloto lo requiere. | Reproducción de resultados por versión, rollback probado y alertas útiles por fallos de OCR, proveedor y validación durante el piloto. |
