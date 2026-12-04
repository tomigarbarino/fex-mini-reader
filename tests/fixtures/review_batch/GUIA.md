# Batch de facturas para FEX

Los 15 documentos son sintéticos y no tienen validez fiscal. Son independientes de los snapshots de aprendizaje. `casos.json` incluye datos de referencia, señales esperadas y una extracción basal simulada para cada documento que se puede comparar.

## Casos

| ID | Situación | Qué revisar |
| --- | --- | --- |
| G01 | Factura ARS completa | Campos de referencia y una línea correctos. |
| G02 | Factura USD explícita | La moneda del comprobante es USD. |
| G03 | Factura EUR explícita | La moneda del comprobante es EUR. |
| G04 | Emisión y vencimiento distintos | Tomar emisión. Conservar las dos líneas. |
| G05 | PDF de imagen | Pasar por OCR y recuperar los mismos campos. |
| A01 | PDF truncado | El cargador debe rechazarlo. |
| A02 | PDF en blanco | La lectura debe informar que no hay texto. |
| A03 | Falta el CUIT del emisor | No elegir automáticamente el CUIT del receptor. |
| A04 | Falta el total | El basal tiene total nulo y se abre el modal de revisión. |
| A05 | Fecha del 31 de febrero | Se abre el modal de revisión con el motivo. |
| A06 | Solo hay signo dólar | La moneda es ambigua. Revisar el código que devuelve el modelo. |
| A07 | ARS con mención de USD | Conservar ARS como moneda del total. |
| A08 | Cantidad por precio no coincide | Señalar la línea y conservar los valores impresos para revisión. |
| A09 | Dos totales impresos | Mostrar el conflicto en el modal. La referencia no elige un total. |
| A10 | Emisor y receptor en orden inverso | El basal simulado toma el receptor. El modal señala la diferencia con el emisor. |

## Probar

En el [comparador local](http://127.0.0.1:8792/), cargá un PDF y confirmá el CUIT del emisor. Podés usar Claude si está configurado o pegar `simulatedBaseline` del caso en **Usar una extracción JSON**. Los casos A01 y A02 se prueban en carga. Para A03, revisá que el comparador pida identificar el emisor. Abrí **Observabilidad local** para ver las trazas.

Desde esta carpeta, con el comparador activo:

~~~powershell
py -3.12 run_batch.py
~~~

La modalidad por defecto prueba los endpoints con JSON simulado, compara campos conocidos y verifica avisos. El control A10 incluye a propósito un campo de referencia incorrecto en el basal; el éxito del flujo consiste en señalarlo. El informe `resultados-locales.json` deja el ID de traza por caso.

Para medir al modelo con una cuenta Anthropic configurada y autorizada:

~~~powershell
py -3.12 run_batch.py --live
~~~

Esta opción envía el OCR y el CUIT confirmado al servicio configurado en el comparador. Puede hacer hasta 12 invocaciones del SDK en esta muestra. Guarda `resultados-claude.json` con el modelo, las diferencias en los campos evaluables y los diagnósticos. Un caso marcado **REVISAR** señala un punto de investigación. Las facturas con referencia incompleta tienen comprobaciones parciales deliberadas.

## Leer las trazas

- **Carga / OCR** ayuda a distinguir PDF roto, documento sin texto y método de lectura.
- **Entrada, Claude y validación** muestran qué requisito, llamada o esquema detuvo la comparación.
- **Comparación** registra si hubo reglas para la cuenta, si se aplicaron y qué avisos semánticos quedaron pendientes.
- La misma traza identifica la carga y la comparación. El registro conserva códigos, tiempos y conteos. El OCR y la factura quedan fuera de la telemetría.
