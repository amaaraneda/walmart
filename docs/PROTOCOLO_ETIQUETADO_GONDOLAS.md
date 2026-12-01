# Protocolo de etiquetado y validación de bajo stock

## Objetivo y decisión

Crear una referencia humana de **ocupación visual por nivel de góndola**. La regla solicitada es avisar cuando la ocupación cae **por debajo** del 30 %; exactamente 30 % no genera aviso. No equivale a inventario físico ni a contar unidades. Hasta validar el sistema con fotografías de las góndolas objetivo, la plataforma debe mantener `occupancy_percent` y `low_stock_alert` sin valor operativo.

## Alcance vigente para la entrega

Desde el 1 de diciembre de 2026, el ensayo de cinco segundos se realiza en el PC de desarrollo. Se usan seis fotografías públicas de escenas distintas con referencias de ancho visible. El umbral exacto se verifica con casos controlados. El criterio de aceptación se define técnicamente para la demo bajo este alcance. Las menciones al PC del Duoc, a la medición física y a la aprobación del cliente en ensayos anteriores registran el alcance original.

## Unidad de análisis

Cada fotografía tiene un `scene_id` estable (tienda, pasillo, cámara y toma original) y uno o más niveles. Cada nivel contiene:

- `roi`: polígono del **frente útil donde podrían exhibirse productos**, delimitado por la geometría visible del nivel. No incluir carteles, etiquetas de precio, soportes, bordes negros, techo de la foto ni espacio libre habitual *sobre* envases bajos. Si el frente útil no puede inferirse, no inventarlo: marcar el nivel `unusable`.
- `gaps`: polígonos de faltantes reales **dentro** de ese frente útil. Un hueco no es una sombra, reflejo, separación normal entre productos o espacio sobre sus tapas. Si el nivel está lleno, usar `gaps: []` después de revisar toda la ROI; nunca dejarlo vacío sólo por omisión.
- `visibility`: `clear`, `occluded` o `unusable`. Los dos últimos se conservan para análisis cualitativo, pero no entran en el indicador ni en la prueba de alertas.

La referencia principal por nivel es **ocupación del ancho frontal**: rasterizar ROI y huecos en resolución original, proyectar ambos sobre el eje horizontal y calcular `100 × (columnas_ROI − columnas_con_hueco) / columnas_ROI`. Los huecos superpuestos no se cuentan dos veces. Se conserva también la ocupación por área como diagnóstico secundario, pero **no** se mezcla con el porcentaje frontal. Esto evita que el aire sobre productos bajos reduzca artificialmente el stock. La alerta de referencia es `ocupación frontal < 30`; exactamente 30 no alerta. Una fotografía con varios niveles produce **una decisión por nivel** y un promedio ponderado por ancho útil; no se toma el porcentaje de la imagen completa. Esta definición es una propuesta operativa para validar con docente/cliente antes de activar avisos.

## Cómo etiquetar

1. Conservar la fotografía original sin aumentos ni recortes, registrar ubicación/cámara/toma y asignar `scene_id`. Fotos consecutivas de la misma escena comparten grupo para la separación. Registrar dimensiones y puntos en la orientación visible una vez aplicada la rotación EXIF, igual que en la API.
2. Marcar todos los niveles visibles y el frente útil de cada uno. Si una región muestra productos de distinta altura, ajustar la ROI al área realmente exhibible; no usar un rectángulo vertical que incluya aire de forma sistemática.
3. Marcar huecos dentro de cada ROI. Revisar con especial atención carteles, áreas sobre productos, superficies reflectantes, extremos de góndola y espacios entre envases.
4. Poner `review_status: reviewed` sólo tras comprobar todos los niveles y huecos. Ante ambigüedad, usar `occluded`/`unusable` y dejar nota externa; no forzar una verdad binaria.
5. Hacer segunda revisión de las fotos cercanas al 30 % y de cualquier desacuerdo entre anotadores. Registrar la decisión consensuada; conservar la anotación original para auditarla.

## Muestreo y partición

Incluir niveles llenos sin huecos (negativos), parcialmente vacíos, justo sobre/debajo del umbral y casi vacíos; variar iluminación, ángulo, familias de envases y tiendas/cámaras disponibles. Las ~60 fotos iniciales pueden servir para el piloto, pero no prueban generalización. Registrar cuántas **escenas independientes** hay realmente.

Asignar `train`, `val` o `test` **por escena original antes de cualquier aumento**. Imágenes derivadas, tomas consecutivas de la misma configuración y versiones recortadas no deben cruzar particiones. Mantener `test` reservado y sin ajustar umbrales con él. Si sólo existe una tienda/cámara, declarar explícitamente esa limitación.

Para guardar una reserva reproducible, el validador puede registrar el identificador de escena, el estado de revisión y las huellas SHA-256 de cada foto y etiqueta de `test`. Una vez anotado el conjunto, se puede cotejar esa reserva al ejecutar la evaluación. Los evaluadores verifican las huellas antes y después y guardan la huella de la reserva en el informe.

El comando de reserva requiere referencias revisadas por defecto. La opción `--allow-drafts` permite registrar un lote exploratorio con estado `draft`. La prueba con siete escenas se guardó en `reserva-lote-nuevo-borrador-v1.json`. También quedó el registro de las 28 fotos y las etiquetas exactas de las comparaciones exploratorias, incluida la corrección de `WA0298`, en `registro-fotos-y-etiquetas-exploratorias-v1.json`. Ambos archivos están en `artifacts/diagnostics/validacion-umbral/`.

## Capturas controladas alrededor del 30 %

Hacer una primera tanda frontal con dos módulos distintos. En cada módulo, fijar la cámara y mantener los mismos límites del frente útil durante toda la tanda. Medir el ancho entre esos límites con cinta y sumar el ancho de los tramos cubiertos por envases. Medir cada tramo una sola vez si dos productos se solapan. Tomar la foto después de medir, con la cinta retirada y ambos límites visibles.

| Ocupación objetivo | Ancho ocupado si el tramo útil mide 1.000 mm | Resultado de referencia |
| --- | ---: | --- |
| 25 % | 250 mm | Bajo stock |
| 30 % | 300 mm | En el límite, sin candidato |
| 35 % | 350 mm | Sobre el límite, sin candidato |

Si es posible, añadir una toma al 29 % y otra al 31 % con el mismo encuadre. Guardar la medida real aunque difiera del objetivo. Las fotos del mismo módulo y configuración de cámara comparten `scene_id`, aunque los productos cambien de posición. Registrar la medición en cada foto y conservar los originales. La tanda controlada comprueba el límite. Para estimar el rendimiento en uso se necesitan también escenas nuevas representativas de la instalación objetivo.

Guardar originales y JSON revisados en `artifacts/diagnostics/validacion-umbral/capturas-controladas/images/` y `annotations/` del mismo directorio. En el [etiquetador local](../tools/stock_annotator/index.html), dibujar el **mismo tramo medido** y los huecos. Completar los campos opcionales de ancho útil y ocupado. El JSON guarda `measured_frontage` con `usable_mm` y `occupied_mm`. Para niveles claros con medición, el evaluador usa la proporción medida como referencia y deja la de los polígonos como diagnóstico. El resultado esperado al 30 % exacto se decide con los milímetros enteros.

Usar un `scene_id` por módulo, mantener el identificador del nivel y el ancho útil en las tres tomas, y declarar las seis fotos en la partición `test`. El control verifica tres archivos revisados diferentes por módulo, uno a cada lado del límite y uno al 30 % exacto. Muestra los resultados medidos para confirmar su cercanía a las metas de 25 % y 35 %.

```powershell
.\.venv\Scripts\python.exe -m backend.validate_stock_annotations artifacts/diagnostics/validacion-umbral/capturas-controladas --controlled-threshold
.\.venv\Scripts\python.exe -m backend.evaluate_stock_threshold artifacts/diagnostics/validacion-umbral/capturas-controladas --output artifacts/diagnostics/validacion-umbral/control-30-principal.json
```

Si se desea registrar y comprobar las mismas entradas para la demo y el candidato, ejecutar los tres comandos con la reserva.

```powershell
$raiz = 'artifacts/diagnostics/validacion-umbral/capturas-controladas'
$reserva = 'artifacts/diagnostics/validacion-umbral/reserva-control-30.json'
.\.venv\Scripts\python.exe -m backend.validate_stock_annotations $raiz --controlled-threshold --reservar-test $reserva
.\.venv\Scripts\python.exe -m backend.evaluate_stock_threshold $raiz --geometry outlines --reservation $reserva --output artifacts/diagnostics/validacion-umbral/control-30-principal.json
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_ancho_rectificado --revisado $raiz --reserva $reserva --salida artifacts/diagnostics/validacion-umbral/rectificacion-control-30-revisado.json
```

## Criterio para activar la alerta

El criterio técnico privilegia avisos confiables para el reponedor y conserva la revisión manual cuando la foto no permite determinar el frente útil. Es una decisión asumida para el proyecto. Para evaluar el sistema se usa la referencia de ocupación por nivel. Las métricas de detección de cajas se reportan por separado.

| Criterio de aceptación técnica | Verificación |
| --- | --- |
| Como máximo un 5 % de falsos avisos | Avisos para niveles con ocupación mayor o igual al 30 %, divididos por todos los niveles revisados desde el 30 %. Resolver las propuestas sin pareja antes de usar esta tasa para habilitar el aviso. |
| Como máximo un 20 % de faltantes omitidos | Niveles bajo el 30 % que quedan sin candidato, incluidas las abstenciones, divididos por todos los niveles revisados bajo el 30 %. Equivale a detectar al menos el 80 % de los faltantes. |
| Regla estricta y revisión ante incertidumbre | Al 30 % exacto no se avisa. Si falta un límite del frente, la foto tiene una oclusión importante, hay dudas sobre un zócalo o el intervalo de ocupación atraviesa el 30 %, el análisis deriva a revisión. |
| Resultado en cinco segundos | Registrar la primera foto, p50 y p95 en caliente desde adjuntar la foto hasta mostrar el resultado en el PC de desarrollo. Registrar aparte el tiempo desde iniciar el servidor. |
| Entrega verificable del aviso | Un perfil de supervisión prepara el aviso en la prueba. El perfil Reponedor lo recibe en la bandeja local, consulta el nivel y puede marcarlo revisado. Activar el envío automático únicamente si se cumplen los criterios anteriores sobre un lote reservado y verificable. |

Reportar siempre los conteos y el número de escenas junto a los porcentajes. Las fotos públicas representan una prueba exploratoria de frentes visibles. Los controles sintéticos verifican por separado la decisión exacta del código. El flujo local de revisión se puede presentar en la demo.

## Resultado con las seis fotos públicas

El lote de Wikimedia Commons contiene seis escenas distintas y 15 niveles anotados como borrador. Doce niveles quedaron bajo el 30 % y tres desde el umbral, incluido uno con referencia visual de 30,4 %. Se excluyeron seis niveles por visibilidad insuficiente. Las fotos y los JSON se reservaron con SHA-256 antes de ejecutar la inferencia. Las seis imágenes son distintas por huella de las 28 del ensayo anterior. La reserva identifica las anotaciones como borradores.

| Configuración | Faltantes detectados de 12 | Faltantes omitidos | Candidatos falsos con pareja | Candidatos sin pareja | Abstenciones |
| --- | ---: | ---: | ---: | ---: | ---: |
| Demo estándar | 1 | 11 | 0 | 0 | 13 |
| Candidato de perspectiva | 1 | 11 | 0 | 0 | 13 |
| Límites y corroboración | 2 | 10 | 0 | 2 | 12 |
| Segmentación con productos en recorte y filtro de piso | 3 | 9 | 0 | 4 | 11 |

Las cuatro propuestas sin pareja de la última variante pertenecen a Intermarché. El detector subdividió el frente que la referencia anotó por nivel completo. No se suman como niveles acertados. La única estimación puntual emparejada tuvo un error de 2,89 pp, insuficiente para generalizar. En el nivel inferior de Rewe, la referencia visual de 24,9 % y el máximo estimado de 10,0 % quedaron bajo el umbral, con una diferencia de 14,9 pp. Los controles de 25 %, 30 % y 35 % dieron propuesta sólo al 25 %.

En Microsoft Edge y el PC de desarrollo Intel Core i5-12600KF, con preparación de modelos al abrir la demo, la primera foto tardó 0,41 s desde adjuntarla hasta mostrar el resultado. El p95 de las otras cinco fue 0,49 s. Desde iniciar el servidor hasta mostrar el primer resultado transcurrieron 4,68 s. También se verificó con `intermarche.jpg` que el aviso de prueba llegara a la bandeja local del reponedor y pudiera marcarse revisado.

**Decisión para la demo.** El aviso operativo sigue desactivado. El candidato con filtro omitió 9 de 12 faltantes, un 75 % frente al máximo técnico de 20 %. El lote tiene sólo tres niveles anotados desde el umbral y cuatro propuestas sin pareja, por lo que la tasa observada de falsos avisos emparejados no permite dar por aprobado ese criterio.

Las fuentes, las anotaciones, la reserva y los reportes están en `artifacts/diagnostics/validacion-umbral/lote-publico-seis-fotos/`.

```powershell
$lote = 'artifacts/diagnostics/validacion-umbral/lote-publico-seis-fotos'
.\.venv\Scripts\python.exe -m backend.validate_stock_annotations $lote --allow-drafts --verificar-reserva "$lote/reserva.json"
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --borradores $lote --reserva "$lote/reserva.json" --veto-recorte --continuidad-piso --salida "$lote/comparacion.json"
$fotos = @(Get-ChildItem "$lote/images" -Filter '*.jpg' | Sort-Object Name | Select-Object -ExpandProperty FullName)
.\.venv\Scripts\python.exe -m scripts.medir_demo_navegador @fotos --preparar-modelos --cpu 'Intel Core i5-12600KF' --port 8774 --output "$lote/latencia-navegador.json"
.\.venv\Scripts\python.exe -m scripts.verificar_aviso_prueba "$lote/images/intermarche.jpg" --preparar-modelos --port 8775 --output "$lote/aviso-reponedor.json" --screenshot "$lote/aviso-reponedor.jpg"
```

## Ensayo con el candidato de productos ampliado

El inventario de las colecciones fuente encontró 1.040 imágenes Shelf, 536 del conjunto Roboflow de huecos, 60 del piloto inicial y 148 de WebMarket y GroZi-120. Son 1.784 archivos de imagen y 1.783 huellas exactas distintas. El total incluye variantes de una misma escena y tareas con etiquetas distintas. Las carpetas procesadas reutilizan imágenes de estas fuentes.

Se ajustó el checkpoint principal en el PC de desarrollo con 734 fotos Shelf y 41 fotos del piloto, todas etiquetadas para productos. Se entrenaron tres épocas a 416 px y se compararon ambos checkpoints a 640 px. El candidato se guardó por separado.

| Medición local | Detector actual | Candidato |
| --- | ---: | ---: |
| mAP50 de productos en las mismas 30 fotos | 82,0 % | 81,1 % |
| mAP50–95 de productos | 35,0 % | 33,6 % |
| Faltantes señalados entre 34 niveles de referencia bajo el 30 % | 3 | 3 |
| Error medio de ocupación sobre los mismos 31 niveles con estimación en ambos | 11,7 pp | 10,9 pp |
| p95 local tras la primera solicitud | 0,443 s | 0,446 s |

El ensayo de ocupación sumó 28 fotos y 83 niveles evaluables en borrador. Incluyó dos tomas adicionales de una misma góndola del conjunto de huecos, agrupadas bajo una sola escena. No aparecieron coincidencias exactas con las 775 imágenes de ajuste. Las referencias necesitan revisión humana y todavía faltan capturas medidas en el equipo y entorno de destino. La decisión técnica es conservar el detector actual porque el candidato mantuvo las omisiones y bajó el desempeño en cajas de producto.

Los reportes están en `artifacts/diagnostics/validacion-umbral/comparacion-productos-ampliado-v1.json` y `comparacion-deteccion-productos-ampliado-v1.json` del mismo directorio. Cuando estén las medidas y referencias revisadas, se puede comparar con ambos checkpoints desde la raíz del proyecto, en el mismo equipo de destino:

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.comparar_candidato_stock --reviewed-root artifacts/diagnostics/validacion-umbral/capturas-controladas --output artifacts/diagnostics/validacion-umbral/comparacion-control-30-revisada.json
```

Repetir con las fotos representativas de la instalación objetivo. Registrar la primera solicitud en un arranque nuevo para cada checkpoint si se necesita comparar arranques en frío. La comparación revisada excluye imágenes de entrenamiento del candidato por SHA-256 y rechaza borradores del conjunto de prueba.

## Diagnóstico de omisiones y separación de módulos

Se reprodujeron las 31 omisiones del ensayo ampliado con la misma entrada de la API. La comparación de contornos usó IoU poligonal mínimo de 0,30 sobre referencias preliminares. En 26 niveles no apareció una banda de estante emparejable en la ruta que confirma faltantes. Cuatro tuvieron una banda con evidencia de hueco insuficiente y uno tenía una propuesta ancha que no superó las condiciones de confirmación. Estos resultados identifican la primera etapa observada que falla en cada caso. Una referencia recortada o con límites ambiguos puede influir en el emparejamiento.

La búsqueda independiente de contornos ahora reconstruye soportes verticales separados por interrupciones cortas. Pasa de 19 a 23 de los 31 niveles omitidos con geometría emparejable y recupera tres tramos de `yonghui` y uno de `huevos_nz`. La demo muestra esos contornos para revisión. La vista más oblicua de `walmart` sigue sin un contorno emparejable. Los 31 casos con fotos, respuestas y evidencia por nivel están en `artifacts/diagnostics/validacion-umbral/diagnostico-31-omisiones/informe.json`.

Se probó alimentar la decisión con la geometría suplementaria, con los pesos actuales y con un candidato de huecos ajustado con 374 fotos Roboflow y 77 imágenes de WebMarket/GroZi convertidas de máscaras a cajas. En las mismas 28 fotos, las cuatro variantes conservaron 3 de 34 faltantes señalados, 46 niveles sin decisión y cero candidatos falsos entre niveles emparejados. El error medio de ocupación fue 13,15 pp en los 34 niveles con estimación puntual. La rectificación con los pesos anteriores tampoco recuperó un faltante emparejable en el ensayo.

El p95 local tras la primera solicitud fue 0,46 s con la ruta actual y 0,68 s con la combinación experimental. Se midió en un Intel Core i5-12600KF mediante el cliente local de FastAPI. La prueba en el equipo de destino sigue pendiente. El límite del 30 % exacto se comprobó en la referencia física y en la lógica de huecos con entradas controladas.

La versión que se recomienda para la demo conserva los dos pesos activos y el refuerzo de contornos informativos. Los candidatos de huecos quedan aislados porque las pruebas no muestran mejora en la decisión de bajo stock. El comparativo por nivel está en `artifacts/diagnostics/validacion-umbral/comparacion-geometria-huecos-v1.json`. La siguiente prueba debe contrastar evidencia de hueco sobre el frente rectificado y reservar las escenas por origen antes de volver a entrenar. Las carpetas de capturas medidas y de referencias humanas nuevas siguen vacías.

Se hizo también un ajuste para imágenes rectificadas. Se prepararon 287 recortes de entreno de 125 escenas y 65 recortes de validación de 26 escenas Roboflow, con una variante por foto base y sin incluir el conjunto de prueba. Se entrenó con los recortes y las 451 imágenes completas de entreno. La inferencia experimental en los recortes de las 28 fotos no aportó candidatos nuevos que cumplieran las reglas de confirmación.

Para separar el rendimiento del detector de las restricciones de la regla, se sustituyeron las predicciones de huecos por las cajas de los polígonos de borrador. Con la geometría nueva y las detecciones de producto reales, 12 de los 31 niveles omitidos superarían la condición de hueco. Otros 11 tienen contorno emparejado pero la combinación del contorno y el hueco anotado no cumple la regla. Los ocho restantes no tienen contorno emparejado. Este resultado contrafactual acota el problema y no constituye una predicción.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.diagnosticar_omisiones
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.evaluar_geometria_y_huecos
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_huecos_de_referencia
```

## Comparación de máscaras dentro del frente rectificado

La prueba solo cuenta columnas con evidencia de vacío en la parte central del nivel. Rectifica la perspectiva, excluye los extremos, descuenta las columnas cubiertas por cajas de producto del mismo nivel y suma tramos disjuntos. Cada tramo debe cubrir al menos el 2 % del ancho rectificado. La salida es un límite experimental sobre la ocupación visible. El redondeo hacia arriba conserva el umbral estricto. Los controles de 29,9 %, 30,0 % y 30,1 % dieron candidato solo al 29,9 %.

| Variante en las mismas 28 fotos y 83 niveles de borrador | Faltantes detectados de 34 | Faltantes omitidos | Abstenciones totales | Falsos positivos emparejados | Candidatos sin pareja | p95 local |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| API actual | 3 | 31 | 46 | 0 | 0 | 0,46 s |
| U-Net original sobre la foto, confianza mínima 0,50 | 5 | 29 | 44 | 0 | 17 | 0,74 s |
| U-Net adaptado sobre la foto, confianza mínima 0,50 | 3 | 31 | 46 | 0 | 10 | 0,73 s |
| U-Net adaptado sobre la foto, confianza mínima 0,70 | 3 | 31 | 46 | 0 | 5 | 0,73 s |
| U-Net adaptado sobre cada recorte, confianza mínima 0,50 | 5 | 29 | 44 | 0 | 15 | 1,12 s |

Las 28 fotos corresponden a 27 identificadores de escena. Se comprobó la identidad de los archivos por SHA-256 y la equivalencia de la línea base con el ensayo anterior en los 83 niveles. Los resultados de esta sección sirven como regresión exploratoria. La prueba formal queda reservada para fotos nuevas por escena y referencias revisadas.

Todas las variantes conservaron las mismas 34 estimaciones puntuales y un MAE de 13,15 pp. Los límites superiores experimentales se registraron por nivel y quedaron fuera del MAE. Las latencias corresponden a solicitudes secuenciales en caliente al endpoint `/api/analyze` con FastAPI TestClient, en Windows 11 Pro, Intel Core i5-12600KF y seis hilos de PyTorch en CPU. Las pruebas locales cumplieron la meta de 5 s. Queda pendiente medir en el equipo de destino.

Las dos variantes con ganancia recuperaron los mismos niveles vacíos en Filipinas y Yonghui. En la inspección de 23 regiones distintas aparecieron tres propuestas fuera del frente útil: el zócalo de `pasta_york` y dos contornos en el marco superior de la foto de cereales `135`. El resto de las propuestas sin pareja incluye tramos sin referencia, por lo que se cuenta por separado. Al insertar las máscaras de borrador sin restar cajas de producto, 8 de los 31 omitidos superarían esta regla, 15 quedarían con evidencia insuficiente y 8 carecen de geometría emparejada. El contrafactual evalúa la regla y los límites del frente con etiquetas disponibles.

**Decisión para la demo.** Conservar la ruta actual y la geometría informativa. Las máscaras recuperan dos casos de borrador pero pueden tratar marcos y zócalos como niveles. La siguiente prueba debe validar primero los límites del frente útil con ejemplos revisados, incluidas repisas oblicuas, marquesinas, marcos y zócalos. Usar escenas distintas para ajuste y prueba. Reservar aparte los dos módulos con medidas al 25 %, 30 % y 35 % y fotos nuevas para validar la decisión. Las carpetas de capturas y de referencias revisadas del proyecto siguen vacías. La alerta automática queda desactivada hasta contar con esa evidencia y con el criterio de aceptación del cliente.

Resultados y evidencia en `artifacts/diagnostics/validacion-umbral/comparacion-mascaras-por-nivel-v1.json` y `revision-mascaras-por-nivel/` del mismo directorio. Repetir desde la raíz del proyecto con los checkpoints históricos de U-Net descritos en [el experimento de huecos](EXPERIMENTO_HUECOS.md).

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_mascaras_por_nivel
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.revisar_candidatos_mascaras
```

## Caras delanteras de repisa como evidencia geométrica

Se probó delimitar el frente entre dos repisas sucesivas. Cada repisa requiere dos bordes cercanos, continuidad lateral y una franja más luminosa entre ambos. El filtro considera la variación de ancho y altura por perspectiva. En las 28 fotos de regresión, la combinación del método actual con esta evidencia pasó de 23 a 24 contornos emparejados entre las 31 omisiones. El nuevo caso corresponde a `izmir_pasta/izquierdo_nivel_2`. La ruta que usa exclusivamente caras de repisa reemplazó los dos marcos erróneos de la foto de cereales `135` por un frente útil emparejado con IoU de 0,867. En la vista oblicua de `walmart` no recuperó los tres niveles de referencia.

Los dos ensayos de la API usaron estas nuevas regiones con el detector actual de cajas de huecos o con el segmentador ajustado sobre recortes. Ambos conservaron los 3 de 34 faltantes, las 46 abstenciones, cero falsos candidatos emparejados y el mismo MAE de 13,15 pp en 34 niveles. El p95 local de la API pasó de 0,45 s a 0,67 s con cajas y a 0,70 s con máscaras. Se mantiene la demo actual. La siguiente hipótesis debe considerar las dos caras de una góndola oblicua por separado y validar los límites laterales del módulo antes de medir huecos.

Los comparativos por nivel se guardaron en `artifacts/diagnostics/validacion-umbral/comparacion-faldones-v1.json` y `comparacion-faldones-api-v1.json` del mismo directorio. Las referencias de este ensayo siguen en borrador.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_faldones_estantes --api
```

## Bordes convergentes en una toma oblicua

El candidato agrupa bordes largos que convergen hacia un punto fuera de la imagen. Descarta bordes cercanos del mismo travesaño y limita los frentes con postes largos que cruzan la mayor parte de la familia. Cada propuesta necesita respaldo de los bordes en el interior del módulo. En la toma oblicua de `walmart` se emparejaron los tres niveles anotados. El buscador combinado pasó de **23 a 26 contornos emparejados** entre las 31 omisiones y de 60 a 63 entre los 83 niveles evaluables.

| Variante en las 28 fotos de borrador | Faltantes identificados de 34 | Faltantes omitidos | Candidatos sin referencia | p95 API local |
| --- | ---: | ---: | ---: | ---: |
| Demo actual | 3 | 31 | 0 | 0,45 s |
| Bordes convergentes con cajas de huecos existentes | 4 | 30 | 0 | 0,64 s |
| Bordes convergentes con máscaras sobre recortes | 4 | 30 | 5 | 0,72 s |

El emparejamiento por polígonos confirmó el candidato adicional en el nivel 4 de `walmart` con IoU aproximado de 0,37. Ambas variantes con ganancia mantienen cero falsos positivos entre niveles emparejados, 45 abstenciones y 13,15 pp de error medio sobre las 34 estimaciones puntuales. El candidato con cajas dio un límite de 10 % sobre un nivel de borrador vacío. Este caso comprueba la decisión experimental sobre un estante casi vacío. Se necesita medir el frente físico, especialmente en niveles oblicuos próximos al 30 %.

Se comprobó además si aparecían cambios fuera del lote anotado. Entre 44 fotos del piloto y 77 variantes de 29 escenas reservadas del conjunto de huecos, la regla geométrica propuso bandas en nueve fotos. Las comparaciones directas de la API en las nueve conservaron las salidas por nivel. En las demás la regla no agregó bandas. Este ensayo de regresión carece de referencias exhaustivas.

**Candidato para terreno.** Priorizar bordes convergentes con cajas de huecos existentes. La demo conserva la ruta actual mientras se hace el contraste con referencias revisadas. En los informes históricos se usaron rectángulos. Para las vistas oblicuas, el evaluador ofrece `--geometry outlines` y compara las geometrías en un plano común. Cuando una predicción solo contiene un rectángulo, el evaluador usa ese rectángulo como contorno. El ensayo mantiene la alerta operativa desactivada.

La evidencia quedó en `artifacts/diagnostics/validacion-umbral/comparacion-perspectiva-v1.json`, `comparacion-perspectiva-api-poligonos-v1.json` y `comparacion-perspectiva-regresion-v1.json` del mismo directorio.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_perspectiva_estantes --api --poligonos --regresion
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_perspectiva_estantes --revisado artifacts/diagnostics/validacion-umbral/capturas-controladas --salida artifacts/diagnostics/validacion-umbral/perspectiva-control-30-revisado.json
```

## Medición del ancho en frentes oblicuos

Un tramo proyectado desde el fondo de un estante ocupa menos píxeles que un tramo del mismo largo situado cerca de la cámara. El candidato rectifica el ancho de las bandas oblicuas añadidas mediante la altura de ambos extremos. Aplica la misma transformación a los huecos y a las cajas de producto que los contradicen. El redondeo hacia arriba y la comparación estricta con 30 % se conservan.

En dos orientaciones sintéticas se probaron 25 %, 30 % y 35 % con geometría y huecos conocidos. El cálculo en píxeles omitió un caso al 25 % y marcó como bajos un 30 % y un 35 %. Tras rectificar, ambos 25 % generaron candidatos y las cuatro tomas de 30 % o 35 % quedaron fuera. Esta prueba aísla la geometría. Para conocer el desempeño sobre fotografías debe repetirse con las capturas físicas medidas.

En el lote exploratorio de 28 fotos, el candidato rectificado conservó cuatro faltantes identificados, cero falsos candidatos emparejados y cero candidatos sin referencia. Otra prueba aplicó la barrera de confianza de los módulos angostos del método anterior a estas bandas y perdió el caso recuperado. La detección de hueco de ese caso tenía confianza aproximada de 0,39, 90 % del ancho rectificado respaldado y cero cajas de producto en el frente. El servidor de validación conserva la regla experimental de exigir un hueco muy ancho y centrado cuando la confianza es moderada. La demostración estándar conserva sus criterios.

Quedó un servidor de validación destinado a ensayos locales en `backend/validation_app.py`. La demostración estándar y el candidato son configuraciones separadas. El paquete Windows de validación incorpora las herramientas para medir ambos en Edge sin instalar Python. Los comandos y los campos a revisar están en [VALIDAR_EN_DUOC.txt](../deploy/VALIDAR_EN_DUOC.txt).

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_ancho_rectificado
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_ancho_rectificado --revisado artifacts/diagnostics/validacion-umbral/capturas-controladas --salida artifacts/diagnostics/validacion-umbral/rectificacion-control-30-revisado.json
```

## Huecos discontinuos y corroboración con segmentación

Se ensayó sumar tramos vacíos respaldados por cajas dentro del mismo nivel. Cada caja debía intersectar el centro del frente y la suma descontó las proyecciones de producto. Las cajas superpuestas se contaron una sola vez. En controles con huecos conocidos, la regla señaló el 29 % y dejó fuera el 30 % exacto y el 31 %. El candidato de bordes convergentes conservó 4 de 34 faltantes al sumar cajas en las 28 fotos con referencias de borrador. Al incorporar contornos adicionales aparecieron seis candidatos sin referencia, todos por cajas individuales. La revisión visual encontró entre ellos una región en el zócalo de `p163`.

Al revisar las 30 omisiones restantes, el emparejamiento con los contornos adicionales dejó cuatro sin una región correspondiente. En 20 no hubo ninguna caja válida dentro del nivel, en cuatro la cobertura resultó insuficiente y en dos una caja débil respaldó más del 70 % del frente. El diagnóstico por foto y nivel quedó en `diagnostico-union-omitidos-v1.json`. La evidencia indica que la suma de cajas tiene poco margen con las detecciones actuales.

Se probó corroborar una caja amplia de confianza baja mediante un modelo de segmentación de huecos sobre el frente rectificado. La decisión usa únicamente la intersección de la caja y los tramos de máscara con evidencia vertical, descontando las cajas de producto. Los dos segmentadores recuperaron el nivel 4 del tramo central de Yonghui. El adaptado dejó dos candidatos sin referencia, en franjas de Yonghui y Walmart. La inspección muestra huecos visibles, pero la delimitación de esos tramos requiere una referencia. El original dejó cuatro sin referencia, incluidos dos tramos de `WA0298` con producto visible en el contorno.

| Variante sobre los mismos 83 niveles de borrador | Detectados de 34 | Omitidos | Falsos candidatos emparejados | Candidatos sin referencia | p95 API local |
| --- | ---: | ---: | ---: | ---: | ---: |
| Demo estándar | 3 | 31 | 0 | 0 | 0,51 s |
| Bordes convergentes | 4 | 30 | 0 | 0 | 0,70 s |
| Bordes convergentes y suma de cajas | 4 | 30 | 0 | 0 | 0,68 s |
| Acuerdo con segmentación adaptada | 5 | 29 | 0 | 2 | 0,94 s |
| Acuerdo con segmentación original | 5 | 29 | 0 | 4 | 0,89 s |
| Segmentación adaptada y apoyo de rieles vecinos | 5 | 29 | 0 | 1 | 0,88 s |

Las variantes con cinco candidatos dejaron 44 abstenciones y conservaron las mismas 34 estimaciones puntuales, con MAE de 13,15 pp. Los tiempos corresponden a CPU local y FastAPI TestClient en caliente. El aumento de detecciones y los candidatos sin referencia se registran por separado. La demo estándar conserva su configuración y la corroboración sigue como experimento.

La variante con apoyo exige que las bandas superior e inferior compartan un borde con el frente propuesto y mantengan límites laterales compatibles. El filtro conserva el nivel recuperado de Yonghui y descarta la propuesta adicional sin referencia de Walmart. En 121 fotos de regresión sin referencias exhaustivas, la segmentación adaptada añadió tres propuestas. El filtro dejó una, en un nivel de `WA0202` distinto del nivel anotado. Entre las dos descartadas estaba el zócalo de `supermarket_019`. En estas 121 fotos el p95 de la API con el filtro fue 1,23 s. La regla con ambos modelos también señaló el 29 % y dejó fuera el 30 % y el 31 % en los controles sintéticos.

Resultados y revisión visual en `comparacion-union-huecos-v1.json`, `comparacion-acuerdo-huecos-v1-interior.json`, `comparacion-acuerdo-regresion-v1-interior.json` y `revision-acuerdo-regresion-01.jpg`, bajo `artifacts/diagnostics/validacion-umbral/`.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_union_huecos
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_acuerdo_huecos
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_acuerdo_huecos --regresion
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_acuerdo_huecos --interior
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_acuerdo_huecos --interior --regresion
```

## Resolución del detector y recorte de cajas en estantes inclinados

Se comparó el detector habitual de huecos a 512 px con una entrada de 896 px y dos recortes de contexto superpuestos. Las cajas de los recortes se trasladaron a coordenadas de la foto y se descartaron las que tocaban el borde artificial. Las variantes conservaron las cuatro detecciones del candidato de perspectiva y dejaron 30 faltantes omitidos en las 28 fotos con referencias en borrador. La entrada de 896 px añadió un falso candidato en `WA0233`. El nivel `medio_izquierdo` tiene una referencia de borrador de 48,1 % y la variante indicó un límite de 13,0 %. Los recortes sobre los contornos con soporte de niveles vecinos añadieron tres candidatos sin referencia.

Un segundo ensayo permitió recortar cajas de confianza al menos 0,50 a su intersección con la línea central de un frente oblicuo. Los controles sintéticos señalaron el 29 % exacto y dejaron fuera el 30 % y el 31 %. En las mismas fotos, el recorte conservó cuatro detecciones y añadió una propuesta sin referencia. Al ampliar los contornos, aparecieron cuatro propuestas sin referencia y se mantuvieron las cuatro detecciones. Se conserva la configuración publicada del portable r2 y la variante de corroboración con segmentación sigue como experimento.

En `WA0233` el frente propuesto empieza cerca del hueco y deja fuera productos del extremo izquierdo. La revisión con ambos contornos está en `revision-huecos-multiescala-WA0233.jpg`. Los detalles por foto y nivel están en `comparacion-huecos-multiescala-v1.json` y `comparacion-huecos-linea-central-v1.json`, bajo `artifacts/diagnostics/validacion-umbral/`.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_huecos_multiescala
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_huecos_multiescala --linea-central
```

## Separación de módulos dentro de un frente

El ensayo de límites laterales exige que un mismo divisor aparezca entre dos módulos en al menos tres niveles. Cuando un contorno cruza ese divisor y coincide en altura con los frentes de ambos lados, se reemplaza por los frentes corroborados. Los frentes existentes con un nivel estrecho ya delimitado conservan prioridad sobre propuestas superpuestas. La regla deja intactos los contornos parciales cuando faltan apoyos laterales.

En `WA0233`, el frente de la prueba a 896 px cortaba productos a la izquierda y cruzaba el divisor. Al evaluar por separado los dos módulos delimitados, desapareció el falso candidato. También se eliminaron dos propuestas duplicadas de `WA0298`. En las 28 fotos de borrador, las variantes de límites con 512 y 896 px conservaron cuatro faltantes detectados de 34 y dejaron una propuesta adicional sin referencia, correspondiente a otro tramo de `WA0298`.

La comparación con los dos contornos aparece en `revision-limites-modulo-WA0233.jpg`. Los resultados por nivel están en `comparacion-limites-modulo-v2.json`, bajo `artifacts/diagnostics/validacion-umbral/`.

Al combinar la separación de módulos con la corroboración por segmentación adaptada, se conservaron cinco faltantes detectados de 34, 29 omisiones y 44 abstenciones. Quedaron dos candidatos sin referencia, uno en Yonghui y otro en `WA0298`. El p95 local en la API fue 1,05 s. La comparación con la demo y con el candidato de perspectiva está en `comparacion-limites-combinados-v1.json`. El método combinado queda como experimento hasta contar con referencias revisadas.

En las 121 fotos de regresión, el ajuste lateral conservó las nueve propuestas de la corroboración y agregó una en `WA0298` con un límite de 17,0 %. Esa foto ya estaba en la comparación de borrador. El barrido contiene cinco archivos idénticos al lote exploratorio y diez variantes de sus escenas de origen. Entre las 106 fotos restantes no hubo propuestas adicionales respecto de la corroboración. El p95 local de la API fue 1,48 s. Los resultados y el cruce de las entradas se guardaron en `comparacion-limites-combinados-regresion-v1.json` y `solapamiento-regresion-limites-v1.json`.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_limites_de_modulo
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_limites_de_modulo --combinado
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_limites_de_modulo --regresion
```

El mismo comparativo acepta una carpeta de fotos revisadas. Se puede cotejar la reserva con las huellas de las fotos y etiquetas.

```powershell
$raiz = 'artifacts/diagnostics/validacion-umbral/capturas-controladas'
$reserva = 'artifacts/diagnostics/validacion-umbral/reserva-control-30.json'
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_limites_de_modulo --revisado $raiz --reserva $reserva --salida artifacts/diagnostics/validacion-umbral/limites-combinados-revisado.json
```

## Diagnóstico de máscaras con el frente conocido

Se repitió la comparación en los 83 niveles claros de 28 fotos ya anotadas como borrador. Para aislar el segmentador se entregó el cuadrilátero anotado al diagnóstico y se evaluaron tres entradas por modelo: foto completa, cuatro ventanas solapadas y un recorte rectificado de cada nivel. El cálculo reaplicó la misma regla de tramos de vacío, con confianza de 0,60 y sin descontar cajas de productos. Los polígonos anotados se usaron para comprobar qué tramos predichos correspondían a huecos. La demo sigue localizando los frentes automáticamente.

| Entrada | Original, faltantes respaldados de 34 | Adaptado, faltantes respaldados de 34 | Original, candidatos falsos de 49 | Adaptado, candidatos falsos de 49 |
| --- | ---: | ---: | ---: | ---: |
| Foto completa | 4 | 1 | 2 | 0 |
| Ventanas solapadas | 8 | 2 | 2 | 0 |
| Recorte rectificado | 16 | 6 | 3 | 1 |

Se contó un faltante respaldado si el nivel seguía bajo el 30 % al conservar únicamente las columnas predichas que coincidían con la máscara de referencia. El original con recorte respaldó 13 de las 29 omisiones del candidato combinado. Siete de esos 13 niveles ya tenían un contorno emparejado en el diagnóstico geométrico anterior. Los otros seis requieren además localizar mejor el frente. La máscara anotada, por sí sola, permite aplicar esa regla en 33 de los 34 faltantes. En el nivel 2 de `p163`, la referencia por proyección sobre la imagen fue 25,9 % de ocupación y la regla conservadora aplicada a la máscara rectificada dio un máximo de 41,2 % de ocupación. La comparación cerca del umbral sigue requiriendo medidas físicas.

En el Test publicado de 59 fotos con máscaras de huecos, la inferencia en foto completa obtuvo un IoU de píxeles de 0,678 con el modelo original y 0,720 con el adaptado. Las ventanas elevaron el recall de píxeles de ambos modelos y redujeron el IoU a 0,564 y 0,668, respectivamente. El cruce por huella encontró seis fotos compartidas entre los 28 borradores y las particiones del dataset público, cinco de ellas en Test. Los dos conjuntos aportan diagnósticos distintos con ese solapamiento.

Se ensayó descontar del ancho de hueco las columnas cubiertas por los productos detectados. Con cajas desde 0,25 se descartó un candidato falso y se perdieron dos faltantes respaldados. Quedaron **14 de 34** y **dos candidatos falsos de 49**, en `pasta_york` y `WA0119`. Usar cajas desde 0,50 mantuvo los 16 faltantes respaldados y los tres candidatos falsos. El recorte con el modelo original se mantiene experimental.

Las salidas por nivel, los pesos identificados por huella y el detalle por origen están en `artifacts/diagnostics/validacion-umbral/diagnostico-mascaras-frente-conocido-v1.json`.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.evaluar_mascaras_frente_conocido
```

## Segmentación directa sobre frentes automáticos

El ensayo aplica el segmentador original a cada frente rectificado extraído de la foto completa. Conserva las decisiones de la variante de límites y corroboración, descuenta las columnas de los productos detectados y exige rieles compartidos con un nivel arriba y otro abajo. Cada propuesta adicional conserva un máximo estimado de ocupación y se deriva a revisión. En este ensayo se usan anotaciones de borrador para comparar las salidas.

En 28 fotos, la máscara por sí sola dio un máximo menor al 30 % en 44 de los 246 frentes evaluados. Quedaron 41 después de descontar las cajas de producto y 21 después de exigir rieles vecinos, antes de reconciliar con las otras decisiones de la API. En el resultado final se emparejaron correctamente **10 de 34** faltantes, cinco más que el ensayo combinado anterior. El diagnóstico con el recorte conocido había encontrado evidencia de huecos en 13 de las 29 omisiones del ensayo combinado.

Las láminas `revision-segmentacion-automatica-v1/frentes-01.jpg` a `frentes-03.jpg` muestran las 18 propuestas sin pareja. Algunas corresponden a frentes aparentemente vacíos que quedaron fuera de las anotaciones originales, por ejemplo en Yonghui. También hay contornos con perspectiva o límites laterales débiles. En `WA0298`, la propuesta 17 cubre paquetes rojos que la detección global omitió. El segundo ensayo intenta excluir esas columnas al ejecutar el detector de productos en el recorte. Se aplica cuando los dos extremos del frente tienen alturas que difieren como máximo por un factor de dos. En frentes con más deformación se mantiene la detección en la foto completa.

| Configuración, 83 niveles anotados | Faltantes detectados de 34 | Faltantes omitidos | Falsos candidatos con pareja | Candidatos sin pareja | Abstenciones |
| --- | ---: | ---: | ---: | ---: | ---: |
| Demo | 3 | 31 | 0 | 0 | 46 |
| Límites y corroboración | 5 | 29 | 0 | 2 | 44 |
| Segmentación directa | 10 | 24 | 0 | 18 | 39 |
| Segmentación directa con detección de productos en el recorte | 10 | 24 | 0 | 15 | 39 |

La segunda pasada eliminó la propuesta de los paquetes rojos en `WA0298` y dos propuestas en regiones sin etiqueta de `yonghui` y `huevos_nz`. Conservó los diez niveles emparejados. Las 34 estimaciones puntuales mantuvieron un MAE de 13,15 puntos porcentuales. La API de esta última variante tardó 1,60 s en p95 en caliente en el PC de desarrollo. La meta de cinco segundos corresponde a la prueba completa en navegador y en el PC de destino.

En la regresión de 121 fotos sin etiquetas, esta variante conservó las 10 propuestas del ensayo combinado y agregó 23. De estas, 21 se reparten entre 12 fotos fuera del solapamiento conocido con los borradores. La revisión visual ubicó 16 de las 23 propuestas nuevas sobre piso o cruzando el zócalo. Ocho corresponden a dos versiones de la escena `WA0261`. Otras cinco requieren corregir el frente o la presencia de productos. Las dos restantes, en `WA0239` y una variante de `WA0298`, muestran huecos plausibles y requieren anotación del ancho útil. El p95 en caliente de esta regresión de API fue 2,05 s.

El filtro de continuidad examina líneas oblicuas dentro del ancho útil que atraviesan el borde inferior del frente y siguen por debajo. En las mismas 121 fotos descartó 13 de las 16 propuestas que la revisión había situado sobre piso o zócalo. Las propuestas bajaron de 33 a 20. Se conservaron las 10 propuestas del ensayo combinado y quedaron tres propuestas vinculadas con el piso, en `WA0131`, `WA0202` y `WA0261`. En las 28 fotos anotadas se conservaron los 10 faltantes detectados y las abstenciones. En los controles, una línea que terminaba dentro del frente conservó la propuesta y una que seguía por debajo la descartó. El p95 local de la API fue 1,48 s en las 28 fotos y 2,03 s en la regresión.

**Decisión para la demo.** Mantener la versión actual con el aviso operativo desactivado. El experimento deja 24 faltantes omitidos de 34 y la revisión todavía identifica piso como frente en tres regiones del lote de regresión. El criterio de aceptación y la validación de campo siguen pendientes.

Los reportes por nivel y foto están en `comparacion-segmentacion-automatica-v1.json`, `comparacion-segmentacion-automatica-veto-recorte-v1.json` y `comparacion-segmentacion-automatica-veto-recorte-regresion-v1.json`. Las 23 propuestas nuevas y su inspección visual figuran en `revision-segmentacion-automatica-regresion-v1/`.
Las dos ejecuciones con el filtro están en `comparacion-segmentacion-automatica-piso-veto-recorte-v1.json` y `comparacion-segmentacion-automatica-piso-veto-recorte-regresion-v1.json`.

Los controles sintéticos señalaron el 25 % y el 29 %, y quedaron fuera el 30 %, el 31 % y el 35 %. Se verificó además que se omita un tramo sin un nivel vecino a cada lado y que una detección de producto en el recorte pueda cancelar una propuesta. La ejecución con reserva se probó con un caso artificial marcado al 30 %. Un cambio en su etiqueta después de la reserva fue rechazado. Esos controles verifican el programa y la regla. La medición en góndolas del entorno objetivo sigue pendiente.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --veto-recorte
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --veto-recorte --regresion
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --veto-recorte --continuidad-piso
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --veto-recorte --continuidad-piso --regresion
```

## Módulos angostos y confirmación física del canto

Se buscó geometría adicional en ventanas del 55 % y 70 % del ancho de la foto completa. Cada frente adicional debía reaparecer con ambos tamaños. Se descartaron contornos que terminaban junto a un borde artificial de la ventana. Al trasladar sus coordenadas se conservan las pendientes de los rieles y se analiza la foto completa sin intervención.

La variante de bordes admite un único nivel vecino cuando los dos segmentadores coinciden en suficientes columnas de hueco. En los recortes nuevos, la segunda detección de productos confirma cajas de baja confianza cuando las dos cajas coinciden. La detección sobre la foto completa y el descarte de piso siguen aportando sus propias comprobaciones.

| Lote y versión | Faltantes detectados | Omitidos | Falsos candidatos con pareja | Sin pareja |
| --- | ---: | ---: | ---: | ---: |
| Primer lote público, segmentación anterior | 3 de 12 | 9 | 0 | 4 |
| Primer lote público, ventanas con rieles en ambos lados | 3 de 12 | 9 | 0 | 4 |
| Primer lote público, ventanas con corroboración de bordes | 6 de 12 | 6 | 0 | 6 |
| Primer lote público, confirmación posterior del canto | 6 de 12 | 6 | 0 | 5 |
| Segundo lote público reservado, segmentación anterior | 3 de 8 | 5 | 0 | 9 |
| Segundo lote público reservado, ventanas con corroboración de bordes | 3 de 8 | 5 | 0 | 13 |
| Segundo lote público, diagnóstico posterior del canto | 3 de 8 | 5 | 0 | 10 |

La corroboración recuperó el nivel medio de Morrisons y dos niveles angostos de Tesco en el primer lote. El segundo lote de seis escenas se reservó antes de inferir con el candidato. Sus anotaciones permanecen en borrador. La revisión de propuestas sin pareja encontró tres regiones en Lidl sobre un respaldo sin repisas. Otras propuestas quedaron sobre partes de un mismo nivel o sobre niveles de congeladores sin anotación.

Se agregó después una prueba del canto para las propuestas de segmentación directa. Busca dos cambios opuestos de luminosidad cerca del carril inferior rectificado, separados en altura y presentes en al menos una quinta parte del ancho central muestreado. Un control sin canto se descarta. En un segundo control, añadir una franja con dos bordes permite reconocerlo. El lote reservado original ya se había inspeccionado al incorporar este filtro, por lo que la comparación posterior con el canto se interpreta como diagnóstico.

El canto descartó los tres contornos sobre el respaldo de Lidl y uno en un tramo parcial de `paper`. Apareció una propuesta alternativa de congeladores tras descartar un contorno superpuesto. Se conservaron las tres detecciones respaldadas del segundo lote. En ambos lotes, cinco de las once omisiones finales quedaron sin un contorno emparejable, cinco tenían contorno con evidencia de hueco insuficiente en la máscara y una quedó con discrepancia entre las máscaras. El próximo ajuste debe mejorar la segmentación de huecos y la detección de los frentes útiles. El aviso automático permanece desactivado.

En la regresión de 28 fotos, la última variante detectó 12 de 34 faltantes, frente a 10 de 34 con el filtro de piso anterior. Agregó un falso candidato emparejado en `WA0233`. La ventana delimitó 108 píxeles de ancho donde la referencia cubría 268. El máximo estimado en ese subtramo fue 11,2 % y la referencia del frente era 54,65 %. Las propuestas sin pareja pasaron de 15 a 38. El p95 local de la API fue 6,78 s y ocho solicitudes superaron los 5 s. Se conservan los pesos y la ruta de la demo. Antes de reutilizar ventanas para decidir ocupación hace falta confirmar los extremos del módulo con evidencia física y reducir el coste de búsqueda repetida.

El comparativo de la regresión está en `artifacts/diagnostics/validacion-umbral/comparacion-segmentacion-automatica-canto-bordes-ventanas-piso-veto-recorte-v1.json`.

```powershell
$lote = 'artifacts/diagnostics/validacion-umbral/lote-publico-reserva-ventanas'
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --borradores $lote --reserva "$lote/reserva.json" --salida "$lote/comparacion-ventanas-bordes.json" --veto-recorte --continuidad-piso --frentes-por-ventanas --corroborar-bordes
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --borradores $lote --reserva "$lote/reserva.json" --salida "$lote/comparacion-ventanas-canto.json" --veto-recorte --continuidad-piso --frentes-por-ventanas --corroborar-bordes --confirmar-canto
```

## Ancho corroborado del módulo y reutilización de líneas

Cuando la foto completa muestra un divisor compartido en tres alturas distintas, se conservan ambos módulos completos como referencias geométricas. Si una ventana propone un tramo que cae dentro del mismo nivel y pierde más de una quinta parte del ancho del módulo corroborado, ese tramo se deriva a revisión. El cálculo conserva el ancho completo del módulo cuando ese frente se puede analizar. Un módulo angosto con sus propios límites corroborados conserva su ancho.

Esta regla descartó en `WA0233` el recorte de 108 px que se estaba usando como si fuera el frente del módulo. El frente automático completo abarca 262 px. En ese frente el cálculo de la máscara después de descontar las cajas de productos dio 58,4 % como límite experimental y no generó candidato. La regla también descartó un recorte parcial de Yonghui. Al analizar su módulo completo, los tramos de hueco del segmentador sólo permitían un límite de 49,0 %. Una prueba de segmentación en dos recortes internos, proyectada de vuelta sobre el ancho completo, bajó ese límite como máximo a 44,6 % y no entró en el candidato.

Para reducir tiempo, la variante comprueba primero los rieles vecinos, el piso y el canto cuando es posible. Luego se probó obtener las líneas y el gradiente una vez por foto y recortarlos para las ventanas. La búsqueda de geometría completa y oblicua también reutiliza esa evidencia. El p95 del paso de ventanas pasó de 1,74 s a 0,42 s con líneas compartidas. Los controles preservaron las coordenadas después del recorte y la decisión de alerta estrictamente bajo el 30 %.

| Variante sobre las 28 fotos | Faltantes detectados de 34 | Omitidos | Falsos candidatos con pareja | Propuestas sin pareja | Abstenciones | p95 API |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ventanas y canto | 12 | 22 | 1 | 38 | 38 | 6,78 s |
| Ancho de módulo y geometría primero | 11 | 23 | 0 | 37 | 40 | 3,01 s |
| Ancho de módulo con líneas compartidas | 10 | 24 | 0 | 25 | 39 | 1,67 s |

La variante de líneas compartidas detectó 5 de 12 faltantes en el primer lote público y 3 de 8 en el segundo. Dejó cinco y ocho propuestas sin pareja, respectivamente. En la regresión, el MAE de las 34 coincidencias con estimación puntual fue 13,15 pp. Los límites experimentales sobre ocupación se conservan por separado. Los resultados cumplen el umbral local de tiempo de la API, pero la detección de faltantes sigue por debajo del criterio técnico, por lo que el aviso automático permanece desactivado.

Los informes por nivel están en `comparacion-modulos-geometria-primero-v1.json` y `comparacion-modulos-lineas-compartidas-v1.json`. Los lotes públicos tienen sus propios `comparacion-modulos-lineas-compartidas.json` y manifiestos de reserva.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --veto-recorte --continuidad-piso --frentes-por-ventanas --corroborar-bordes --confirmar-canto --confirmar-modulo --geometria-primero --lineas-compartidas --salida artifacts/diagnostics/validacion-umbral/comparacion-modulos-lineas-compartidas-v1.json
```

### Medición del candidato en Edge

Se subieron las mismas 28 fotos en el mismo orden con Microsoft Edge en el PC de desarrollo Intel Core i5-12600KF. Cada variante inició su propio servidor local con preparación de modelos. El navegador cotejó el estado visible de cada resultado con la API. La variante de líneas compartidas coincidió con el ensayo de API en las 28 decisiones por foto. El aviso operativo siguió desactivado.

| Variante | Primera foto hasta resultado | Desde iniciar el servidor hasta el primer resultado | p95 en caliente |
| --- | ---: | ---: | ---: |
| Demo estándar | 1,34 s | 4,20 s | 0,66 s |
| Candidato con líneas compartidas | 1,53 s | 7,01 s | 1,87 s |

El candidato cumplió el plazo desde adjuntar la foto en las 28 solicitudes. El arranque completo hasta el primer resultado tardó más de cinco segundos. La combinación de 24 faltantes omitidos, 25 propuestas sin pareja y el tiempo de arranque mantiene el candidato en evaluación. Los informes por foto son `latencia-navegador-base-modulos-v1.json` y `latencia-navegador-modulos-lineas-v1.json`.

```powershell
$base = 'artifacts/diagnostics/validacion-umbral'
$registro = Get-Content "$base/registro-fotos-y-etiquetas-exploratorias-v1.json" -Raw | ConvertFrom-Json
$fotos = @($registro.images | ForEach-Object { $_.image })
.\.venv\Scripts\python.exe -m scripts.medir_demo_navegador @fotos --candidato-modulo-rapido --preparar-modelos --cpu 'Intel Core i5-12600KF' --port 8778 --output "$base/latencia-navegador-modulos-lineas-v1.json"
.\.venv\Scripts\python.exe -m scripts.medir_demo_navegador @fotos --preparar-modelos --cpu 'Intel Core i5-12600KF' --port 8779 --output "$base/latencia-navegador-base-modulos-v1.json"
```

## Ajuste del segmentador con frentes anotados

Se ajustó U-Net con 59 recortes de frente y se seleccionó la época usando otros 24. Las escenas se separaron antes del ajuste, incluidas las variantes del mismo original. Las referencias estaban en borrador. La pérdida combina máscara de hueco dentro del frente y concordancia por columnas centrales. Se mezclaron máscaras públicas de entrenamiento para conservar evidencia de las fotos completas. Las dos reservas de seis escenas se cotejaron por huella antes y después del ajuste. Las doce fotos de prueba quedaron fuera del entrenamiento y de la selección de época.

Se eligió la época seis del ajuste con normalización adaptable. En desarrollo, el IoU de máscara pasó de 0,449 a 0,478 y el error de ancho pasó de 12,48 a 16,16 pp. El ensayo con normalización fija obtuvo un error de 24,22 pp en su mejor época según el criterio de selección.

| Lote reservado | Original con frente conocido | Ajustado con frente conocido | Original desde foto completa | Ajustado desde foto completa |
| --- | ---: | ---: | ---: | ---: |
| Primer lote | 9 de 12 | 10 de 12 | 5 de 12 | 3 de 12 |
| Segundo lote | 4 de 8 | 5 de 8 | 3 de 8 | 3 de 8 |

Con la geometría anotada, el error de ancho bajó de 11,62 a 7,34 pp en el primer lote y de 23,16 a 15,35 pp en el segundo. En la API se mantuvieron las mismas reglas de geometría y se cambió sólo el checkpoint que segmenta el frente. En Intermarché el nuevo modelo dejó el máximo estimado en 37,7 % dentro del contorno automático. En Tesco, la corroboración entre máscaras dejó un máximo de 32,6 %. Ambos niveles habían generado candidatos con los pesos anteriores. Los candidatos sin pareja pasaron de 13 a 16 entre los dos lotes. Se conserva el detector anterior en la demo y el aviso automático sigue desactivado.

Los datos de entrenamiento, particiones y evaluación de frentes conocidos están en `artifacts/candidates/gap-frentes-v1/`. Los informes `comparacion-mascara-ajustada-v1.json` quedaron junto a las dos reservas.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.entrenar_mascaras_por_frente --epochs 6
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.entrenar_mascaras_por_frente --solo-evaluar --threads 2
$lote = 'artifacts/diagnostics/validacion-umbral/lote-publico-seis-fotos'
$pesos = 'artifacts/candidates/gap-frentes-v1/gap-unet.pt'
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.probar_segmentacion_automatica --borradores $lote --reserva "$lote/reserva.json" --salida "$lote/comparacion-mascara-ajustada-v1.json" --veto-recorte --continuidad-piso --frentes-por-ventanas --corroborar-bordes --confirmar-canto --confirmar-modulo --geometria-primero --lineas-compartidas --pesos-mascara $pesos
```

### Máscaras adicionales de Grocery Products

Se importaron 305 pares, 184 de entrenamiento y 121 de prueba, con la revisión del repositorio fijada en `fuente.json`. El proceso verificó los identificadores de Git, redujo las fotos a un máximo de 768 px y conservó las dimensiones y valores binarios de cada máscara. El cruce perceptual no encontró pares con distancia de cuatro bits o menos entre las particiones publicadas. En la muestra visual hay máscaras que incluyen aire sobre envases y estructuras de la góndola. Estas anotaciones sirven para segmentación de huecos en foto completa y requieren una referencia de frente útil para evaluar la decisión de stock. [Conjunto publicado por Santra, Ghosh y Mukherjee](https://github.com/gapDetection/gapDetectionDatasets)

En las 121 máscaras de prueba, los pesos original, adaptado y ajustado por frente obtuvieron IoU de 0,476, 0,484 y 0,355, respectivamente. El ajuste que mejoró la estimación en recortes conocidos perdió cobertura de huecos en fotos completas. Esta colección aún no se usó para entrenar los checkpoints comparados. Quedó disponible localmente para el siguiente candidato. El informe es `comparacion-grocery-products-sin-ajuste-v1.json` y la muestra anotada, `grocery-products-muestra-alineacion-v1.jpg`.

```powershell
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.descargar_mascaras_grocery_products
.\.venv\Scripts\python.exe -m artifacts.diagnostics.validacion-umbral.auditar_grocery_products --evaluar-segmentadores
```

## Tiempo desde la carga hasta la visualización

El ensayo de navegador abre una instancia nueva de la demo en un puerto local, entra con el perfil de reponedor, adjunta la foto, inicia el análisis y espera a que se muestre la imagen del resultado. También contrasta el mensaje de posible bajo stock con la respuesta de la API y comprueba que la alerta operativa sigue desactivada.

Con 28 fotos en Microsoft Edge sin interfaz, Windows 11 Pro e Intel Core i5-12600KF, el arranque del servidor hasta estar disponible tardó 1,51 s. El primer análisis tras arrancar tardó 3,11 s y el p95 en caliente fue 0,65 s. Se mostraron candidatos de revisión en las dos fotos que contienen los tres niveles señalados. El registro por foto está en `artifacts/diagnostics/validacion-umbral/latencia-navegador-desarrollo-v1.json`. Para cerrar la meta de 5 s, ejecutar la prueba en el PC de destino con las fotos reservadas.

La copia portable de validación se probó con su propio Python y Edge en el mismo PC de desarrollo. En las mismas 28 fotos, la demo dio **9,06 s** en el primer análisis y **1,43 s** de p95 en caliente. El candidato dio **6,15 s** y **1,54 s**, respectivamente. Ambas configuraciones superaron los cinco segundos para la primera foto. Las 27 cargas posteriores de cada configuración quedaron dentro del plazo. Las salidas mantienen la alerta operativa desactivada.

Una ejecución instrumentada aparte encontró 3,26 s en el primer uso del detector principal dentro de una solicitud de 3,91 s. En la solicitud siguiente, el mismo detector tardó 0,08 s. Este perfil se midió con TestClient y sirve para identificar la carga diferida como una contribución al arranque. La experiencia en navegador requiere su propia medición.

Registros en `latencia-portable-demo-v1.json`, `latencia-portable-candidato-v1.json` y `perfil-arranque-portable-v1.json` bajo `artifacts/diagnostics/validacion-umbral/`. El ZIP para ejecutar la validación en otro equipo Windows está en `artifacts/portable/GondolaVision_MVP_Windows_x64_2026-12-01-validacion.zip` con su SHA-256 al lado.

### Preparación de modelos durante la apertura de la demo

La versión portable r2 libera la página y comienza a preparar los modelos en segundo plano. La API expone el estado en `/api/health`. Se midieron procesos nuevos con y sin preparación sobre las mismas 28 fotos, en el PC de desarrollo con el runtime de la copia portable y Microsoft Edge.

| Configuración | Primera foto hasta resultado | Desde iniciar el servidor hasta el primer resultado | p95 en caliente |
| --- | ---: | ---: | ---: |
| Demo con carga al solicitar el análisis | 3,52 s | 6,34 s | 0,71 s |
| Demo con preparación en segundo plano | 2,07 s | 4,88 s | 0,68 s |
| Candidato con carga al solicitar el análisis | 3,53 s | 6,24 s | 0,87 s |
| Candidato con preparación en segundo plano | 2,33 s | 5,29 s | 0,85 s |

Los valores, contornos, detecciones y candidatos por nivel coincidieron en ambos pares. La espera desde el inicio se midió por separado para incluir la apertura del navegador y el acceso al perfil. La preparación mantiene desactivada la alerta automática. El traspaso de un aviso de prueba al perfil Reponedor se verificó nuevamente con la preparación habilitada.

Los informes por foto son `latencia-precarga-completa-*-v1.json` y `aviso-prueba-precarga-r2.json` en el directorio de diagnóstico. El paquete actualizado está en `artifacts/portable/GondolaVision_MVP_Windows_x64_2026-12-01-validacion-r2.zip`. Para reproducir el contraste con el mismo runtime en el equipo de destino, usar las instrucciones de [VALIDAR_EN_DUOC.txt](../deploy/VALIDAR_EN_DUOC.txt).

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
$fotos = @(Get-ChildItem -LiteralPath 'ruta\a\imagenes-reservadas' -File | Select-Object -ExpandProperty FullName)
.\.venv\Scripts\python.exe scripts/medir_demo_navegador.py @fotos --output artifacts/diagnostics/validacion-umbral/latencia-navegador-destino.json
```

## Aviso de reposición en modo de prueba

Al detectar un candidato respaldado con un límite de ocupación estrictamente menor que 30 %, la API devuelve un aviso para simular la revisión. En la demo, Supervisor o Administrador técnico puede pulsar **Preparar aviso de prueba** en el resultado. En esa misma pestaña, el perfil Reponedor encuentra el aviso en **Resumen → Avisos de reposición**, consulta la foto de origen por su nombre y ve los niveles y su ocupación máxima estimada. Puede pulsar **Marcar revisado**. El estado de prueba sobrevive al cambio de perfil y a una recarga de la pestaña.

La bandeja usa exclusivamente almacenamiento de sesión del navegador. La API mantiene `low_stock_alert: null` y la alerta automática desactivada. Los controles con geometría y detecciones conocidas verifican 25 %, 30 % exacto, 35 % y ausencia de evidencia. Se usa también una foto real del lote exploratorio para probar el traspaso entre perfiles. El archivo `aviso-prueba-navegador-v1.json`, en el directorio de diagnóstico, registra los casos y la revisión en una vista móvil.

La repetición con las mismas 28 fotos y la bandeja incorporada dio 3,07 s para el primer análisis y 0,72 s de p95 en caliente en el PC de desarrollo. Las fotos con candidatos visibles coincidieron con las del ensayo anterior. El registro actualizado se guarda en `latencia-navegador-aviso-prueba-v1.json`.

```powershell
.\.venv\Scripts\python.exe -m scripts.verificar_aviso_prueba artifacts/diagnostics/validacion-umbral/lote-nuevo-reservado/images/izmir_pasta.jpg --output artifacts/diagnostics/validacion-umbral/aviso-prueba-navegador-v1.json
```

## Formato local

Ver [estructura y ejemplo](../data/stock_ground_truth_v1/README.md). Cada JSON en `annotations/` corresponde a una imagen en `images/`; `split` y `scene_id` son obligatorios. Validar con `python -m backend.validate_stock_annotations data/stock_ground_truth_v1`. El ejemplo sintético no forma parte del conjunto medido.

## Ejecución de la evaluación

```powershell
python -m backend.evaluate_stock_threshold data/stock_ground_truth_v1 --output artifacts/diagnostics/validacion-umbral/test-principal.json
```

El comando usa el detector principal y el endpoint de la demo con el umbral del 30 %. Evalúa sólo anotaciones revisadas de la partición `test`. Empareja niveles de a uno, priorizando la intersección sobre la unión (IoU) hasta un mínimo de 0,30. El modo predeterminado usa rectángulos. Para tomas oblicuas, usar `--geometry outlines`. El reporte separa niveles sin emparejar y candidatos de la API sin referencia. El MAE y la precisión se calculan en los pares. La sensibilidad incluye los niveles de bajo stock que la API omitió.

Para medir cobertura y tiempos con las fotos de supermercado sin etiquetas, ejecutar el mismo comando con `--pilot` y un nombre de salida distinto. Los tiempos corresponden a solicitudes locales por el cliente de pruebas. La primera solicitud queda registrada aparte.

## Validación técnica del 27 de noviembre de 2026

**Decisión: mantener el aviso operativo desactivado.** La prueba local cubrió la API, el umbral y el reconocimiento automático de niveles. La colección objetivo sigue sin anotaciones revisadas para medir error y sensibilidad en el entorno de destino.

| Prueba | Resultado |
| --- | --- |
| Piloto de supermercado | 44 fotos únicas de góndola después de excluir 15 recortes de productos y un duplicado exacto. La API respondió en las 44. Dio una estimación en 39 y devolvió 135 niveles en total. La estimación mínima por nivel fue 39,8 %. |
| Tiempos en el PC de desarrollo | Primera solicitud 23,543 s. Las 43 solicitudes siguientes tuvieron mediana de 0,385 s y p95 de 0,757 s. La prueba se ejecutó por el cliente local de FastAPI. |
| Umbral en niveles detectables | Con geometría controlada y tres cajas, 20 % y 29 % resultaron candidatos. A 30 % y 31 % no hubo candidato. |
| Niveles muy vacíos | Con geometría controlada, el estimador omitió los niveles de 0 %, 15 % y 20 % con cero, una y dos cajas, respectivamente. Con tres cajas que cubrían el mismo 20 % sí los reconoció. |
| Caso real del conjunto de huecos | En la foto `IMG-20250318-WA0275_jpg.rf.ea0cf0b92e1bc0c68276c959bfd1a1dc.jpg`, la anotación externa marca un hueco de 88,4 % del ancho de la imagen en un nivel central. La API omitió ese nivel y marcó como candidato otro nivel visiblemente abastecido, estimado en 17,3 %. El caso se inspeccionó como diagnóstico. |

Los resultados por solicitud, los casos controlados y la evidencia visual local quedaron en `artifacts/diagnostics/validacion-umbral/`. Antes de activar avisos, se requiere localizar el frente útil sin depender de una cantidad mínima de productos detectados y volver a comparar con fotos etiquetadas del entorno objetivo, incluidas góndolas casi vacías y niveles a ambos lados del 30 %.

## Corrección y repetición de las pruebas

La API usa bordes visibles de estante y el detector de huecos para señalar niveles casi vacíos, incluso con cero productos detectados. Cuando ambas fuentes coinciden, muestra un máximo estimado para ese nivel y conserva el promedio de los niveles con estimación puntual. Una proyección por productos que cae bajo el umbral sin respaldo queda como **Sin confirmar**. El detector de huecos requiere `artifacts/models/void-yolo26n-candidate.pt`. La casilla de la interfaz controla la visualización de sus cajas exploratorias.

- La foto del fallo mostró **hasta 10 %** de ocupación estimada en el nivel casi vacío con ambos modelos de productos. El nivel abastecido que antes se estimaba en 17,3 % quedó sin confirmar con el detector principal.
- Las 44 respuestas del piloto conservaron los niveles y porcentajes previos. El p95 de las 43 solicitudes cálidas fue 1,054 s en el PC de desarrollo. La primera solicitud tomó 8,350 s.
- Las pruebas de API verificaron niveles con cero, una y dos cajas de productos. Las pruebas del umbral mantuvieron la decisión estricta a 29 %, 30 % y 31 % con geometría y detecciones controladas.
- Una foto adicional con el hueco recortado en el borde superior quedó sin candidato. Para medir generalización todavía se requieren escenas objetivo revisadas con bordes visibles y niveles a ambos lados del 30 %.

Los resultados de la repetición están en `piloto-con-rieles.json` y `verificacion-servidor-rieles.json`, en el mismo directorio de diagnóstico. El evaluador separa la cobertura de decisiones del error absoluto medio y usa sólo estimaciones puntuales para este último.

## Revisión de los datasets del proyecto

La entrega inicial contiene 45 fotos de supermercado y 15 recortes de estantes o productos. En las escenas amplias se encontraron anotaciones de productos y etiquetas de precio. El dataset de espacios vacíos aporta 536 variantes de 192 fotos base con cajas de hueco. Para el porcentaje de ocupación todavía se requiere delimitar el frente útil por nivel.

Se contrastó el checkpoint activo de huecos con la división usada para su entrenamiento. La foto `WA0275`, utilizada arriba para comprobar la corrección, pertenece al conjunto de entrenamiento. Su resultado es evidencia de regresión. El conjunto reservado por foto base permite ampliar el diagnóstico, aunque algunas fotos recuerdan la misma góndola desde ángulos distintos y carecen de identificadores de tienda o cámara.

Se probaron dos fotos del conjunto reservado del detector (`WA0202` y `WA0239`) y una de validación (`WA0299`). En cuatro niveles etiquetados como borrador, la API omitió el superior casi vacío de `WA0239`, conservó como caso sin bajo stock el nivel parcial de `WA0202` y señaló el nivel inferior de `WA0299`, aunque omitió su penúltimo nivel casi vacío. Estos ejemplos seleccionados revelan omisiones pendientes y no permiten estimar tasas operativas. Las etiquetas y comparaciones locales están en `artifacts/diagnostics/validacion-umbral/revision-datasets/`.

### Ajuste para estantes inclinados y bordes fragmentados

La detección ahora une tramos más cortos y alineados de los bordes del estante. Una propuesta de hueco de confianza moderada requiere cubrir al menos el 85 % del ancho útil, quedar centrada entre los bordes y carecer de cajas de producto en el nivel. Cuando hay al menos tres niveles con suficientes detecciones, su separación ayuda a descartar propuestas alejadas del conjunto de estantes.

- La API detectó los dos niveles antes omitidos y conservó el nivel ya detectado de `WA0299`. Los tres niveles casi vacíos revisados mostraron un máximo estimado de 10 %. `WA0202` conservó su decisión.
- Se descartaron dos falsos positivos encontrados durante el ajuste: cajas bajas en otra variante de `WA0202` y una zona de letreros sobre la vitrina de `supermarket_019`. Las 44 respuestas del piloto conservaron sus estimaciones y decisiones.
- En el barrido de 77 imágenes de 29 fotos base reservadas, el único candidato se obtuvo en la variante revisada de `WA0239`. Dos variantes adicionales de esa foto base siguen sin candidato. El barrido mide comportamiento del prototipo; sólo los niveles seleccionados cuentan con comparaciones de borrador.

Las evidencias de esta iteración quedaron en `artifacts/diagnostics/validacion-umbral/revision-datasets/ajuste/`. El aviso automático permanece desactivado.

### Alternativas de encuadre del estante superior

La API vuelve a buscar dos bordes parciales cerca del límite superior si un estante inclinado o fragmentado no cumple los criterios de la detección principal. El cálculo usa la parte del tramo que coincide con el hueco y descarta la propuesta cuando hay detecciones de productos en ese tramo. Para comprobar la posición con el resto de la góndola se tiene en cuenta la inclinación del borde inferior. La interfaz indica cuándo el resultado se refiere al tramo visible.

Los dos modelos de productos coinciden en detectar el mismo estante en las tres variantes de `WA0239`. Las dos variantes que faltaban muestran máximos estimados de 10,8 % y 10,0 %. Al repetir el barrido de 77 variantes de 29 fotos base con el modelo principal, sólo las tres variantes de `WA0239` mostraron candidatos. La comparación agrupa las tres variantes bajo la misma foto base y sirve como prueba de regresión local.

Las 44 fotos del piloto conservaron exactamente su puntuación por nivel y su decisión. Queda pendiente comprobar fotos etiquetadas de otras góndolas y niveles próximos al 30 %. Evidencias en `artifacts/diagnostics/validacion-umbral/revision-datasets/encuadres/`.

## Lote adicional previo a la revisión humana

Se reunieron 10 fotos para el lote principal. Cuatro pertenecen a grupos reservados de Roboflow y seis provienen de WebMarket o GroZi-120. Las fotos se seleccionaron y los huecos se delimitaron visualmente antes de volver a consultar la API. Se anotaron 39 niveles medibles y se excluyeron cuatro niveles recortados. Las referencias son borradores de ocupación por ancho visible. La revisión debe confirmar los límites laterales y los huecos próximos al 30 %.

Se compararon las imágenes con 1.963 archivos de entrenamiento o validación de los conjuntos locales documentados y no aparecieron coincidencias exactas de SHA-256. El cruce no descarta derivados ni datos de entrenamiento sin historial disponible. Una foto de WebMarket proviene de la partición de entrenamiento utilizada por el segmentador histórico, actualmente inactivo. El contraste de `WA0298` se mantuvo aparte por su similitud visual con `WA0299`.

| Lote principal, 39 niveles según el borrador | Detector principal | Detector comparativo |
| --- | ---: | ---: |
| Decisiones disponibles | 31 | 26 |
| Niveles sin decisión | 8 | 13 |
| Candidatos falsos en niveles anotados | 0 | 0 |
| MAE sobre niveles con estimación puntual | 15,5 pp (31 niveles) | 16,1 pp (26 niveles) |

El lote principal no contiene niveles con referencia menor al 30 %, por lo que no permite medir sensibilidad. En el contraste separado de `WA0298`, ambos detectores omitieron dos niveles derechos con referencias aproximadas de 6,2 % y 5,2 %. El frente de esa sección de góndola ocupa menos de la mitad del ancho de la imagen. En `db30`, el detector principal estimó 96,5 % para un nivel de referencia de 34,4 %. La imagen anotada muestra cajas de producto sobre la rejilla metálica vacía.

Se conservaron las anotaciones, imágenes de revisión y el reporte `resultados-borrador.json` en `artifacts/diagnostics/validacion-umbral/lote-reservado/`. Se puede repetir con `ejecutar.py` en esa carpeta. La prueba formal continúa reservada para anotaciones revisadas y casos bajo el umbral de otras góndolas.

### Corrección de módulos angostos y fondos de rejilla

La API busca módulos angostos donde al menos tres bordes de estante coinciden en sus extremos laterales. Cuando el detector de huecos apoya un nivel de ese módulo, el denominador es su ancho visible. Para las rejillas, cuando respuestas cortas y repetidas cubren al menos un tercio de la foto y las demás cajas se concentran en un tramo, el segundo detector puede corroborar los productos del nivel. El filtrado requiere que el segundo modelo esté disponible y conserve evidencia de productos en ese frente.

- En `db30`, el detector principal descartó 26 cajas dudosas. La estimación superior pasó de 96,5 % a 31,7 % y la referencia de borrador es 34,4 %.
- En `WA0298`, el detector principal y el comparativo marcaron los dos estantes angostos antes omitidos. Ambos muestran un máximo estimado de 10 % en cada nivel. En las 77 variantes externas aparecieron candidatos en seis imágenes, todas de `WA0239` o `WA0298`. En una de las otras vistas de `WA0298` sólo se recuperó un nivel.
- Las 44 fotos del piloto conservaron sus resultados. En las 10 fotos del lote principal, los cambios de estimación se concentraron en `db30`. El detector principal dio 32 decisiones de 39 y su MAE exploratorio pasó de 15,5 a 14,0 puntos porcentuales. El MAE usa niveles emparejados con estimación puntual y el número de niveles emparejados cambió de 31 a 32.

La repetición usa los ejemplos que motivaron el ajuste. Los resultados se guardaron en `artifacts/diagnostics/validacion-umbral/ajuste-modulos/`. El aviso automático sigue pendiente de validar en escenas etiquetadas independientes con ocupación a ambos lados del 30 %.

## Prueba externa con fotos de bajo stock

Se añadieron ocho fotos de Wikimedia Commons y se delimitaron 24 niveles medibles antes de ejecutar la inferencia. Otros cuatro niveles quedaron excluidos por el encuadre. El lote contiene 21 niveles bajo el 30 % y tres sobre el umbral, incluidos ejemplos próximos de 25,9 %, 31,9 % y 33,1 %. La selección priorizó escenas con faltantes visibles y las referencias requieren una segunda revisión. [Ejemplo con ocupaciones mixtas](https://commons.wikimedia.org/wiki/File:Empty-Shelves-P1630832.jpg) · [Ejemplo con módulos vacíos](https://commons.wikimedia.org/wiki/File:Jan_2023_NZ_egg_shortage.jpg)

La comparación de huellas SHA-256 con 1.963 archivos de entrenamiento o validación disponibles no encontró coincidencias exactas. El resultado de la prueba conserva las huellas de las etiquetas y de los tres checkpoints. Para seis fotos se descargó una versión de 1.280 píxeles de ancho publicada por Wikimedia. Los dos archivos restantes se analizaron en resolución original. La selección y las versiones de imagen se registraron en `fuentes.json` y `FUENTES.md`.

Ambos modelos omitieron los 21 niveles con bajo stock y se abstuvieron en los tres niveles sobre el 30 %. En el diagnóstico del detector principal, 18 niveles de bajo stock quedaron sin una región de estante emparejable y, en los otros tres, las propuestas de hueco cubrieron como máximo el 70 % del ancho. La inspección comparó las regiones con el umbral de IoU de 0,30 usado en la evaluación y midió el hueco antes de descontar cajas de producto. El siguiente ajuste debe recuperar la geometría de los módulos con muy poco o ningún producto, con pruebas separadas del funcionamiento del detector de huecos.

Las ocho referencias de borrador, 16 salidas de ambos modelos y resultados por nivel están en `artifacts/diagnostics/validacion-umbral/lote-bajo-stock/`. Este lote sirve para diagnosticar omisiones. La activación del aviso requiere una evaluación revisada en el entorno objetivo.

### Localización de estantes con poco o ningún producto

La API incorpora una búsqueda de bordes repetidos que funciona a partir de la foto. Agrupa líneas con respaldo visible en los píxeles, acepta que las separaciones cambien con la perspectiva y usa los soportes verticales visibles para separar módulos. Cuando hay menos de dos decisiones de stock en la imagen, la demo presenta las propuestas geométricas en violeta. Su ocupación queda pendiente hasta contar con evidencia de producto o hueco suficiente.

Con emparejamiento uno a uno e IoU poligonal mínimo de 0,30, la búsqueda anterior localizó 3 de los 21 niveles de bajo stock y la nueva localizó 16. Se recuperaron 13 de los 18 omitidos. Cinco niveles de bajo stock siguen sin contorno emparejable, incluidos los tres seleccionados de la vista oblicua de Walmart. De 53 contornos propuestos, 18 coincidieron con un nivel de referencia. Las imágenes incluyen otros niveles que no fueron anotados, por lo que las 35 propuestas sin pareja requieren inspección.

Las decisiones y porcentajes de las 44 fotos del piloto se conservaron. El lote se usó para desarrollar y revisar la geometría y sus medidas sirven como prueba de regresión. El reporte reproducible `comparacion-geometria.json` y las fotos analizadas están en `artifacts/diagnostics/validacion-umbral/lote-bajo-stock/estructura/`.

Al consultar el detector de huecos sobre las 16 geometrías recuperadas o emparejadas, ninguna propuesta individual superó el 70 % del ancho visible. La medición usó las propuestas con confianza desde 0,35, antes de descontar posibles productos. Esto deja pendiente confirmar los huecos sobre la estructura localizada.
