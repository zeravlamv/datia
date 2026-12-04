"""Lee una pregunta contra el mapeo activo y compila un SELECT.

La lectura directa arma el plan cuando la frase nombra una cifra, un corte o un
filtro. Si esa lectura no basta, el modelo local elige campos del catálogo.
El modelo no escribe SQL. Si la frase pide un dato concreto y no hay plan,
la respuesta no se sustituye por un ranking.
"""
import json
import logging
import re
from collections import deque

from datia.services.ai.compilador_mapeo import (
    _anio,
    _columna_de,
    _etiqueta,
    _fisico_de_relacion,
    _limite,
    _plegar,
    _puntos,
    _puntuacion,
    _trocear,
    nombre_fisico,
)
from datia.services.ai.compilador_mapeo import _ANIOS, _EMPRESAS, _GENERICOS

logger = logging.getLogger('query_builder')

_AGREGADOS = {'sum', 'count', 'avg', 'min', 'max', 'ninguno'}
_OPERADORES = {'=', '<>', '>', '<', '>=', '<=', 'like', 'between', 'vacio', 'no_vacio'}
_CONCEPTOS = {
    'cliente': ('cliente',),
    'articulo': ('articulo', 'producto'),
    'proveedor': ('proveedor',),
    'cuenta': ('cuenta',),
}
_NO_VALOR = {
    'han', 'ha', 'el', 'la', 'los', 'las', 'de', 'del', 'al', 'por', 'con', 'un', 'una',
    'que', 'comprado', 'comprar', 'compra', 'compras', 'vendido', 'vendidos', 'venta',
    'ventas', 'neto', 'importe', 'albaran', 'pedido', 'durante', 'este', 'esta', 'ese',
    'esa', 'sus', 'son', 'hay', 'tengo', 'tienen', 'tiene', 'mas', 'menos', 'mejor',
    'mejores', 'peor', 'peores', 'numero', 'codigo', 'producto', 'productos', 'articulo',
    'articulos', 'cliente', 'clientes', 'proveedor', 'proveedores', 'cuenta', 'cuentas',
}
_VALOR = re.compile(r'^[\w .,\-/%]{1,80}$', re.UNICODE)
_FILTRO = re.compile(
    r'\b(producto|productos|articulo|articulos|cliente|clientes|proveedor|proveedores|cuenta|cuentas)\s+'
    r'(?:numero\s+|codigo\s+)?'
    r'([a-z0-9][a-z0-9._\-]{0,40})',
)
_MENSAJE = 'Esa pregunta no está en los datos mapeados.'
_AVISO_DOS = 'Esa pregunta admite más de una lectura. Indica cuál quieres.'
_CLAVES_LECTURA = ('clase', 'conceptos', 'columnas', 'filtros', 'corte', 'periodo', 'forma')
_TECNICA = ('empresa', 'ejercicio', 'serie', 'numero')
_PALABRAS_DE_FRASE = {
    'listado', 'lista', 'todos', 'todas', 'todo', 'completo', 'completa',
    'ejercicio', 'importe', 'neto', 'total', 'suma', 'ventas', 'venta',
    'compras', 'compra', 'albaran', 'pedido', 'grafica', 'grafico',
    'comparativa', 'primeros', 'primeras', 'clientes', 'cliente',
    'articulos', 'articulo', 'productos', 'producto', 'proveedores',
    'proveedor', 'cuentas', 'cuenta', 'codigo', 'descripcion', 'nombre',
    'razon', 'social', 'comercial', 'cif', 'nif', 'dni', 'familia',
    'precio', 'stock', 'unidad', 'poblacion', 'telefono', 'email',
    'direccion', 'media', 'promedio', 'maximo', 'minimo', 'cuantos',
    'cuantas', 'numero', 'cantidad', 'durante', 'entre', 'desde', 'hasta',
    'mismo', 'mismos', 'misma', 'mismas',
    'facturado', 'facturados', 'facturada', 'facturadas', 'facturar',
    'pendiente', 'pendientes',
    'mejor', 'mejores', 'peor', 'peores', 'top', 'ranking',
    'primero', 'primeros', 'primera', 'primeras',
    'mayor', 'mayores', 'menor', 'menores', 'ano', 'anos',
}


def _no_esta():
    return {
        'reply': {
            'type': 'text',
            'text': _MENSAJE,
            'answer': _MENSAJE,
            'source': 'mapeo',
        }
    }


def _normalizar_concepto(palabra):
    texto = _plegar(palabra)
    if texto.startswith('product') or texto.startswith('articul'):
        return 'articulo'
    if texto.startswith('cliente'):
        return 'cliente'
    if texto.startswith('proveedor'):
        return 'proveedor'
    if texto.startswith('cuenta'):
        return 'cuenta'
    return ''


_FECHAS = ('FechaAlbaran', 'FechaPedido', 'FechaDocumento', 'Fecha')
_ATRIBUTOS = (
    'codigo', 'descripcion', 'nombre', 'razon', 'cif', 'nif', 'dni', 'familia',
    'precio', 'stock', 'unidad', 'poblacion', 'telefono', 'email', 'direccion',
)


def _es_venta(pregunta):
    return bool(re.search(r'\bventas?\b', _plegar(pregunta)))


def _es_compra(pregunta):
    return bool(re.search(r'\bcompras?\b', _plegar(pregunta)))


def _pide_grafica(pregunta):
    return bool(re.search(r'\b(grafica|grafico|comparativa|comparar|vs)\b', _plegar(pregunta)))


def _pide_mes(pregunta):
    return bool(re.search(r'\b(mensual|mensuales|por mes|mes a mes)\b', _plegar(pregunta)))


def _es_resumen_comercial(pregunta):
    """Resumen de ventas o de compras. Un resumen financiero no es esa cifra."""
    folded = _plegar(pregunta)
    if not re.search(r'\bresumen\b', folded):
        return False
    if re.search(r'\b(financier\w*|finanzas|ingresos|gastos|resultado)\b', folded):
        return False
    if _es_venta(pregunta) and _es_compra(pregunta):
        return False
    return True


def _periodos(pregunta):
    return [int(anio) for anio in re.findall(r'\b(20\d{2})\b', pregunta or '')]


def _lado(pregunta):
    folded = _plegar(pregunta)
    cliente = bool(re.search(r'\b(clientes?|ventas?)\b', folded))
    proveedor = bool(re.search(r'\b(proveedor(?:es)?|compras?)\b', folded))
    if proveedor and not cliente:
        return 'proveedor'
    if cliente and not proveedor:
        return 'cliente'
    return ''


def _tabla_ok(campo, lado):
    if not lado:
        return True
    tabla = _plegar(getattr(campo, 'source_table', ''))
    if lado == 'cliente':
        return 'proveedor' not in tabla
    if lado == 'proveedor':
        return 'cliente' not in tabla
    return True


def _texto_campo(campo):
    sinonimos = ' '.join(str(item) for item in (getattr(campo, 'synonyms', None) or []))
    return _plegar(f'{campo.field_name} {campo.business_name} {sinonimos}')


def _puntos_campo(campo, folded):
    puntos = _puntuacion(campo, folded)
    for sinonimo in getattr(campo, 'synonyms', None) or []:
        puntos = max(puntos, _puntos(str(sinonimo), folded))
    return puntos


def _contiene(campo, raices):
    texto = _texto_campo(campo)
    return any(raiz in texto for raiz in raices)


def _senala_estricta(pregunta, campos):
    folded = _plegar(pregunta)
    if not folded or not campos:
        return False
    for concepto, raices in _CONCEPTOS.items():
        if re.search(r'\b' + concepto + r'\w*\b', folded) or (
            concepto == 'articulo' and re.search(r'\bproductos?\b', folded)
        ):
            if any(_contiene(campo, raices) and campo.papel != 'dato' for campo in campos):
                return True
    if re.search(r'\b(ventas?|compras?)\b', folded):
        lado = _lado(pregunta)
        if any(_es_importe_neto(campo) and _tabla_ok(campo, lado) for campo in campos):
            return True
    return any(_puntos_campo(campo, folded) > 0 for campo in campos)


_NO_TEMA = {
    'para', 'sobre', 'desde', 'hasta', 'entre', 'donde', 'cuando', 'como', 'esta', 'este',
    'tiene', 'tienen', 'cual', 'cuales', 'todos', 'todas', 'durante', 'mismo', 'misma',
    'mismo', 'otra', 'otro', 'otros', 'otras', 'cada', 'solo', 'solo', 'mas', 'menos',
}
_BANCO = ('iban', 'ccc', 'bancari')
_FECHA_CARTERA = {
    'vencimiento': 'fecha_vencimiento',
    'emision': 'fecha_emision',
}


def _raices_de(token):
    raices = [token]
    if len(token) > 5 and token.endswith('es'):
        raices.append(token[:-2])
    if len(token) > 4 and token.endswith('s'):
        raices.append(token[:-1])
    return raices


def _palabras_tema(folded):
    palabras = []
    for token in re.findall(r'\b[a-z]{4,}\b', folded or ''):
        if token in _GENERICOS or token in _NO_TEMA:
            continue
        palabras.extend(_raices_de(token))
    return palabras


def _piezas_campo(campo):
    from datia.services.ai.compilador_mapeo import _trocear
    piezas = []
    for nombre in (campo.field_name, campo.business_name):
        for pieza in _trocear(nombre):
            if len(pieza) < 4 or pieza in _GENERICOS or pieza in piezas:
                continue
            piezas.append(pieza)
    return piezas


def _pieza_en_pregunta(pieza, palabras):
    for palabra in palabras:
        if palabra == pieza:
            return True
        if len(palabra) >= 5 and (pieza.startswith(palabra) or palabra.startswith(pieza)):
            return True
    return False


def _campos_por_palabra(pregunta, campos):
    palabras = _palabras_tema(_plegar(pregunta))
    if not palabras:
        return []
    return [
        campo for campo in campos or []
        if not _es_banco(campo) and any(_pieza_en_pregunta(pieza, palabras) for pieza in _piezas_campo(campo))
    ]


def _es_banco(campo):
    return any(marca in _texto_campo(campo) for marca in _BANCO)


def senala_mapeo(pregunta, campos):
    """La frase nombra un concepto o una palabra de un campo activo."""
    if _senala_estricta(pregunta, campos):
        return True
    return bool(_campos_por_palabra(pregunta, campos))


def _foco_fecha(folded):
    hallado = re.search(r'\bpor\s+(?:la\s+|el\s+|fecha\s+de\s+|fecha\s+)?([a-z]{4,})', folded or '')
    if not hallado:
        return ''
    token = hallado.group(1)
    if token in _GENERICOS or token in _NO_TEMA:
        return ''
    return _raices_de(token)[-1] if token.endswith('s') and len(token) > 4 else token


def _puntos_fecha(campo, folded, foco, palabras):
    if getattr(campo, 'papel', '') != 'fecha':
        return 0
    piezas = _piezas_campo(campo)
    if not piezas:
        return 0
    if foco and not any(_pieza_en_pregunta(pieza, _raices_de(foco) + [foco]) for pieza in piezas):
        return 0
    aciertos = [pieza for pieza in piezas if _pieza_en_pregunta(pieza, palabras)]
    if not aciertos:
        return 0
    puntos = 10 * len(aciertos) - 4 * (len(piezas) - len(aciertos))
    if foco and any(_pieza_en_pregunta(pieza, _raices_de(foco) + [foco]) for pieza in piezas):
        puntos += 8
    tabla = _plegar(getattr(campo, 'source_table', ''))
    if 'cartera' in tabla and re.search(r'\b(pag\w*|cobr\w*|proveedor\w*|clientes?)\b', folded):
        puntos += 3
    if 'movimiento' in tabla and re.search(r'\b(pag\w*|cobr\w*)\b', folded):
        puntos -= 6
    return puntos


def _sentido_cartera(folded):
    pago = bool(re.search(r'\b(pag\w*|proveedor\w*)\b', folded or ''))
    cobro = bool(re.search(r'\b(cobr\w*|clientes?)\b', folded or ''))
    if pago and cobro:
        return 'ambos'
    if pago:
        return 'P'
    if cobro:
        return 'C'
    return ''


def _columna_cartera(campo):
    for pieza in _piezas_campo(campo):
        if pieza in _FECHA_CARTERA:
            return _FECHA_CARTERA[pieza]
    return ''


def _es_cartera(campo):
    return 'cartera' in _plegar(getattr(campo, 'source_table', ''))


def _anio_tema(pregunta, ejercicio):
    hallados = re.findall(r'\b(20\d{2})\b', pregunta or '')
    try:
        return int(hallados[-1] if hallados else ejercicio)
    except (TypeError, ValueError):
        return None


def _euros_tema(valor):
    try:
        amount = f'{float(valor):,.2f}'
    except (TypeError, ValueError):
        amount = '0,00'
    return amount.replace(',', 'X').replace('.', ',').replace('X', '.') + ' €'


def _fecha_tema(valor):
    meses = (
        'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
        'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
    )
    try:
        return f'{valor.day} de {meses[valor.month - 1]} de {valor.year}'
    except (AttributeError, IndexError):
        return str(valor)[:10]


def _rotulo_tema(pregunta):
    texto = ' '.join((pregunta or '').split())
    if not texto:
        return 'Consulta'
    if len(texto) > 90:
        texto = texto[:87].rstrip() + '…'
    return texto[0].upper() + texto[1:]


def _respuesta_tema(texto, sugerencias=None):
    reply = {'type': 'text', 'text': texto, 'answer': texto, 'source': 'tema'}
    if sugerencias:
        reply['type'] = 'ambiguity_alert'
        reply['suggestions'] = sugerencias
    return {'reply': reply}


def _elegir_fecha(pregunta, campos):
    folded = _plegar(pregunta)
    palabras = _palabras_tema(folded)
    foco = _foco_fecha(folded)
    puntuados = []
    for campo in campos or []:
        puntos = _puntos_fecha(campo, folded, foco, palabras)
        if puntos > 0:
            puntuados.append((puntos, campo))
    if not puntuados:
        return None, None
    puntuados.sort(key=lambda item: (-item[0], item[1].id))
    mejor, segundo = puntuados[0], puntuados[1] if len(puntuados) > 1 else None
    if segundo and mejor[0] - segundo[0] < 4 and mejor[1].field_name != segundo[1].field_name:
        return 'varias', [mejor[1], segundo[1]]
    return mejor[1], None


def _sugerir_fechas(campos, sentido):
    lado = 'pagos' if sentido == 'P' else ('cobros' if sentido == 'C' else 'importes')
    sugerencias = []
    for campo in campos:
        nombre = (campo.business_name or campo.field_name or '').strip()
        sugerencias.append({
            'label': nombre,
            'query': f'{lado} por {nombre}',
        })
    return _respuesta_tema(
        'Hay varias fechas con ese nombre. Elige cuál quieres.',
        sugerencias,
    )


def _sugerir_sentido(fecha):
    nombre = (fecha.business_name or 'vencimiento').strip()
    return _respuesta_tema(
        f'{nombre} puede ser de pago o de cobro. Elige uno.',
        [
            {'label': 'Pagos', 'query': f'pagos por {nombre}'},
            {'label': 'Cobros', 'query': f'cobros por {nombre}'},
        ],
    )


def _leer_filas(sql, params, limite):
    from django.db import connections
    from datia.services.ai.semantic_plan import SemanticPlan
    alias = 'analytics' if 'analytics' in connections.databases else 'default'
    dialecto = SemanticPlan.dialecto_actual()
    base = re.sub(r'\s+ORDER\s+BY\s+.+$', '', sql.strip(), flags=re.I | re.S)
    if dialecto == 'sqlserver':
        lista = base.replace('SELECT ', f'SELECT TOP {int(limite)} ', 1) + ' ' + sql.strip()[len(base):]
    else:
        lista = sql.strip() + f' LIMIT {int(limite)}'
    with connections[alias].cursor() as cur:
        cur.execute(
            'SELECT COUNT(*), COALESCE(SUM(importe), 0), COALESCE(SUM(cuenta), 0) FROM (' + base + ') AS totales',
            params,
        )
        cuenta_fechas, total, efectos = cur.fetchone()
        cur.execute(lista, params)
        filas = cur.fetchall()
    return int(cuenta_fechas or 0), float(total or 0), int(efectos or 0), filas


def _texto_fechas(pregunta, year, etiqueta, filas_meta, unidad):
    cuenta_fechas, total, efectos, filas = filas_meta
    titulo = _rotulo_tema(pregunta)
    if not filas:
        return _respuesta_tema(
            f'# {titulo}\nEn {year} no hay {etiqueta}.'
        )
    lineas = [
        f'# {titulo}',
        f'{etiqueta[:1].upper()}{etiqueta[1:]} en {year}.',
    ]
    for fecha, importe, cuenta in filas:
        numero = int(cuenta or 0)
        documento = unidad if numero == 1 else ('efectos' if unidad == 'efecto' else unidad + 's')
        lineas.append(f'- {_fecha_tema(fecha)}: {_euros_tema(importe)} en {numero} {documento}.')
    nombre_total = 'efectos' if unidad == 'efecto' else 'registros'
    lineas.append(f'Total: {_euros_tema(total)} en {efectos} {nombre_total} y {cuenta_fechas} fechas.')
    if cuenta_fechas > len(filas):
        lineas.append(f'Muestro las primeras {len(filas)} fechas. El total incluye las {cuenta_fechas}.')
    return _respuesta_tema('\n'.join(lineas))


def _cartera_por_fecha(pregunta, empresa, year, fecha, sentido):
    columna = _columna_cartera(fecha)
    if columna not in ('fecha_vencimiento', 'fecha_emision'):
        return None
    if sentido == 'ambos' or not sentido:
        return _sugerir_sentido(fecha)
    nombre = 'vencimiento' if columna == 'fecha_vencimiento' else 'emisión'
    lado = 'pago' if sentido == 'P' else 'cobro'
    sql = f'''
        SELECT {columna} AS fecha,
               COALESCE(SUM(importe - COALESCE(importe_cobrado, 0)), 0) AS importe,
               COUNT(*) AS cuenta
        FROM datia_financial_cartera
        WHERE empresa = %s AND ejercicio = %s AND tipo_efecto = %s
          AND estado = 'PENDIENTE' AND {columna} IS NOT NULL
        GROUP BY {columna}
        ORDER BY {columna}
    '''
    try:
        meta = _leer_filas(sql, [int(empresa), int(year), sentido], 400)
    except Exception:
        logger.exception('Interprete: no se pudo agrupar la cartera por %s', columna)
        return _respuesta_tema(f'No he podido leer el pendiente de {lado} por fecha de {nombre}.')
    return _texto_fechas(pregunta, year, f'pendiente de {lado} por fecha de {nombre}', meta, 'efecto')


def _cifra_de_fecha(fecha, campos):
    cifras = [
        campo for campo in campos
        if campo.source_id == fecha.source_id and campo.papel == 'cifra' and not _es_banco(campo)
    ]
    if not cifras:
        return None

    def clave(campo):
        texto = _texto_campo(campo).replace(' ', '')
        return (
            0 if 'importeneto' in texto else 1,
            0 if 'importe' in texto else 1,
            campo.id,
        )

    return min(cifras, key=clave)


def _suma_por_fecha(pregunta, empresa, year, fecha, campos):
    from datia.services.ai.compilador_mapeo import _columna_de, _columnas
    from datia.services.ai.semantic_plan import SemanticPlan
    cifra = _cifra_de_fecha(fecha, campos)
    if cifra is None:
        return None
    columnas = _columnas(fecha.local)
    if cifra.source_id != fecha.source_id:
        return None
    dialecto = SemanticPlan.dialecto_actual()
    col_fecha = _ident(nombre_fisico(fecha, columnas), dialecto)
    col_cifra = _ident(nombre_fisico(cifra, columnas), dialecto)
    col_empresa = _ident(_columna_de(campos, fecha.source_id, _EMPRESAS, columnas), dialecto)
    col_anio = _ident(_columna_de(campos, fecha.source_id, _ANIOS, columnas), dialecto)
    tabla = _ident((fecha.local or '').lower(), dialecto)
    if not all((col_fecha, col_cifra, col_empresa, tabla)):
        return None
    donde = f'WHERE {col_empresa} = %s'
    params = [int(empresa)]
    if col_anio and year is not None:
        donde += f' AND {col_anio} = %s'
        params.append(int(year))
    donde += f' AND {col_fecha} IS NOT NULL'
    sql = f'''
        SELECT {col_fecha} AS fecha, COALESCE(SUM({col_cifra}), 0) AS importe, COUNT(*) AS cuenta
        FROM {tabla}
        {donde}
        GROUP BY {col_fecha}
        ORDER BY {col_fecha}
    '''
    etiqueta = (cifra.business_name or cifra.field_name or 'importe').strip()
    corte = (fecha.business_name or fecha.field_name or 'fecha').strip()
    try:
        meta = _leer_filas(sql, params, 400)
    except Exception:
        logger.exception('Interprete: no se pudo agrupar %s por %s', etiqueta, corte)
        return None
    return _texto_fechas(pregunta, year, f'{etiqueta} por {corte}', meta, 'registro')


def _nombre_tabla(tabla):
    texto = re.sub(r'([a-z])([A-Z])', r'\1 \2', tabla or '')
    return texto.replace('_', ' ').strip() or 'el catálogo'


def _columnas_del_tema(pregunta, campos):
    coinciden = _campos_por_palabra(pregunta, campos)
    if not coinciden:
        return None
    por_tabla = {}
    for campo in coinciden:
        por_tabla.setdefault(campo.source_id, []).append(campo)
    fuente = max(por_tabla, key=lambda clave: (len(por_tabla[clave]), -clave))
    nombrados = []
    vistos = set()
    for campo in list(por_tabla[fuente]) + [
        campo for campo in campos
        if campo.source_id == fuente and campo.papel in ('cifra', 'fecha', 'agrupador', 'nombre')
    ]:
        if _es_banco(campo) or campo.id in vistos:
            continue
        vistos.add(campo.id)
        nombre = (campo.business_name or campo.field_name or '').strip()
        if nombre and nombre not in nombrados:
            nombrados.append(nombre)
        if len(nombrados) >= 8:
            break
    if not nombrados:
        return None
    tabla = _nombre_tabla(por_tabla[fuente][0].source_table)
    texto = (
        f'# {_rotulo_tema(pregunta)}\n'
        f'En {tabla} están estos datos: {", ".join(nombrados)}.\n'
        'Puedo sumar una cifra por una de esas fechas. Por ejemplo: «pagos por vencimiento».'
    )
    return _respuesta_tema(texto)


def responder_tema(pregunta, empresa, ejercicio, campos):
    """Agrupa por una fecha del catálogo o dice qué columnas hay. None si la frase ya tiene otra vía."""
    if not pregunta or not campos:
        return None
    year = _anio_tema(pregunta, ejercicio)
    if year is None:
        return None
    elegido, otras = _elegir_fecha(pregunta, campos)
    if elegido == 'varias':
        return _sugerir_fechas(otras, _sentido_cartera(_plegar(pregunta)))
    if elegido is not None:
        columna = _columna_cartera(elegido)
        cartera = _es_cartera(elegido) or bool(columna)
        if cartera and columna:
            return _cartera_por_fecha(
                pregunta, empresa, year, elegido, _sentido_cartera(_plegar(pregunta)),
            )
        if cartera:
            return _columnas_del_tema(pregunta, campos)
        suma = _suma_por_fecha(pregunta, empresa, year, elegido, campos)
        if suma:
            return suma
    if _senala_estricta(pregunta, campos):
        return None
    return _columnas_del_tema(pregunta, campos)


def _pide_conjunto(pregunta):
    """Todos, todas, todo, completo, completa o listado completo. Un número concreto no lo es."""
    folded = _plegar(pregunta)
    if re.search(r'\b(primeros|primeras)\b', folded):
        return False
    if re.search(r'\b(?:top|los|las)\s+\d{1,3}\b', folded):
        return False
    if 'listado completo' in folded:
        return True
    return bool(re.search(r'\b(todos|todas|todo|completo|completa)\b', folded))


def _corte(pregunta):
    """Número de filas que la frase pide. None si no nombra ninguno."""
    folded = _plegar(pregunta)
    hallado = re.search(r'\b(?:top|primeros|primeras|los|las)\s+(\d{1,3})\b', folded or '')
    if not hallado:
        hallado = re.search(r'\b(\d{1,3})\s+(?:primeros|primeras|top)\b', folded or '')
    if not hallado:
        return None
    numero = int(hallado.group(1))
    if numero < 1:
        return 1
    return 100 if numero > 100 else numero


_ROTULOS = {
    'codigo': 'Código',
    'descripcion': 'Descripción',
    'familia': 'Familia',
    'nombre': 'Nombre',
    'razon': 'Razón social',
    'cif': 'CIF',
    'nif': 'NIF',
    'dni': 'DNI',
    'precio': 'Precio',
    'stock': 'Stock',
    'unidad': 'Unidad',
    'poblacion': 'Población',
    'telefono': 'Teléfono',
    'email': 'Email',
    'direccion': 'Dirección',
}


def _estado_facturado(pregunta):
    """0 si el albarán no está facturado. 'distinto' si la frase pide los facturados."""
    folded = _plegar(pregunta)
    if re.search(
        r'\b(no facturad\w*|sin facturar|pendientes? de facturar|por facturar)\b',
        folded,
    ):
        return '0'
    if re.search(r'\bfacturad\w*\b', folded):
        return 'distinto'
    return None


def _campo_facturado(campos, lado):
    lado = lado or 'cliente'
    candidatos = []
    for campo in campos or []:
        if _plegar(getattr(campo, 'field_name', '')) != 'statusfacturado':
            continue
        tabla = _plegar(getattr(campo, 'source_table', ''))
        if 'cabecera' not in tabla or 'albaran' not in tabla:
            continue
        if not _tabla_ok(campo, lado):
            continue
        candidatos.append(campo)
    if not candidatos:
        return None
    return min(candidatos, key=lambda campo: campo.id)


def _con_facturado(plan, pregunta, campos):
    if not plan:
        return plan
    estado = _estado_facturado(pregunta)
    if not estado:
        return plan
    lado = _lado(pregunta) or 'cliente'
    campo = _campo_facturado(campos, lado)
    if campo is None:
        return plan
    filtros = list(plan.get('filtros') or [])
    if any(item.get('id') == campo.id for item in filtros):
        return plan
    filtros.append({
        'id': campo.id,
        'op': '=' if estado == '0' else '<>',
        'valor': '0',
        'numerico': True,
    })
    plan['filtros'] = filtros
    return plan


def _pide_modelo(pregunta):
    folded = _plegar(pregunta)
    if _estado_facturado(pregunta) == '0':
        folded = re.sub(r'\bsin facturar\b', ' ', folded)
    return bool(re.search(
        r'\b(entre|desde|hasta|excepto|distinto|distinta|diferente|nulo|nulos|vacio|vacios|'
        r'vacia|sin|no han|no ha|mayor que|menor que|despues|antes)\b',
        folded,
    ))


def _tiene_valor(pregunta):
    return bool(_valores(pregunta))


def _valores(pregunta):
    encontrados = []
    for concepto, valor in _FILTRO.findall(_plegar(pregunta)):
        if valor in _NO_VALOR or not _VALOR.fullmatch(valor):
            continue
        clave = _normalizar_concepto(concepto)
        if clave:
            encontrados.append((clave, valor))
    return encontrados


_CONCEPTO_NUMERO = (
    (r'clientes?', 'cliente'),
    (r'productos?', 'articulo'),
    (r'articulos?', 'articulo'),
    (r'proveedor(?:es)?', 'proveedor'),
    (r'cuentas?', 'cuenta'),
)


def _es_ranking(folded):
    return bool(re.search(
        r'\b(mejor(?:es)?|peor(?:es)?|top|ranking|primeros?|primeras?)\b',
        folded or '',
    ))


def _pide_kilos(folded):
    return bool(re.search(r'\b(kilos?|kg|kilogramos?)\b', folded or ''))


def _grupo(pregunta):
    folded = _plegar(pregunta)
    if _pide_kilos(folded):
        return ''
    hallado = re.search(
        r'\b(?:que|cuales|quienes|por)\s+('
        + '|'.join(patron for patron, _concepto in _CONCEPTO_NUMERO)
        + r')\b',
        folded,
    )
    if hallado:
        return _normalizar_concepto(hallado.group(1))
    for patron, concepto in _CONCEPTO_NUMERO:
        encontrado = re.search(r'\b' + patron + r'\b', folded)
        if not encontrado:
            continue
        if encontrado.group(0).endswith('s') or _es_ranking(folded):
            return concepto
    return ''


def _agregado(pregunta):
    folded = _plegar(pregunta)
    if re.search(r'\b(promedio|media)\b', folded):
        return 'avg'
    if re.search(r'\b(cuantos|cuantas|numero de|cantidad de)\b', folded):
        return 'count'
    if re.search(r'\b(maximo|maxima)\b', folded):
        return 'max'
    if re.search(r'\b(minimo|minima)\b', folded):
        return 'min'
    if re.search(r'\b(listado|lista|muestra|mostrar)\b', folded) and not re.search(r'\b(importe|total|suma)\b', folded):
        return 'ninguno'
    if any(re.search(r'\b' + raiz + r'\w*\b', folded) for raiz in _ATRIBUTOS) and not re.search(
        r'\b(importe|total|suma|ventas|compras)\b', folded,
    ):
        return 'ninguno'
    return 'sum'


def _es_importe_neto(campo):
    junto = _texto_campo(campo).replace(' ', '')
    suelto = _texto_campo(campo)
    return 'importeneto' in junto or ('importe' in suelto and 'neto' in suelto)


def _es_codigo(valor):
    return bool(re.search(r'\d', valor or ''))


def _es_maestro_de(campo, concepto):
    if not concepto:
        return False
    tabla = _plegar(getattr(campo, 'source_table', ''))
    if 'linea' in tabla or 'cabecera' in tabla:
        return False
    return any(raiz in tabla for raiz in _CONCEPTOS.get(concepto, ()))


def _elegir_atributo(maestros, atributo, concepto):
    candidatos = [campo for campo in maestros if atributo in _texto_campo(campo).replace(' ', '')]
    if not candidatos:
        return None

    def clave(campo):
        texto = _texto_campo(campo).replace(' ', '')
        return (
            1 if 'empresa' in texto or 'ejercicio' in texto else 0,
            0 if concepto and concepto[:4] in texto else 1,
            0 if campo.is_key else 1,
            len(texto),
            campo.id,
        )

    return min(candidatos, key=clave)


def _columnas_lista(pregunta, campos, concepto, lado):
    """Columnas del maestro que la frase pide ver, sin convertirlas en un importe."""
    if not concepto:
        return []
    maestros = [campo for campo in campos if _es_maestro_de(campo, concepto) and _tabla_ok(campo, lado)]
    if not maestros:
        return []
    atributos = []
    for raiz in _ATRIBUTOS:
        if raiz == 'codigo' and concepto == 'cuenta':
            continue
        if re.search(r'\b' + raiz + r'\w*\b', _plegar(pregunta)):
            atributos.append(raiz)
    if atributos:
        elegidos = []
        vistos = set()
        for atributo in atributos:
            campo = _elegir_atributo(maestros, atributo, concepto)
            if campo is None or campo.id in vistos:
                continue
            vistos.add(campo.id)
            elegidos.append((campo, _ROTULOS.get(atributo)))
        return elegidos
    claves = [
        campo for campo in maestros
        if campo.is_key and 'empresa' not in _plegar(campo.field_name) and 'ejercicio' not in _plegar(campo.field_name)
    ]
    nombres = [
        campo for campo in maestros
        if any(raiz in _texto_campo(campo) for raiz in ('descripcion', 'razon social', 'nombre'))
    ]
    salida = []
    for grupo in (claves[:1], nombres[:1]):
        for campo in grupo:
            if campo not in salida:
                salida.append(campo)
    return [(campo, None) for campo in salida]


def _alias_de(campo, usados):
    from datia.services.ai.compilador_mapeo import _sanear
    base = _sanear(campo.business_name) or _sanear(campo.field_name) or 'campo'
    if not re.fullmatch(r'[a-z_][a-z0-9_]*', base):
        base = 'campo'
    alias = base
    n = 2
    while alias in usados:
        alias = f'{base}_{n}'
        n += 1
    usados.add(alias)
    return alias


def _alias_columnas(plan, campos):
    por_id = {campo.id: campo for campo in campos}
    usados = set()
    pares = []
    for item in plan['campos']:
        campo = por_id[item['id']]
        pares.append((
            _alias_de(campo, usados),
            item.get('titulo') or campo.business_name or campo.field_name,
        ))
    return pares


def _campo_de(campos, raices, lado, junto_a=None, maestro=False, nombre=False):
    candidatos = [
        campo for campo in campos
        if _tabla_ok(campo, lado) and _contiene(campo, raices) and campo.papel != 'cifra'
    ]
    if nombre:
        nombrados = []
        for campo in candidatos:
            piezas = set(_texto_campo(campo).split())
            if {'razon', 'social'} <= piezas or 'descripcion' in piezas or 'nombre' in piezas:
                nombrados.append(campo)
        candidatos = nombrados or candidatos
    if not candidatos:
        return None

    def clave(campo):
        tabla = _plegar(campo.source_table)
        es_maestro = 0 if maestro and 'linea' not in tabla and 'cabecera' not in tabla and any(
            raiz in tabla for raiz in raices
        ) else 1
        junto = 0 if junto_a and campo.source_id == junto_a else 1
        codigo = 0 if campo.is_key or 'codigo' in _plegar(campo.field_name) else 1
        preferencia = es_maestro if maestro else junto
        return (preferencia, codigo, 0 if campo.is_key else 1, campo.id)

    return min(candidatos, key=clave)


def _es_medida(campo):
    return campo.papel == 'cifra' or _es_importe_neto(campo)


def _cifras(pregunta, campos, lado):
    folded = _plegar(pregunta)
    puntuadas = [(_puntos_campo(campo, folded), campo) for campo in campos if _es_medida(campo) and _tabla_ok(campo, lado)]
    mejor = max((puntos for puntos, _campo in puntuadas), default=0)
    if mejor <= 0:
        return []
    return [campo for puntos, campo in puntuadas if puntos == mejor]


def _documento(pregunta):
    folded = _plegar(pregunta)
    if re.search(r'\bpedidos?\b', folded):
        return 'pedido'
    return 'albaran'


def _cifra_defecto(campos, lado, filtro_concepto, documento):
    cifras = [campo for campo in campos if _es_medida(campo) and _tabla_ok(campo, lado)]
    netos = [campo for campo in cifras if _es_importe_neto(campo)] or cifras
    if not netos:
        return None

    def clave(campo):
        tabla = _plegar(campo.source_table)
        if filtro_concepto == 'articulo':
            sitio = 0 if 'linea' in tabla else 1
        else:
            sitio = 0 if 'cabecera' in tabla else 1 if 'linea' in tabla else 2
        ajeno = 1 if lado == '' and 'proveedor' in tabla else 0
        return (ajeno, 0 if documento in tabla else 1, sitio, 0 if _es_importe_neto(campo) else 1, campo.id)

    return min(netos, key=clave)


def _forma_de(pregunta, agregado):
    periodos = _periodos(pregunta)
    if agregado == 'ninguno':
        return 'listado', periodos, 'ejercicio'
    if _pide_grafica(pregunta) or _pide_mes(pregunta) or len(periodos) >= 2:
        return 'grafica', periodos, 'mes'
    return 'tabla', periodos, 'ejercicio'


def _pide_cuenta_de_documento(pregunta):
    """Número de líneas de un albarán o de un pedido."""
    folded = _plegar(pregunta)
    if _agregado(pregunta) != 'count':
        return False
    return bool(re.search(r'\blineas?\b', folded) and re.search(r'\b(albaran\w*|pedidos?)\b', folded))


def _campo_documento(campos, lado, documento, lineas):
    candidatos = []
    for campo in campos or []:
        tabla = _plegar(getattr(campo, 'source_table', ''))
        if documento not in tabla:
            continue
        if lineas and 'linea' not in tabla:
            continue
        if not lineas and 'linea' in tabla:
            continue
        if lado == 'cliente' and ('proveedor' in tabla or 'cliente' not in tabla):
            continue
        if lado == 'proveedor' and ('cliente' in tabla or 'proveedor' not in tabla):
            continue
        candidatos.append(campo)
    if not candidatos:
        return None
    return min(candidatos, key=lambda campo: (0 if _es_importe_neto(campo) else 1, campo.id))


def _lados_documento(campos, pregunta):
    if not _pide_cuenta_de_documento(pregunta):
        return []
    documento = _documento(pregunta)
    return [
        lado for lado in ('cliente', 'proveedor')
        if _campo_documento(campos, lado, documento, True) is not None
    ]


def _plan_cifra_total(pregunta, campos, lado):
    cifra = _cifra_defecto(campos, lado, '', _documento(pregunta))
    if cifra is None:
        return None
    return {
        'campos': [{'id': cifra.id, 'agregado': 'sum'}],
        'filtros': [],
        'agrupar': [],
        'orden': {'id': cifra.id, 'sentido': 'desc'},
        'limite': None,
        'completo': True,
        'forma': 'tabla',
        'periodos': _periodos(pregunta),
        'grano': 'ejercicio',
        'resumen': True,
        'lado_cuenta': lado,
    }


def _plan_lineas(pregunta, campos, lado):
    if not lado:
        return None
    documento = _documento(pregunta)
    campo = _campo_documento(campos, lado, documento, True)
    if campo is None:
        return None
    return {
        'campos': [{'id': campo.id, 'agregado': 'count', 'titulo': 'Líneas'}],
        'filtros': [],
        'agrupar': [],
        'orden': {'id': campo.id, 'sentido': 'desc'},
        'limite': None,
        'completo': True,
        'forma': 'tabla',
        'periodos': _periodos(pregunta),
        'grano': 'ejercicio',
        'cuenta_filas': True,
        'lado_cuenta': lado,
        'documento': documento,
    }


def _sentido(pregunta):
    folded = _plegar(pregunta)
    if re.search(r'\bpeor(?:es)?\b', folded) and not re.search(r'\bmejor(?:es)?\b', folded):
        return 'asc'
    return 'desc'


def plan_determinista(pregunta, campos, limite=20, lado_forzado=''):
    """Plan con columnas, cifra, corte, filtros y periodos. None si no basta."""
    if not pregunta or not campos:
        return None
    lado = _lado(pregunta) or lado_forzado or ''
    if _pide_cuenta_de_documento(pregunta):
        return _plan_lineas(pregunta, campos, lado)
    grupo = _grupo(pregunta)
    if not grupo and lado_forzado in _CONCEPTOS and _agregado(pregunta) == 'ninguno':
        grupo = lado_forzado
    valores = _valores(pregunta)
    if grupo and any(clave == grupo for clave, _valor in valores):
        grupo = ''
    agregado = _agregado(pregunta)
    explicitas = _cifras(pregunta, campos, lado)
    venta = _es_venta(pregunta)
    compra = _es_compra(pregunta)
    if _estado_facturado(pregunta) and not venta and not compra and not grupo:
        if lado == 'proveedor':
            compra = True
        else:
            venta = True
    if agregado == 'ninguno' and not explicitas:
        columnas = _columnas_lista(pregunta, campos, grupo, lado)
        if not columnas or (grupo and len(_periodos(pregunta)) >= 2):
            return None
        completo = _pide_conjunto(pregunta)
        return {
            'campos': [
                {'id': campo.id, 'agregado': 'ninguno', 'titulo': titulo}
                for campo, titulo in columnas
            ],
            'filtros': [],
            'agrupar': [],
            'orden': {'id': columnas[0][0].id, 'sentido': 'asc'},
            'limite': None if completo else (_corte(pregunta) or 100),
            'completo': completo,
            'forma': 'listado',
            'periodos': [],
            'grano': 'ejercicio',
        }
    if not grupo and not valores and not explicitas and not venta and not compra:
        return None
    if not grupo and not valores and len(explicitas) != 1 and not venta and not compra:
        return None
    if grupo and len(_periodos(pregunta)) >= 2:
        return None
    filtro_concepto = valores[0][0] if valores else ''
    concepto_cifra = 'articulo' if grupo == 'articulo' else (filtro_concepto or grupo)
    if len(explicitas) == 1 and concepto_cifra != 'articulo':
        cifra = explicitas[0]
    else:
        cifra = _cifra_defecto(campos, lado, concepto_cifra, _documento(pregunta))
    if cifra is None and agregado != 'count':
        return None
    filtros = []
    for clave, valor in valores:
        if _es_codigo(valor):
            campo = _campo_de(campos, _CONCEPTOS[clave], lado, getattr(cifra, 'source_id', None), maestro=False)
        else:
            campo = _campo_de(campos, _CONCEPTOS[clave], lado, maestro=True, nombre=True)
        if campo is None:
            return None
        filtros.append({
            'id': campo.id,
            'op': '=' if _es_codigo(valor) else 'like',
            'valor': valor,
        })
    agrupar = []
    if grupo:
        campo_grupo = _campo_de(campos, _CONCEPTOS[grupo], lado, maestro=True)
        if campo_grupo is None:
            return None
        if agregado == 'count':
            cifra = campo_grupo
        else:
            agrupar.append(campo_grupo.id)
    if cifra is None:
        return None
    if agregado == 'count' and grupo:
        campos_plan = [{'id': cifra.id, 'agregado': 'count'}]
        agrupar = []
    else:
        campos_plan = [{'id': cifra.id, 'agregado': agregado if agregado != 'count' else 'count'}]
    forma, periodos, grano = _forma_de(pregunta, agregado if not (agregado == 'count' and grupo) else 'count')
    tope = 100 if forma == 'grafica' else _limite(pregunta, limite)
    return {
        'campos': campos_plan,
        'filtros': filtros,
        'agrupar': agrupar,
        'orden': {'id': cifra.id, 'sentido': _sentido(pregunta)},
        'limite': tope,
        'forma': forma,
        'periodos': periodos,
        'grano': grano,
    }


def leer_plan(texto):
    if not texto:
        return None
    inicio = texto.find('{')
    fin = texto.rfind('}')
    if inicio < 0 or fin < inicio:
        return None
    try:
        data = json.loads(texto[inicio:fin + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not data:
        return None
    return data


def validar_plan(data, campos, limite=20):
    """Plan normalizado, None si viene vacío y False si nombra un campo ajeno al catálogo."""
    if not isinstance(data, dict) or not data:
        return None
    por_id = {campo.id: campo for campo in campos}

    def entero(valor):
        try:
            return int(valor)
        except (TypeError, ValueError):
            return None

    def conocido(valor):
        numero = entero(valor)
        if numero is None or numero not in por_id:
            return False
        return numero

    vistos = []
    for item in data.get('campos') or []:
        if not isinstance(item, dict):
            return False
        numero = conocido(item.get('id'))
        if numero is False:
            return False
        agregado = str(item.get('agregado') or '').lower()
        if agregado not in _AGREGADOS:
            agregado = 'sum' if por_id[numero].papel == 'cifra' else 'ninguno'
        visto = {'id': numero, 'agregado': agregado}
        if item.get('titulo'):
            visto['titulo'] = str(item.get('titulo'))
        vistos.append(visto)
    filtros = []
    for item in data.get('filtros') or []:
        if not isinstance(item, dict):
            return False
        numero = conocido(item.get('id'))
        if numero is False:
            return False
        operador = str(item.get('op') or '=').lower()
        if operador not in _OPERADORES:
            return False
        filtro = {'id': numero, 'op': operador, 'valor': str(item.get('valor') or '').strip()}
        if item.get('valor2') not in (None, ''):
            filtro['valor2'] = str(item.get('valor2')).strip()
        if operador not in ('vacio', 'no_vacio') and not _VALOR.fullmatch(filtro['valor']):
            return False
        if operador == 'between' and not _VALOR.fullmatch(filtro.get('valor2') or ''):
            return False
        filtros.append(filtro)
    agrupar = []
    grupos = data.get('agrupar') or []
    if isinstance(grupos, int):
        grupos = [grupos]
    for valor in grupos:
        numero = conocido(valor)
        if numero is False:
            return False
        agrupar.append(numero)
    if not vistos and filtros:
        vistos.append({'id': filtros[0]['id'], 'agregado': 'count'})
    if not vistos and agrupar:
        vistos.append({'id': agrupar[0], 'agregado': 'ninguno'})
    if not vistos:
        return None
    orden = data.get('orden') or {}
    sentido = 'asc' if str((orden or {}).get('sentido') or '').lower() == 'asc' else 'desc'
    orden_id = conocido(orden.get('id')) if isinstance(orden, dict) and orden.get('id') not in (None, '') else vistos[0]['id']
    if orden_id is False:
        return False
    completo = bool(data.get('completo'))
    try:
        tope = int(data.get('limite') or limite or 20)
    except (TypeError, ValueError):
        tope = 20
    if tope < 1:
        tope = 1
    if tope > 100 and not completo:
        tope = 100
    forma = str(data.get('forma') or '').lower()
    if forma not in ('tabla', 'grafica', 'listado'):
        forma = 'listado' if vistos and all(item['agregado'] == 'ninguno' for item in vistos) and not agrupar else 'tabla'
    periodos = []
    for valor in data.get('periodos') or []:
        try:
            anio = int(valor)
        except (TypeError, ValueError):
            continue
        if 2000 <= anio <= 2100 and anio not in periodos:
            periodos.append(anio)
    grano = 'mes' if str(data.get('grano') or '').lower() == 'mes' else 'ejercicio'
    return {
        'campos': vistos,
        'filtros': filtros,
        'agrupar': agrupar,
        'orden': {'id': orden_id, 'sentido': sentido},
        'limite': tope,
        'completo': completo,
        'forma': forma,
        'periodos': periodos,
        'grano': grano,
    }


def _grupos(relaciones):
    grupos = {}
    for relacion in relaciones or []:
        grupos.setdefault((relacion.source_id, relacion.target_id), []).append(relacion)
    return grupos


def _vecinos(nodo, grupos):
    salida = {}
    for (origen, destino), relaciones in grupos.items():
        if origen == nodo:
            salida.setdefault(destino, []).extend(relaciones)
        elif destino == nodo:
            salida.setdefault(origen, []).extend(relaciones)
    return salida


def _ruta(origen, destino, grupos, tope=4):
    if origen == destino:
        return []
    cola = deque([(origen, [])])
    vistos = {origen}
    while cola:
        nodo, camino = cola.popleft()
        if len(camino) >= tope:
            continue
        for otro, relaciones in _vecinos(nodo, grupos).items():
            if otro in vistos:
                continue
            nuevo = camino + [(nodo, otro, relaciones)]
            if otro == destino:
                return nuevo
            vistos.add(otro)
            cola.append((otro, nuevo))
    return None


def _ident(nombre, dialecto):
    if not re.fullmatch(r'[a-z_][a-z0-9_]*', nombre or ''):
        return None
    if dialecto == 'sqlserver':
        return f'[{nombre}]'
    return f'"{nombre}"'


def _literal(valor, numerico=False):
    texto = str(valor or '').strip()
    if not _VALOR.fullmatch(texto):
        return None
    if numerico and re.fullmatch(r'-?\d+(?:[.,]\d+)?', texto):
        return texto.replace(',', '.')
    return "'" + texto.replace("'", "''") + "'"


def _condicion(alias, columna, filtro, dialecto):
    operador = filtro['op']
    if operador == 'vacio':
        if dialecto == 'sqlserver':
            return f"({alias}.{columna} IS NULL OR LTRIM(RTRIM(CAST({alias}.{columna} AS varchar(200)))) = '')"
        return f"({alias}.{columna} IS NULL OR BTRIM({alias}.{columna}::text) = '')"
    if operador == 'no_vacio':
        if dialecto == 'sqlserver':
            return f"({alias}.{columna} IS NOT NULL AND LTRIM(RTRIM(CAST({alias}.{columna} AS varchar(200)))) <> '')"
        return f"({alias}.{columna} IS NOT NULL AND BTRIM({alias}.{columna}::text) <> '')"
    if operador == 'like':
        comodin = _literal(filtro.get('valor'))
        if not comodin:
            return None
        limpio = comodin[1:-1].replace('%', '').replace('_', '')
        comparador = 'LIKE' if dialecto == 'sqlserver' else 'ILIKE'
        return f"{alias}.{columna} {comparador} '%{limpio}%'"
    if operador == 'between':
        inicio = _literal(filtro.get('valor'), numerico=True)
        fin = _literal(filtro.get('valor2'), numerico=True)
        if not inicio or not fin:
            return None
        return f'{alias}.{columna} BETWEEN {inicio} AND {fin}'
    numerico = bool(filtro.get('numerico')) or operador in ('>', '<', '>=', '<=')
    derecho = _literal(filtro.get('valor'), numerico=numerico)
    if not derecho:
        return None
    return f'{alias}.{columna} {operador} {derecho}'


def _expr_texto(expr, dialecto):
    if dialecto == 'sqlserver':
        return f"LTRIM(RTRIM(CAST({expr} AS varchar(200))))"
    return f'BTRIM({expr}::text)'


def _tabla_base(plan, campos):
    por_id = {campo.id: campo for campo in campos}
    ids = []
    for item in plan['campos']:
        if item['agregado'] in ('sum', 'avg', 'min', 'max'):
            ids.append(por_id[item['id']].source_id)
    for item in plan['filtros']:
        ids.append(por_id[item['id']].source_id)
    for item in plan['campos']:
        ids.append(por_id[item['id']].source_id)
    for grupo in plan['agrupar']:
        ids.append(por_id[grupo].source_id)

    def tiene_anio(source_id):
        return any(campo.source_id == source_id and campo.field_name in _ANIOS for campo in campos)

    unicos = []
    for source_id in ids:
        if source_id not in unicos:
            unicos.append(source_id)
    if not unicos:
        return None
    unicos.sort(key=lambda source_id: (0 if tiene_anio(source_id) else 1, ids.index(source_id)))
    return unicos[0]


def _enganchar(base, destino, grupos, alias, joins, columnas, dialecto, contador):
    if destino in alias:
        return contador, True
    camino = _ruta(base, destino, grupos)
    if camino is None:
        return contador, False
    for padre, hijo, relaciones in camino:
        if hijo in alias:
            continue
        if padre not in alias:
            return contador, False
        pares = []
        tabla = None
        for relacion in relaciones:
            pieza = _fisico_de_relacion(relacion, padre, columnas)
            if not pieza:
                return contador, False
            nuevo, local, par = pieza
            if nuevo != hijo or par in pares:
                continue
            pares.append(par)
            tabla = local
        if not pares or not tabla:
            return contador, False
        nombre = _ident(tabla, dialecto)
        if not nombre:
            return contador, False
        alias_hijo = f't{contador}'
        contador += 1
        condiciones = []
        for izquierda, derecha in pares:
            izq = _ident(izquierda, dialecto)
            der = _ident(derecha, dialecto)
            if not izq or not der:
                return contador, False
            condiciones.append(f'{alias[padre]}.{izq} = {alias_hijo}.{der}')
        alias[hijo] = alias_hijo
        joins.append(f'JOIN {nombre} {alias_hijo} ON ' + ' AND '.join(condiciones))
    return contador, destino in alias


def _preparar_desde(plan, campos, relaciones, columnas, empresa, dialecto, base):
    """FROM, alias y filtro de empresa. None si no hay cruce o columna de empresa."""
    por_id = {campo.id: campo for campo in campos}
    local = next(campo.local for campo in campos if campo.source_id == base)
    tabla = _ident(local, dialecto)
    if not tabla:
        return None
    grupos = _grupos(relaciones)
    alias = {base: 't1'}
    joins = []
    contador = 2
    destinos = [por_id[item['id']].source_id for item in plan['campos']]
    destinos.extend(por_id[item['id']].source_id for item in plan['filtros'])
    destinos.extend(por_id[grupo].source_id for grupo in plan['agrupar'])
    for destino in destinos:
        contador, bien = _enganchar(base, destino, grupos, alias, joins, columnas, dialecto, contador)
        if not bien:
            return None
    empresa_col = _ident(_columna_de(campos, base, _EMPRESAS, columnas.get(base, set())), dialecto)
    if not empresa_col:
        return None
    where = [f't1.{empresa_col} = {int(empresa)}']
    for item in plan['filtros']:
        campo = por_id[item['id']]
        columna = _ident(nombre_fisico(campo, columnas.get(campo.source_id, set())), dialecto)
        if not columna:
            return None
        condicion = _condicion(alias[campo.source_id], columna, item, dialecto)
        if not condicion:
            return None
        where.append(condicion)
    return por_id, alias, joins, tabla, where


def _compilar_listado(plan, campos, relaciones, columnas, empresa, dialecto):
    por_id = {campo.id: campo for campo in campos}
    cuentas = {}
    for item in plan['campos']:
        origen = por_id[item['id']].source_id
        cuentas[origen] = cuentas.get(origen, 0) + 1
    base = max(cuentas, key=lambda origen: (cuentas[origen], -origen))
    preparado = _preparar_desde(plan, campos, relaciones, columnas, empresa, dialecto, base)
    if not preparado:
        return None
    _por_id, alias, joins, tabla, where = preparado
    selects = []
    for alias_col, _titulo in _alias_columnas(plan, campos):
        item = plan['campos'][len(selects)]
        campo = por_id[item['id']]
        columna = _ident(nombre_fisico(campo, columnas.get(campo.source_id, set())), dialecto)
        nombre = _ident(alias_col, dialecto)
        if not columna or not nombre:
            return None
        selects.append(f'{alias[campo.source_id]}.{columna} AS {nombre}')
    orden = ' ORDER BY 1 ASC'
    if plan.get('completo'):
        select = 'SELECT ' + ', '.join(selects)
        cola = ''
    elif dialecto == 'sqlserver':
        select = f'SELECT TOP {int(plan["limite"])} ' + ', '.join(selects)
        cola = ''
    else:
        select = 'SELECT ' + ', '.join(selects)
        cola = f' LIMIT {int(plan["limite"])}'
    sql = f'{select} FROM {tabla} t1 {" ".join(joins)} WHERE {" AND ".join(where)}{orden}{cola}'
    return ' '.join(sql.split())


def _compilar_grafica(plan, campos, relaciones, columnas, empresa, dialecto):
    periodos = [int(anio) for anio in (plan.get('periodos') or [])]
    por_id = {campo.id: campo for campo in campos}
    medida = next((por_id[item['id']] for item in plan['campos'] if item['agregado'] in ('sum', 'avg', 'min', 'max')), None)
    if medida is None:
        return None
    base = medida.source_id
    preparado = _preparar_desde(plan, campos, relaciones, columnas, empresa, dialecto, base)
    if not preparado:
        return None
    _por_id, alias, joins, tabla, where = preparado
    anio = _ident(_columna_de(campos, base, _ANIOS, columnas.get(base, set())), dialecto)
    if not anio:
        return None
    columna = _ident(nombre_fisico(medida, columnas.get(base, set())), dialecto)
    if not columna:
        return None
    agregado = next(item['agregado'] for item in plan['campos'] if por_id[item['id']].id == medida.id)
    expr = f'{agregado.upper()}({alias[base]}.{columna})'
    fecha = _ident(_columna_de(campos, base, _FECHAS, columnas.get(base, set())), dialecto)
    if periodos:
        lista = ', '.join(str(anio_valor) for anio_valor in periodos)
        where.append(f'{alias[base]}.{anio} IN ({lista})')
    if plan.get('grano') == 'mes' and fecha:
        if dialecto == 'sqlserver':
            label = f'DATEPART(MONTH, {alias[base]}.{fecha})'
        else:
            label = f'EXTRACT(MONTH FROM {alias[base]}.{fecha})'
        if len(periodos) >= 2:
            select = f'SELECT {label} AS label, {alias[base]}.{anio} AS serie, {expr} AS val, COUNT(*) AS ops'
            group = ' GROUP BY 1, 2 ORDER BY 2, 1'
        else:
            select = f'SELECT {label} AS label, {expr} AS val, COUNT(*) AS ops'
            group = ' GROUP BY 1 ORDER BY 1'
    elif len(periodos) >= 2:
        select = f'SELECT {alias[base]}.{anio} AS label, {expr} AS val, COUNT(*) AS ops'
        group = ' GROUP BY 1 ORDER BY 1'
    else:
        return None
    sql = f'{select} FROM {tabla} t1 {" ".join(joins)} WHERE {" AND ".join(where)}{group}'
    return ' '.join(sql.split())


def _medidas_de_apoyo(alias_medida, columnas_medida, agregado, dialecto):
    """Coste y número de albaranes cuando la tabla los tiene junto al importe."""
    if agregado not in ('sum', 'avg'):
        return ''
    partes = []
    if 'importecoste' in (columnas_medida or set()):
        col = _ident('importecoste', dialecto)
        if col:
            partes.append(f'{agregado.upper()}({alias_medida}.{col}) AS coste')
    claves = [
        nombre for nombre in ('ejercicioalbaran', 'seriealbaran', 'numeroalbaran')
        if nombre in (columnas_medida or set())
    ]
    if len(claves) == 3:
        cols = ', '.join(f'{alias_medida}.{_ident(nombre, dialecto)}' for nombre in claves)
        partes.append(f'COUNT(DISTINCT ({cols})) AS ops')
    elif columnas_medida:
        partes.append('COUNT(*) AS ops')
    if not partes:
        return ''
    return ', ' + ', '.join(partes)


def compilar_plan(plan, campos, relaciones, columnas, empresa, year, dialecto='postgres'):
    """SELECT del plan. None si falta un cruce, una columna o el valor no es seguro."""
    if not plan or not campos:
        return None
    if plan.get('forma') == 'listado' or (
        plan.get('campos') and all(item.get('agregado') == 'ninguno' for item in plan['campos']) and not plan.get('agrupar')
    ):
        return _compilar_listado(plan, campos, relaciones, columnas, empresa, dialecto)
    if plan.get('forma') == 'grafica':
        grafica = _compilar_grafica(plan, campos, relaciones, columnas, empresa, dialecto)
        if grafica or len(plan.get('periodos') or []) >= 2:
            return grafica
    por_id = {campo.id: campo for campo in campos}
    base = _tabla_base(plan, campos)
    if base is None or not any(campo.source_id == base for campo in campos):
        return None
    local = next(campo.local for campo in campos if campo.source_id == base)
    tabla = _ident(local, dialecto)
    if not tabla:
        return None
    grupos = _grupos(relaciones)
    alias = {base: 't1'}
    joins = []
    contador = 2
    destinos = []
    for item in plan['campos']:
        destinos.append(por_id[item['id']].source_id)
    for item in plan['filtros']:
        destinos.append(por_id[item['id']].source_id)
    for grupo in plan['agrupar']:
        destinos.append(por_id[grupo].source_id)
    for destino in destinos:
        contador, bien = _enganchar(base, destino, grupos, alias, joins, columnas, dialecto, contador)
        if not bien:
            return None
    empresa_col = _ident(_columna_de(campos, base, _EMPRESAS, columnas.get(base, set())), dialecto)
    if not empresa_col:
        return None
    where = [f't1.{empresa_col} = {int(empresa)}']
    filtra_fecha = False
    for item in plan['filtros']:
        campo = por_id[item['id']]
        if campo.field_name in _ANIOS or campo.papel == 'fecha':
            filtra_fecha = True
        columna = _ident(nombre_fisico(campo, columnas.get(campo.source_id, set())), dialecto)
        if not columna:
            return None
        condicion = _condicion(alias[campo.source_id], columna, item, dialecto)
        if not condicion:
            return None
        where.append(condicion)
    if not filtra_fecha and year is not None:
        anio_col = _ident(_columna_de(campos, base, _ANIOS, columnas.get(base, set())), dialecto)
        if anio_col:
            where.append(f't1.{anio_col} = {int(year)}')
    if plan.get('cuenta_filas'):
        sql = f'SELECT COUNT(*) AS registros FROM {tabla} t1 WHERE {" AND ".join(where)}'
        return ' '.join(sql.split())
    medida = por_id[plan['campos'][0]['id']]
    col_medida = _ident(nombre_fisico(medida, columnas.get(medida.source_id, set())), dialecto)
    if not col_medida:
        return None
    alias_medida = alias[medida.source_id]
    agregado = plan['campos'][0]['agregado']
    expr = f'{alias_medida}.{col_medida}'
    if agregado == 'count':
        valor = f'COUNT(DISTINCT {expr})'
    elif agregado == 'ninguno':
        valor = f'MAX({expr})' if plan['agrupar'] else expr
    else:
        valor = f'{agregado.upper()}({expr})'
    extra = _medidas_de_apoyo(alias_medida, columnas.get(medida.source_id, set()), agregado, dialecto)
    group = ''
    if plan['agrupar']:
        corte = por_id[plan['agrupar'][0]]
        grupo, visible = _etiqueta(corte, campos, columnas)
        grupo = _ident(grupo, dialecto)
        visible = _ident(visible, dialecto)
        if not grupo or not visible:
            return None
        alias_corte = alias[corte.source_id]
        if visible == grupo:
            select = f'SELECT {alias_corte}.{grupo} AS label, {valor} AS val{extra}'
            group = ' GROUP BY 1'
        else:
            select = (
                f"SELECT COALESCE(NULLIF({_expr_texto(f'MAX({alias_corte}.{visible})', dialecto)}, ''), "
                f"{_expr_texto(f'MAX({alias_corte}.{grupo})', dialecto)}) AS label, {valor} AS val{extra}"
            )
            group = f' GROUP BY {alias_corte}.{grupo}'
    else:
        select = f"SELECT 'Total' AS label, {valor} AS val{extra}"
    sentido = 'ASC' if plan['orden']['sentido'] == 'asc' else 'DESC'
    orden = ' ORDER BY val ' + sentido
    sin_corte = bool(plan.get('completo')) or plan.get('limite') in (None, '')
    if sin_corte:
        cola = ''
    elif dialecto == 'sqlserver':
        select = select.replace('SELECT ', f'SELECT TOP {int(plan["limite"])} ', 1)
        cola = ''
    else:
        cola = f' LIMIT {int(plan["limite"])}'
    sql = f'{select} FROM {tabla} t1 {" ".join(joins)} WHERE {" AND ".join(where)}{group}{orden}{cola}'
    return ' '.join(sql.split())


def _campos_modelo(pregunta, campos, relaciones):
    folded = _plegar(pregunta)
    directos = [campo for campo in campos if _puntos_campo(campo, folded) > 0 or any(
        _contiene(campo, raices) and re.search(r'\b' + concepto + r'\w*\b', folded)
        for concepto, raices in _CONCEPTOS.items()
    )]
    tablas = {campo.source_id for campo in directos}
    vecinos = set(tablas)
    for relacion in relaciones or []:
        if relacion.source_id in tablas or relacion.target_id in tablas:
            vecinos.add(relacion.source_id)
            vecinos.add(relacion.target_id)
    elegidos = [
        campo for campo in campos
        if campo.source_id in vecinos and (campo.papel != 'dato' or campo in directos or campo.is_key)
    ]
    elegidos.sort(key=lambda campo: _puntos_campo(campo, folded), reverse=True)
    return elegidos[:80]


def _pedir_plan(pregunta, campos, relaciones, limite):
    from datia.services.ollama_service import OllamaService
    lineas = []
    for campo in _campos_modelo(pregunta, campos, relaciones):
        lineas.append(
            f"{campo.id}|{campo.source_table}|{campo.business_name or campo.field_name}|{campo.papel}"
        )
    if not lineas:
        return None
    prompt = (
        'Devuelve solo un JSON. No escribas SQL ni cifras.\n'
        'Los id solo pueden ser los de esta lista. Formato id|tabla|campo|papel:\n'
        + '\n'.join(lineas)
        + '\nClaves:\n'
        'campos: [{id, agregado: sum|count|avg|min|max|ninguno}]\n'
        'filtros: [{id, op: =|<>|>|<|>=|<=|like|between|vacio|no_vacio, valor, valor2}]\n'
        'agrupar: [id]\n'
        'orden: {id, sentido: asc|desc}\n'
        f'limite: entero de 1 a {int(limite or 20)}\n'
        'forma: tabla|grafica|listado\n'
        'periodos: [año, año]\n'
        'grano: mes|ejercicio\n'
        'Listado: varios campos con agregado ninguno, sin inventar un importe.\n'
        'Grafica comparativa: forma grafica, grano mes, periodos con los años de la pregunta, un solo campo sum.\n'
        'Usa like para un nombre y = para un codigo. La empresa ya se añade. No filtres el año si rellenas periodos.\n'
        'Si la pregunta no se puede leer con estos campos, devuelve {}\n'
        f'Pregunta: {pregunta}\nJSON:\n'
    )
    texto = OllamaService().generate_text(
        prompt,
        timeout=45,
        model='qwen2.5:14b-instruct-q4_k_m',
        stream=False,
        options={'temperature': 0, 'num_predict': 280},
    )
    return leer_plan(texto)


def _rotulo_pregunta(pregunta):
    texto = " ".join((pregunta or "").split())
    if not texto:
        return ""
    if len(texto) > 90:
        texto = texto[:87].rstrip() + "..."
    return texto[0].upper() + texto[1:]


def _titulo(plan, campos):
    por_id = {campo.id: campo for campo in campos}
    medida = por_id[plan['campos'][0]['id']]
    titulo = medida.business_name or medida.field_name
    if plan['agrupar']:
        corte = por_id[plan['agrupar'][0]]
        titulo = f'{titulo} por {corte.business_name or corte.field_name}'
    if plan['filtros']:
        titulo = f'{titulo} filtrado'
    return titulo


def _probar(sql, dialecto):
    from django.db import connections
    alias = 'analytics' if 'analytics' in connections.databases else 'default'
    try:
        with connections[alias].cursor() as cur:
            if dialecto == 'sqlserver':
                cur.execute(f'SELECT TOP 0 * FROM ({sql}) AS sonda')
            else:
                cur.execute('EXPLAIN ' + sql)
        return True
    except Exception as exc:
        logger.info('Interprete: la base rechazo la consulta: %s', exc)
        return False


def _cargar():
    from types import SimpleNamespace

    from datia.models.semantic import DataField, DataRelation
    from datia.services.ai.diccionario import papel_de

    campos = []
    for field in DataField.objects.filter(is_active=True, source__is_active=True).exclude(usage_type='none').select_related('source'):
        local = field.source.get_local_table_name()
        if not local:
            continue
        papel = papel_de(field.usage_type, field.field_name, field.business_name)
        if papel is None and (field.usage_type or '').lower() == 'data':
            papel = 'dato'
        if papel is None:
            continue
        sinonimos = field.synonyms if isinstance(field.synonyms, list) else []
        campos.append(SimpleNamespace(
            id=field.id,
            papel=papel,
            field_name=field.field_name,
            business_name=field.business_name or '',
            source_id=field.source_id,
            source_table=field.source.source_table,
            local=local,
            is_key=bool(field.is_key),
            usage_type=field.usage_type,
            synonyms=sinonimos,
        ))
    relaciones = list(
        DataRelation.objects.filter(source__is_active=True, target__is_active=True)
        .select_related('source', 'target', 'from_field', 'to_field')
    )
    return campos, relaciones


def _completar_forma(plan, pregunta):
    if not plan or plan.get('forma') == 'listado':
        return plan
    periodos = list(plan.get('periodos') or []) or _periodos(pregunta)
    plan['periodos'] = periodos
    if _pide_grafica(pregunta) or _pide_mes(pregunta) or len(periodos) >= 2:
        plan['forma'] = 'grafica'
        plan['grano'] = 'mes'
        plan['limite'] = max(int(plan.get('limite') or 20), 100)
    return plan


def lectura_de_plan(plan, campos):
    """Lectura aceptada: clase, conceptos, columnas, filtros, corte, periodo y forma."""
    if not plan:
        return None
    por_id = {campo.id: campo for campo in campos}
    ids = [item.get('id') for item in (plan.get('campos') or []) if item.get('id') is not None]
    conceptos = []
    for identificador in ids + list(plan.get('agrupar') or []) + [item.get('id') for item in (plan.get('filtros') or [])]:
        campo = por_id.get(identificador)
        if campo is None:
            continue
        concepto = _concepto_de_tabla(campo.source_table)
        if concepto and concepto not in conceptos:
            conceptos.append(concepto)
    periodos = [int(anio) for anio in (plan.get('periodos') or [])]
    forma_plan = plan.get('forma') or 'tabla'
    if forma_plan == 'listado':
        clase = 'listado'
        forma = 'tabla'
        periodo = []
    elif forma_plan == 'grafica' or len(periodos) >= 2:
        clase = 'comparacion' if len(periodos) >= 2 else 'cifra'
        forma = 'grafica'
        periodo = periodos
    elif plan.get('agrupar'):
        clase = 'agrupacion'
        forma = 'tabla'
        periodo = periodos
    else:
        clase = 'cifra'
        forma = 'tabla'
        periodo = periodos
    if plan.get('completo'):
        corte = 'completo'
    else:
        corte = plan.get('limite')
    lectura = {
        'clase': clase,
        'conceptos': conceptos,
        'columnas': ids,
        'filtros': list(plan.get('filtros') or []),
        'corte': corte,
        'periodo': periodo,
        'forma': forma,
        'plan': plan,
    }
    return lectura


def _completa(lectura):
    """Sin memoria ya hay clase, concepto y forma."""
    if not isinstance(lectura, dict):
        return False
    return bool(lectura.get('clase') and lectura.get('conceptos') and lectura.get('forma'))


def _concepto_de_tabla(tabla):
    texto = _plegar(tabla)
    if 'proveedor' in texto:
        return 'proveedor'
    if 'articulo' in texto:
        return 'articulo'
    if 'cliente' in texto:
        return 'cliente'
    if 'cuenta' in texto or 'cartera' in texto:
        return 'cuenta'
    return ''


def _conceptos_nombrados(pregunta):
    folded = _plegar(pregunta)
    nombres = []
    for concepto in _CONCEPTOS:
        if re.search(r'\b' + concepto + r'\w*\b', folded) or (
            concepto == 'articulo' and re.search(r'\bproductos?\b', folded)
        ):
            nombres.append(concepto)
    if _es_venta(pregunta) and 'cliente' not in nombres:
        nombres.append('cliente')
    if _es_compra(pregunta) and 'proveedor' not in nombres:
        nombres.append('proveedor')
    return nombres


def _variantes_de_numero(palabra):
    """La misma palabra en singular y en plural."""
    formas = {palabra}
    if len(palabra) > 4 and palabra.endswith('es'):
        formas.add(palabra[:-2])
    if len(palabra) > 3 and palabra.endswith('s'):
        formas.add(palabra[:-1])
    return formas


def _es_palabra_de_frase(palabra):
    for forma in _variantes_de_numero(palabra):
        if forma in _PALABRAS_DE_FRASE or forma in _ATRIBUTOS or _normalizar_concepto(forma):
            return True
    return False


def _dato_no_mapeado(pregunta, campos):
    """La frase nombra un dato concreto que no está en el catálogo."""
    folded = _plegar(pregunta)
    for palabra in re.findall(r'\b(?:el|la|los|las)\s+([a-z]{4,})\b', folded):
        if _es_palabra_de_frase(palabra):
            continue
        if any(
            _puntos_campo(campo, forma) > 0
            for campo in campos
            for forma in _variantes_de_numero(palabra)
        ):
            continue
        return True
    return False


def _clave_de_negocio(campo):
    texto = _plegar(f'{getattr(campo, "field_name", "")} {getattr(campo, "business_name", "")}')
    return not any(token in texto for token in _TECNICA)


_LADO_TEXTO = {
    'cliente': ('cliente', 'clientes'),
    'proveedor': ('proveedor', 'proveedores'),
    'articulo': ('artículo', 'artículos'),
    'cuenta': ('cuenta', 'cuentas'),
}


def _ambiguedad_conceptos(pregunta, campos):
    if _estado_facturado(pregunta):
        folded = _plegar(pregunta)
        cliente = bool(re.search(r'\b(clientes?|ventas?)\b', folded))
        proveedor = bool(re.search(r'\b(proveedor(?:es)?|compras?)\b', folded))
        if not (cliente and proveedor):
            return None
    nombrados = _conceptos_nombrados(pregunta)
    if len(nombrados) == 1:
        return None
    if len(nombrados) >= 2 and {'cliente', 'proveedor'} <= set(nombrados):
        claves = [concepto for concepto in ('cliente', 'proveedor') if concepto in nombrados]
        return {'tipo': 'concepto', 'claves': claves, 'opciones': claves}
    if nombrados:
        return None
    encajan = []
    folded = _plegar(pregunta)
    for campo in campos or []:
        if _puntos_campo(campo, folded) <= 0:
            continue
        concepto = _concepto_de_tabla(campo.source_table)
        if concepto and concepto not in encajan:
            encajan.append(concepto)
    if len(encajan) < 2:
        return None
    return {'tipo': 'concepto', 'claves': encajan, 'opciones': list(encajan)}


def _ambiguedad_relaciones(pregunta, campos, relaciones, plan):
    if not plan or not relaciones:
        return None
    por_id = {campo.id: campo for campo in campos}
    fuentes = set()
    identificadores = [item.get('id') for item in (plan.get('campos') or [])]
    identificadores += [item.get('id') for item in (plan.get('filtros') or [])]
    identificadores += list(plan.get('agrupar') or [])
    for identificador in identificadores:
        campo = por_id.get(identificador)
        if campo is not None:
            fuentes.add(campo.source_id)
    folded = _plegar(pregunta)
    pares = {}
    for relacion in relaciones:
        par = (relacion.source_id, relacion.target_id)
        if par[0] not in fuentes or par[1] not in fuentes:
            continue
        if not _clave_de_negocio(relacion.from_field):
            continue
        pares.setdefault(par, []).append(relacion.from_field)
    for par, campos_clave in pares.items():
        vistos = []
        elegidos = []
        for campo in campos_clave:
            if campo.id in vistos:
                continue
            vistos.append(campo.id)
            elegidos.append(campo)
        if len(elegidos) < 2:
            continue
        if any(_puntos_campo(campo, folded) > 0 for campo in elegidos):
            continue
        return {
            'tipo': 'relacion',
            'claves': [campo.id for campo in elegidos],
            'opciones': [campo.business_name or campo.field_name for campo in elegidos],
            'par': [par[0], par[1]],
        }
    return None


def _ambiguedad(pregunta, campos, relaciones, plan, solo_relacion=False):
    """Dos conceptos o dos relaciones. None si la frase ya deja una sola lectura."""
    if not solo_relacion:
        conceptos = _ambiguedad_conceptos(pregunta, campos)
        if conceptos:
            return conceptos
    return _ambiguedad_relaciones(pregunta, campos, relaciones, plan)


def _dos_lecturas(pregunta, campos, relaciones, plan):
    return _ambiguedad(pregunta, campos, relaciones, plan) is not None


def _anio_del_hilo(lectura):
    if not isinstance(lectura, dict):
        return None
    origenes = [lectura.get('periodo'), (lectura.get('plan') or {}).get('periodos')]
    for origen in origenes:
        if not origen:
            continue
        try:
            return int(origen[-1])
        except (TypeError, ValueError, IndexError):
            continue
    return None


def _lado_unico(lectura, claves):
    if not isinstance(lectura, dict) or not claves:
        return ''
    conceptos = list(lectura.get('conceptos') or [])
    plan = lectura.get('plan') or {}
    if plan.get('lado') == 'venta':
        conceptos.append('cliente')
    if plan.get('lado') == 'compra':
        conceptos.append('proveedor')
    presentes = []
    for clave in claves:
        if clave in conceptos and clave not in presentes:
            presentes.append(clave)
    if len(presentes) == 1:
        return presentes[0]
    return ''


def _texto_ambiguedad(pregunta, ambigua):
    claves = list(ambigua.get('claves') or [])
    opciones = list(ambigua.get('opciones') or [])
    if ambigua.get('tipo') == 'relacion' and len(opciones) >= 2:
        return f'¿Quieres el cruce por {opciones[0]} o por {opciones[1]}?'
    if len(claves) >= 2 and all(clave in _LADO_TEXTO for clave in claves[:2]):
        uno, otro = _LADO_TEXTO[claves[0]], _LADO_TEXTO[claves[1]]
        if _pide_cuenta_de_documento(pregunta):
            documento = 'pedido' if _documento(pregunta) == 'pedido' else 'albarán'
            return (
                f'¿Quieres el número de líneas del {documento} de {uno[0]} '
                f'o del {documento} de {otro[0]}?'
            )
        if 'razon' in _plegar(pregunta):
            return f'¿Quieres la razón social de {uno[1]} o de {otro[1]}?'
        return f'¿Quieres {uno[1]} o {otro[1]}?'
    if len(opciones) >= 2:
        return f'¿Quieres {opciones[0]} o {opciones[1]}?'
    return _AVISO_DOS


def _quedarse_con_la_clave(relaciones, campo_id, par):
    try:
        campo_id = int(campo_id)
    except (TypeError, ValueError):
        return relaciones
    if not par or len(par) != 2:
        return relaciones
    try:
        par = (int(par[0]), int(par[1]))
    except (TypeError, ValueError):
        return relaciones
    salida = []
    for relacion in relaciones or []:
        extremos = (relacion.source_id, relacion.target_id)
        if extremos != par and extremos != (par[1], par[0]):
            salida.append(relacion)
            continue
        ids = {
            getattr(getattr(relacion, 'from_field', None), 'id', None),
            getattr(getattr(relacion, 'to_field', None), 'id', None),
        }
        if campo_id in ids:
            salida.append(relacion)
    return salida


def _menciona_opcion(pregunta, clave, texto):
    folded = _plegar(pregunta)
    if isinstance(clave, str) and clave in _CONCEPTOS:
        return bool(re.search(r'\b' + re.escape(clave) + r'\w*\b', folded))
    piezas = [token for token in _trocear(str(texto)) if token not in _GENERICOS and len(token) >= 4]
    return bool(piezas) and all(
        re.search(r'\b' + re.escape(token) + r'\w*\b', folded) for token in piezas
    )


def _solo_es_eleccion(pregunta, clave, texto):
    resto = _plegar(pregunta)
    for ruido in (
        'de', 'del', 'el', 'la', 'los', 'las', 'albaran', 'pedido', 'linea', 'numero',
        'quiero', 'opcion', 'esa', 'eso', 'por', 'cruce', 'un', 'una',
    ):
        resto = re.sub(r'\b' + ruido + r'\w*\b', ' ', resto)
    if isinstance(clave, str) and clave in _CONCEPTOS:
        resto = re.sub(r'\b' + re.escape(clave) + r'\w*\b', ' ', resto)
    else:
        for token in _trocear(str(texto)):
            resto = re.sub(r'\b' + re.escape(token) + r'\w*\b', ' ', resto)
    return ' '.join(resto.split()) == ''


def _elige_pendiente(pregunta, pendiente):
    if not isinstance(pendiente, dict):
        return None
    claves = pendiente.get('claves') or []
    opciones = pendiente.get('opciones') or []
    aciertos = []
    for indice, clave in enumerate(claves):
        texto = opciones[indice] if indice < len(opciones) else clave
        if _menciona_opcion(pregunta, clave, texto) and _solo_es_eleccion(pregunta, clave, texto):
            aciertos.append(clave)
    if len(aciertos) == 1:
        return aciertos[0]
    return None


def _aplicar_anio(plan, pregunta, lectura, heredar):
    if not plan or plan.get('periodos') or _periodos(pregunta) or not heredar:
        return False
    if plan.get('forma') == 'listado':
        return False
    anio = _anio_del_hilo(lectura)
    if not anio:
        return False
    plan['periodos'] = [anio]
    return True


def _completar(pregunta, lectura, campos, limite):
    """Rellena solo los huecos. Lo que la frase dice sustituye a esa parte."""
    import copy
    plan = copy.deepcopy((lectura or {}).get('plan') or {})
    if not plan.get('campos'):
        return None
    hereda = ['filtros', 'columnas', 'concepto', 'corte', 'periodo', 'forma']
    sustituye = []
    folded = _plegar(pregunta)
    periodos = _periodos(pregunta)
    if periodos:
        plan['periodos'] = periodos
        if _pide_grafica(pregunta) or _pide_mes(pregunta) or len(periodos) >= 2:
            plan['forma'] = 'grafica'
            plan['grano'] = 'mes'
        sustituye.append('periodo')
        hereda.remove('periodo')
    if _pide_conjunto(pregunta):
        plan['completo'] = True
        plan['limite'] = None
        agregado = any(
            item.get('agregado') not in (None, '', 'ninguno')
            for item in (plan.get('campos') or [])
        ) or bool(plan.get('agrupar'))
        if not agregado and plan.get('forma') != 'grafica':
            plan['forma'] = 'listado'
        sustituye.append('corte')
        hereda.remove('corte')
    elif _corte(pregunta):
        plan['completo'] = False
        plan['limite'] = _corte(pregunta)
        sustituye.append('corte')
        hereda.remove('corte')
    hallado = re.search(r'\bpor\s+(cliente|articulo|producto|proveedor|cuenta)s?\b', folded)
    if hallado:
        grupo = _normalizar_concepto(hallado.group(1))
        lado = _lado(pregunta) or ((lectura.get('conceptos') or [''])[0])
        campo = _campo_de(campos, _CONCEPTOS[grupo], lado, maestro=True)
        if campo is None:
            return None
        plan['agrupar'] = [campo.id]
        sustituye.append('agrupacion')
    atributos = [
        raiz for raiz in _ATRIBUTOS
        if re.search(r'\b' + raiz + r'\w*\b', folded)
        and not re.search(r'\b(importe|total|suma|ventas|compras)\b', folded)
    ]
    if atributos:
        concepto = _grupo(pregunta) or ((lectura.get('conceptos') or [None])[0])
        columnas = _columnas_lista(pregunta, campos, concepto, _lado(pregunta))
        if not columnas:
            return None
        plan['campos'] = [
            {'id': campo.id, 'agregado': 'ninguno', 'titulo': titulo}
            for campo, titulo in columnas
        ]
        plan['forma'] = 'listado'
        plan['agrupar'] = []
        plan['filtros'] = []
        sustituye.append('columna')
        if 'columnas' in hereda:
            hereda.remove('columnas')
    if _pide_grafica(pregunta) and 'forma' not in sustituye and plan.get('forma') != 'grafica':
        plan['forma'] = 'grafica'
        plan['grano'] = 'mes'
        sustituye.append('forma')
        if 'forma' in hereda:
            hereda.remove('forma')
    if not sustituye:
        return None
    return plan, hereda, sustituye


def _recorrido(vinculo, lectura, sustituye):
    if vinculo == 'rechazo':
        return 'La frase se ha rechazado. No queda una cifra ni un listado de la empresa.'
    if vinculo == 'aviso':
        return 'La frase admite dos lecturas. No se ha mezclado ninguna cifra.'
    clase = (lectura or {}).get('clase') or 'lectura'
    partes = [f'La frase es una {clase}.']
    if vinculo == 'sola':
        partes.append('No hereda filtros, columnas, concepto, corte ni periodo.')
    elif sustituye:
        partes.append('Sustituye ' + ', '.join(sustituye) + '.')
    corte = (lectura or {}).get('corte')
    if corte == 'completo':
        partes.append('El corte es el conjunto entero.')
    elif isinstance(corte, int):
        partes.append(f'El corte es de {corte} filas.')
    return ' '.join(partes)


def _marcar(salida, vinculo, lectura, hereda, sustituye):
    publica = {clave: lectura.get(clave) for clave in _CLAVES_LECTURA}
    publica['plan'] = lectura.get('plan')
    salida['vinculo'] = vinculo
    salida['lectura'] = publica
    salida['hereda'] = list(hereda or [])
    salida['sustituye'] = list(sustituye or [])
    salida['recorrido'] = _recorrido(vinculo, publica, sustituye)
    return salida


def _rechazo():
    salida = _no_esta()
    salida['reply']['vinculo'] = 'rechazo'
    salida['reply']['lectura'] = None
    salida['reply']['recorrido'] = _recorrido('rechazo', None, [])
    salida['vinculo'] = 'rechazo'
    salida['lectura'] = None
    return salida


def _aviso_dos(texto=None, pendiente=None):
    mensaje = texto or _AVISO_DOS
    reply = {
        'type': 'text',
        'text': mensaje,
        'answer': mensaje,
        'source': 'mapeo',
        'vinculo': 'aviso',
        'lectura': None,
        'recorrido': _recorrido('aviso', None, []),
        'pendiente': pendiente,
    }
    return {
        'vinculo': 'aviso',
        'lectura': None,
        'pendiente': pendiente,
        'reply': reply,
    }


def _aviso_de(ambigua, pregunta):
    pendiente = {
        'pregunta': pregunta,
        'tipo': ambigua.get('tipo'),
        'claves': list(ambigua.get('claves') or []),
        'opciones': list(ambigua.get('opciones') or []),
        'par': ambigua.get('par'),
    }
    return _aviso_dos(_texto_ambiguedad(pregunta, ambigua), pendiente)


def _es_frase_kilos(pregunta):
    return bool(re.search(r'\b(kilos?|kg|kilogramos?)\b', _plegar(pregunta)))


def _lado_kilos(pregunta, lado_forzado, lectura):
    if lado_forzado in ('cliente', 'proveedor'):
        return lado_forzado
    folded = _plegar(pregunta)
    venta = bool(re.search(r'\bvendid\w*\b', folded)) or _es_venta(pregunta)
    compra = bool(re.search(r'\bcomprad\w*\b', folded)) or _es_compra(pregunta)
    if venta and not compra:
        return 'cliente'
    if compra and not venta:
        return 'proveedor'
    return _lado_unico(lectura, ['cliente', 'proveedor']) or 'cliente'


def _sql_kilos_mes(lado, empresa, anio, dialecto):
    from datia.services.ai.semantic_plan import filtro_kilos
    tabla = 'datiadb_lineasalbaranproveedor' if lado == 'proveedor' else 'datiadb_lineasalbarancliente'
    if dialecto == 'sqlserver':
        mes = 'MONTH(t1.fechaalbaran)'
        origen = tabla
        articulos = 'datia_articulos'
        empresa_col, ejercicio_col = 't1.codigoempresa', 't1.ejercicioalbaran'
        cantidad = 'COALESCE(SUM(t1.unidades), 0)'
        enlace = 'a.empresa = t1.codigoempresa AND a.articulo = t1.codigoarticulo'
        unidad = filtro_kilos('a')
    else:
        mes = 'EXTRACT(MONTH FROM t1."fechaalbaran")::int'
        origen = f'"{tabla}"'
        articulos = '"datia_articulos"'
        empresa_col, ejercicio_col = 't1."codigoempresa"', 't1."ejercicioalbaran"'
        cantidad = 'COALESCE(SUM(t1."unidades"), 0)'
        enlace = 'a."empresa" = t1."codigoempresa" AND a."articulo" = t1."codigoarticulo"'
        unidad = filtro_kilos('a').replace('unidad_medida', '"unidad_medida"')
    return (
        f'SELECT {mes} AS mes, {cantidad} AS cantidad FROM {origen} t1 '
        f'JOIN {articulos} a ON {enlace} '
        f'WHERE {empresa_col} = {int(empresa)} AND {ejercicio_col} = {int(anio)} AND {unidad} '
        f'GROUP BY {mes} ORDER BY {mes}'
    )


def _texto_kilos_mes(lado, anio, filas):
    verbo = 'comprados' if lado == 'proveedor' else 'vendidos'
    lineas = [f'Kilos {verbo} por mes en {anio}.']
    total = 0.0
    for fila in filas or []:
        try:
            mes = int(fila.get('mes'))
            cantidad = float(fila.get('cantidad') or 0)
        except (TypeError, ValueError):
            continue
        total += cantidad
        nombre = _NOMBRE_MES_MEDIO.get(mes, str(mes)).capitalize()
        lineas.append(f'<tr><td>{nombre}</td><td style="text-align:right">{_euros_es(cantidad).replace(" €", "")}</td></tr>')
    if len(lineas) == 1:
        return lineas[0]
    cuerpo = ''.join(lineas[1:])
    total_txt = _euros_es(total).replace(' €', '')
    return (
        f'<div>{lineas[0]}</div>'
        '<table style="width:100%; border-collapse:collapse; margin-top:12px;">'
        '<thead><tr><th style="text-align:left">Mes</th><th style="text-align:right">Kilos</th></tr></thead>'
        f'<tbody>{cuerpo}'
        f'<tr><td>Total</td><td style="text-align:right">{total_txt}</td></tr>'
        '</tbody></table>'
    )


def _responder_kilos_mes(pregunta, empresa, ejercicio, lectura, lado_forzado, dialecto, sondear):
    anios = _periodos(pregunta)
    anio = anios[-1] if anios else (_anio_del_hilo(lectura) or ejercicio)
    try:
        anio = int(anio)
    except (TypeError, ValueError):
        return None
    lado = _lado_kilos(pregunta, lado_forzado, lectura)
    if dialecto is None:
        from datia.services.ai.semantic_plan import SemanticPlan
        dialecto = SemanticPlan.dialecto_actual()
    sql = _sql_kilos_mes(lado, empresa, anio, dialecto)
    filas = None
    if sondear:
        from datia.services.ai.open_question import OpenQuestion
        filas = OpenQuestion._ejecutar(sql)
        if filas is None:
            return None
    texto = _texto_kilos_mes(lado, anio, filas)
    reply = {
        'type': 'text',
        'text': texto,
        'answer': texto,
        'sql': sql,
        'source': 'mapeo',
        'vinculo': 'cantidad',
        'lectura': None,
    }
    return {'reply': reply, 'sql': sql, 'vinculo': 'cantidad', 'lectura': None}


def consultar(pregunta, empresa, ejercicio, limite=20, campos=None, relaciones=None, columnas=None, pedir=None, dialecto=None, sondear=True, lectura=None, pendiente=None):
    """Respuesta del mapeo, un aviso si el dato no está, o None si la frase no habla de datos mapeados."""
    try:
        empresa_id = int(empresa)
    except (TypeError, ValueError):
        return None
    try:
        return _consultar(
            pregunta, empresa_id, ejercicio, limite, campos, relaciones, columnas, pedir, dialecto, sondear, lectura, pendiente,
        )
    except Exception:
        logger.exception('Interprete: no se pudo leer la pregunta en el mapeo')
        if _dato_no_mapeado(pregunta, campos or []):
            return _rechazo()
        if _grupo(pregunta) or _es_venta(pregunta) or _es_compra(pregunta) or _tiene_valor(pregunta) or _pide_modelo(pregunta):
            return _rechazo()
        return None


def _salida(plan, campos, sql, year):
    from datia.services.ai.open_question import OpenQuestion
    ano = None if plan.get('forma') in ('listado', 'grafica') else year
    salida = OpenQuestion._match(
        sql,
        _titulo(plan, campos),
        'table',
        ano,
        source='mapeo',
        formula='Lectura de los campos mapeados, con los filtros de la pregunta y el cruce de las relaciones.',
    )
    salida['completo'] = bool(plan.get('completo'))
    if plan.get('forma') == 'listado':
        pares = _alias_columnas(plan, campos)
        salida['type'] = 'listado'
        salida['columnas'] = [alias for alias, _titulo in pares]
        salida['titulos'] = [titulo for _alias, titulo in pares]
        salida['completo'] = bool(plan.get('completo'))
        return salida
    if plan.get('forma') == 'grafica':
        salida['type'] = 'chart'
        salida['chart_type'] = 'line' if ' AS serie' in sql else 'bar'
        salida['key'] = 'evolution_comparison'
        salida['intent_meta']['is_comparison'] = ' AS serie' in sql
        periodos = plan.get('periodos') or []
        if len(periodos) >= 2:
            salida['label'] = f'Comparativa {periodos[0]} vs {periodos[-1]}'
        if _es_compra(plan.get('_pregunta') or ''):
            salida['intent_meta']['metric'] = 'purchase'
    return salida


def _cortes_del_resumen(lado):
    if lado == 'proveedor':
        return (
            ('top 10 articulos de compra', 'Artículos', 'purchase'),
            ('top 10 proveedores', 'Proveedores', 'purchase'),
        )
    return (
        ('top 10 articulos', 'Artículos', 'sales'),
        ('top 10 clientes', 'Clientes', 'sales'),
    )


def _secciones_resumen(lado, year, campos, relaciones, columnas, empresa, dialecto, sondear):
    from datia.services.security.sql_guard import SQLGuard

    secciones = []
    for frase, etiqueta, metrica in _cortes_del_resumen(lado):
        plan = plan_determinista(frase, campos, 10)
        if not plan:
            continue
        if year:
            plan['periodos'] = [int(year)]
        plan['limite'] = 10
        plan['forma'] = 'tabla'
        plan['completo'] = False
        sql = compilar_plan(plan, campos, relaciones, columnas, empresa, year, dialecto)
        if not sql or not SQLGuard.check_sql(sql).get('allowed'):
            continue
        if sondear and not _probar(sql, dialecto):
            continue
        secciones.append({'label': etiqueta, 'sql': sql, 'limit': 10, 'metric': metrica})
    return secciones


def _compilar_salida(plan, pregunta, campos, relaciones, columnas, empresa, ejercicio, dialecto, sondear):
    plan = _con_facturado(plan, pregunta, campos)
    plan = _completar_forma(plan, pregunta)
    plan['_pregunta'] = pregunta
    if dialecto is None:
        from datia.services.ai.semantic_plan import SemanticPlan
        dialecto = SemanticPlan.dialecto_actual()
    year = _anio(pregunta, ejercicio)
    if plan.get('periodos'):
        year = int(plan['periodos'][-1])
    if columnas is None:
        from datia.services.ai.compilador_mapeo import _mapa
        columnas = _mapa(campos, [])
    sql = compilar_plan(plan, campos, relaciones, columnas, empresa, year, dialecto)
    if not sql:
        return None
    from datia.services.security.sql_guard import SQLGuard
    if not SQLGuard.check_sql(sql).get('allowed'):
        logger.info('Interprete: la consulta sale de las tablas permitidas')
        return None
    if sondear and not _probar(sql, dialecto):
        return None
    salida = _salida(plan, campos, sql, year)
    if plan.get('cuenta_filas') and salida:
        salida['key'] = 'conteo'
        salida['keep_label'] = True
        lado = 'proveedor' if plan.get('lado_cuenta') == 'proveedor' else 'cliente'
        documento = 'pedido' if plan.get('documento') == 'pedido' else 'albarán'
        cuando = f' en {year}' if year else ''
        salida['label'] = f'Líneas de {documento} de {lado}{cuando}'
    if plan.get('resumen') and salida:
        salida['keep_label'] = True
        lado = 'proveedor' if plan.get('lado_cuenta') == 'proveedor' else 'cliente'
        nombre = 'compras' if lado == 'proveedor' else 'ventas'
        salida['label'] = f'Resumen de {nombre}'
        salida['anio'] = year
        salida['secciones'] = _secciones_resumen(
            lado, year, campos, relaciones, columnas, empresa, dialecto, sondear,
        )
    elif salida:
        rotulo = _rotulo_pregunta(pregunta)
        if rotulo:
            salida['label'] = rotulo
            salida['keep_label'] = True
            meta = salida.get('intent_meta') or {}
            meta['title'] = rotulo
            salida['intent_meta'] = meta
    return salida


_MESES_MEDIO = {
    'enero': 1, 'febrero': 2, 'marzo': 3, 'abril': 4, 'mayo': 5, 'junio': 6,
    'julio': 7, 'agosto': 8, 'septiembre': 9, 'setiembre': 9, 'octubre': 10,
    'noviembre': 11, 'diciembre': 12,
}
_NOMBRE_MES_MEDIO = {
    1: 'enero', 2: 'febrero', 3: 'marzo', 4: 'abril', 5: 'mayo', 6: 'junio',
    7: 'julio', 8: 'agosto', 9: 'septiembre', 10: 'octubre', 11: 'noviembre', 12: 'diciembre',
}


def _mes_nombrado(pregunta):
    hallados = re.findall(
        r'\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|'
        r'octubre|noviembre|diciembre)\b',
        _plegar(pregunta),
    )
    if len(set(hallados)) != 1:
        return None
    return _MESES_MEDIO[hallados[0]]


def _es_precio_medio(pregunta):
    """Precio, ticket o importe medio del ejercicio, sin un cliente o un artículo concreto."""
    folded = _plegar(pregunta)
    if not folded or _grupo(pregunta) or _valores(pregunta):
        return False
    if re.search(r'\b(clientes?|articulos?|productos?|proveedor(?:es)?)\b', folded):
        return False
    if _es_venta(pregunta) and _es_compra(pregunta):
        return False
    return bool(re.search(r'\b(precio|ticket|importe)\s+medios?\b', folded))


def _titulo_medio(pregunta, compra, previo=''):
    folded = _plegar(pregunta)
    if re.search(r'\bprecio\b', folded):
        return 'Precio medio de compra' if compra else 'Precio medio de venta'
    if re.search(r'\bticket\b', folded):
        return 'Ticket medio de compra' if compra else 'Ticket medio'
    if re.search(r'\b(importe|medio|media|promedio)\b', folded):
        return 'Importe medio de compra' if compra else 'Importe medio de albarán'
    return previo or ('Importe medio de compra' if compra else 'Importe medio de albarán')


def _euros_es(valor):
    try:
        amount = f'{float(valor):,.2f}'
    except (TypeError, ValueError):
        amount = '0.00'
    return amount.replace(',', 'X').replace('.', ',').replace('X', '.') + ' €'


def _enteros_es(valor):
    try:
        return f'{int(valor):,}'.replace(',', '.')
    except (TypeError, ValueError):
        return '0'


def _anio_medio(pregunta, ejercicio, plan=None):
    if plan and plan.get('periodos'):
        try:
            return int(plan['periodos'][-1])
        except (TypeError, ValueError):
            return None
    periodos = _periodos(pregunta)
    try:
        return int(periodos[-1] if periodos else ejercicio)
    except (TypeError, ValueError):
        return None


def _plan_de_medio(campos, compra, year, mes, titulo):
    lado = 'proveedor' if compra else 'cliente'
    cifra = _cifra_defecto(campos or [], lado, '', 'albaran')
    return {
        'campos': [{'id': cifra.id, 'agregado': 'avg'}] if cifra is not None else [],
        'filtros': [],
        'agrupar': [],
        'orden': {'id': cifra.id, 'sentido': 'desc'} if cifra is not None else {},
        'limite': None,
        'forma': 'tabla',
        'periodos': [year] if year else [],
        'grano': 'mes' if mes else 'ejercicio',
        'medida': 'precio_medio',
        'lado': 'compra' if compra else 'venta',
        'mes': mes,
        'titulo_medio': titulo,
    }


def _leer_totales(compra, empresa, year, mes):
    from django.db import connections
    alias = 'analytics' if 'analytics' in connections.databases else 'default'
    tabla = 'metrics_totales_empresa_ejercicio'
    if compra:
        tabla += '_compra'
    if mes:
        tabla += '_mes'
    sql = f'SELECT importe_neto_total, albaranes_count FROM {tabla} WHERE empresa = %s AND ejercicio = %s'
    params = [int(empresa), int(year)]
    if mes:
        sql += ' AND mes = %s'
        params.append(int(mes))
    with connections[alias].cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()


def _texto_medio(titulo, compra, year, mes, fila):
    lado = 'compras' if compra else 'ventas'
    cuando = f'{_NOMBRE_MES_MEDIO.get(mes, mes)} de {year}' if mes else str(year)
    if not fila:
        return f'No hay totales de {lado} cargados para {cuando}.'
    neto = fila[0] or 0
    ops = int(fila[1] or 0)
    medio = (float(neto) / ops) if ops else 0
    return (
        f'{titulo} en {cuando}: {_euros_es(medio)} por albarán. '
        f'El total de {lado} es {_euros_es(neto)} netos en {_enteros_es(ops)} albaranes.'
    )


def _responder_precio_medio(pregunta, empresa, ejercicio, campos, plan=None, hereda=None, sustituye=None, lectura=None):
    import copy
    if plan is None:
        compra = _es_compra(pregunta) and not _es_venta(pregunta)
        year = _anio_medio(pregunta, ejercicio)
        mes = _mes_nombrado(pregunta)
        titulo = _titulo_medio(pregunta, compra)
        hereda, sustituye = [], []
        vinculo = 'sola'
        if not _periodos(pregunta):
            anio_hilo = _anio_del_hilo(lectura)
            if anio_hilo:
                year = anio_hilo
                hereda = ['periodo']
                vinculo = 'continuacion'
        plan = _plan_de_medio(campos, compra, year, mes, titulo)
    else:
        plan = copy.deepcopy(plan)
        compra = plan.get('lado') == 'compra'
        year = _anio_medio(pregunta, ejercicio, plan)
        mes = _mes_nombrado(pregunta) or plan.get('mes')
        titulo = _titulo_medio(pregunta, compra, plan.get('titulo_medio') or '')
        plan['periodos'] = [year] if year else []
        plan['mes'] = mes
        plan['titulo_medio'] = titulo
        plan['lado'] = 'compra' if compra else 'venta'
        vinculo = 'continuacion'
    fila = None
    if year:
        try:
            fila = _leer_totales(compra, empresa, year, mes)
        except Exception:
            logger.exception('Interprete: no se pudo leer el precio medio')
            fila = None
    texto = _texto_medio(titulo, compra, year, mes, fila)
    propuesta = lectura_de_plan(plan, campos or [])
    if not propuesta or not propuesta.get('conceptos'):
        propuesta = {
            'clase': 'cifra',
            'conceptos': ['proveedor' if compra else 'cliente'],
            'columnas': [],
            'filtros': [],
            'corte': None,
            'periodo': [year] if year else [],
            'forma': 'tabla',
            'plan': plan,
        }
    salida = {
        'reply': {
            'type': 'text',
            'text': texto,
            'answer': texto,
            'source': 'mapeo',
        }
    }
    _marcar(salida, vinculo, propuesta, hereda, sustituye)
    salida['reply']['vinculo'] = salida['vinculo']
    salida['reply']['lectura'] = salida['lectura']
    salida['reply']['recorrido'] = salida['recorrido']
    return salida


def _cerrar_plan(plan, pregunta, campos, relaciones, columnas, empresa, ejercicio, dialecto, sondear, vino_del_hilo, hereda_periodo):
    propuesta = lectura_de_plan(plan, campos)
    if not _completa(propuesta):
        return None
    salida = _compilar_salida(plan, pregunta, campos, relaciones, columnas, empresa, ejercicio, dialecto, sondear)
    if not salida:
        return None
    if vino_del_hilo or hereda_periodo:
        hereda = []
        sustituye = []
        if vino_del_hilo:
            hereda.append('concepto')
            sustituye.append('columnas')
        if hereda_periodo:
            hereda.append('periodo')
        return _marcar(salida, 'continuacion', propuesta, hereda, sustituye)
    return _marcar(salida, 'sola', propuesta, [], [])


def _consultar(pregunta, empresa, ejercicio, limite, campos, relaciones, columnas, pedir, dialecto, sondear=True, lectura=None, pendiente=None, lado_forzado='', heredar_anio=False):
    if campos is None or relaciones is None:
        campos, relaciones = _cargar()
    if pendiente and not lado_forzado:
        elegida = _elige_pendiente(pregunta, pendiente)
        if elegida is not None:
            relaciones_eleccion = relaciones
            lado_eleccion = ''
            if pendiente.get('tipo') == 'relacion':
                relaciones_eleccion = _quedarse_con_la_clave(relaciones, elegida, pendiente.get('par'))
            else:
                lado_eleccion = str(elegida)
            return _consultar(
                pendiente.get('pregunta') or pregunta,
                empresa, ejercicio, limite, campos, relaciones_eleccion, columnas, pedir, dialecto, sondear,
                lectura, None, lado_eleccion, True,
            )
    from datia.services.ai.reglas_negocio import decidir
    decision = decidir(pregunta, lectura, ejercicio, lado_forzado)
    if decision and decision.get('motor') == 'kilos':
        salida = _responder_kilos_mes(
            pregunta, empresa, decision.get('anio') or ejercicio, lectura,
            decision.get('lado') or lado_forzado, dialecto, sondear,
        )
        if salida:
            return salida
        return {
            'reply': {
                'type': 'text',
                'text': 'No he podido calcular los kilos por mes.',
                'answer': 'No he podido calcular los kilos por mes.',
                'source': 'reglas',
                'vinculo': 'cantidad',
                'lectura': None,
            }
        }
    if _es_precio_medio(pregunta):
        return _responder_precio_medio(pregunta, empresa, ejercicio, campos, lectura=lectura)
    if _dato_no_mapeado(pregunta, campos):
        return _rechazo()
    señala = senala_mapeo(pregunta, campos)
    vino = False
    if _es_resumen_comercial(pregunta):
        lado_resumen = 'proveedor' if _es_compra(pregunta) and not _es_venta(pregunta) else (lado_forzado or 'cliente')
        plan = _plan_cifra_total(pregunta, campos, lado_resumen)
        señala = bool(plan)
    elif not señala or _pide_modelo(pregunta):
        plan = None
    else:
        plan = plan_determinista(pregunta, campos, limite, lado_forzado)
    if _pide_cuenta_de_documento(pregunta) and not plan and not _lado(pregunta) and not lado_forzado:
        lados = _lados_documento(campos, pregunta)
        elegido = _lado_unico(lectura, lados)
        if elegido:
            vino = True
            plan = plan_determinista(pregunta, campos, limite, elegido)
        elif len(lados) == 1:
            plan = plan_determinista(pregunta, campos, limite, lados[0])
        elif len(lados) > 1:
            return _aviso_de({'tipo': 'concepto', 'claves': lados, 'opciones': lados}, pregunta)
    frase_parte_los_lados = {'cliente', 'proveedor'} <= set(_conceptos_nombrados(pregunta))
    if not (plan and plan.get('cuenta_filas')):
        ambigua = _ambiguedad(pregunta, campos, relaciones, plan)
        if ambigua and ambigua.get('tipo') == 'concepto' and not _lado(pregunta) and not frase_parte_los_lados:
            elegido = lado_forzado or _lado_unico(lectura, ambigua.get('claves') or [])
            if elegido and elegido in (ambigua.get('claves') or []):
                nuevo = plan_determinista(pregunta, campos, limite, elegido)
                if nuevo:
                    if not lado_forzado:
                        vino = True
                    plan = nuevo
                    ambigua = _ambiguedad(pregunta, campos, relaciones, plan, solo_relacion=True)
        if ambigua:
            return _aviso_de(ambigua, pregunta)
    hereda_periodo = _aplicar_anio(plan, pregunta, lectura, True if (vino or heredar_anio or lectura) else False)
    if plan:
        cerrada = _cerrar_plan(
            plan, pregunta, campos, relaciones, columnas, empresa, ejercicio, dialecto, sondear, vino, hereda_periodo,
        )
        if cerrada:
            return cerrada
        if _pide_cuenta_de_documento(pregunta) and señala:
            return _rechazo()
        if señala and not lectura:
            return _rechazo()
    if _pide_cuenta_de_documento(pregunta):
        return _rechazo() if señala else None
    if lectura:
        completado = _completar(pregunta, lectura, campos, limite)
        if completado:
            plan_cont, hereda, sustituye = completado
            if plan_cont.get('medida') == 'precio_medio':
                return _responder_precio_medio(
                    pregunta, empresa, ejercicio, campos, plan_cont, hereda, sustituye,
                )
            salida = _compilar_salida(
                plan_cont, pregunta, campos, relaciones, columnas, empresa, ejercicio, dialecto, sondear,
            )
            if salida:
                return _marcar(salida, 'continuacion', lectura_de_plan(plan_cont, campos), hereda, sustituye)
    if plan is None and señala:
        try:
            bruto = _pedir_plan(pregunta, campos, relaciones, limite) if pedir is None else pedir(pregunta, campos, limite)
        except Exception:
            logger.warning('Interprete: el modelo local no contestó')
            bruto = None
        if bruto:
            plan = validar_plan(bruto, campos, limite)
            if not plan:
                return _rechazo()
            ambigua = _ambiguedad(pregunta, campos, relaciones, plan)
            if ambigua:
                return _aviso_de(ambigua, pregunta)
            propuesta = lectura_de_plan(plan, campos)
            if _completa(propuesta):
                salida = _compilar_salida(plan, pregunta, campos, relaciones, columnas, empresa, ejercicio, dialecto, sondear)
                if salida:
                    return _marcar(salida, 'sola', propuesta, [], [])
    if señala:
        return _rechazo()
    return None
