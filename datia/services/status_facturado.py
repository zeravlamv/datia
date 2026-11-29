"""Copia StatusFacturado de la cabecera del albarán a las tablas locales."""
from django.db import connections

_TABLAS = (
    ('CabeceraAlbaranCliente', 'datiadb_cabeceraalbarancliente'),
    ('CabeceraAlbaranProveedor', 'datiadb_cabeceraalbaranproveedor'),
)


def _alias_de_tabla(tabla):
    """Un alias por base. default y analytics a veces apuntan a la misma."""
    vistos = set()
    salida = []
    for alias in _alias_con_tabla(tabla):
        conf = connections[alias].settings_dict
        clave = (conf.get('HOST'), str(conf.get('PORT')), conf.get('NAME'))
        if clave in vistos:
            continue
        vistos.add(clave)
        salida.append(alias)
    return salida


def _alias_con_tabla(tabla):
    encontrados = []
    for alias in connections:
        try:
            with connections[alias].cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = %s
                    """,
                    [tabla],
                )
                if cur.fetchone()[0]:
                    encontrados.append(alias)
        except Exception:
            continue
    return encontrados


def asegurar_columna(tabla, alias):
    vendor = connections[alias].vendor
    with connections[alias].cursor() as cur:
        if vendor in ('microsoft', 'mssql'):
            cur.execute(
                f"""
                IF COL_LENGTH('{tabla}', 'statusfacturado') IS NULL
                    ALTER TABLE {tabla} ADD statusfacturado int NULL
                """
            )
        else:
            cur.execute(
                f'ALTER TABLE "{tabla}" ADD COLUMN IF NOT EXISTS statusfacturado integer NULL'
            )


def activar_campos():
    from datia.models.semantic import DataField

    DataField.objects.filter(
        field_name='StatusFacturado',
        source__source_table__in=[origen for origen, _local in _TABLAS],
    ).update(
        is_active=True,
        usage_type='dimension',
        description='0 es no facturado. -1 o 1 es facturado.',
    )


def copiar_desde_erp():
    """Rellena statusfacturado desde SQL Server. No crea la columna."""
    from datia.services.etl_service import ETLService

    servicio = ETLService()
    origen = servicio.get_connection()
    try:
        cursor = origen.cursor()
        for tabla_erp, tabla_local in _TABLAS:
            cursor.execute(
                f"""
                SELECT CodigoEmpresa, EjercicioAlbaran, SerieAlbaran, NumeroAlbaran, StatusFacturado
                FROM {tabla_erp}
                """
            )
            filas = cursor.fetchall()
            for alias in _alias_de_tabla(tabla_local):
                asegurar_columna(tabla_local, alias)
                _volcar(alias, tabla_local, filas)
    finally:
        origen.close()


def _volcar(alias, tabla, filas):
    with connections[alias].cursor() as cur:
        cur.execute('DROP TABLE IF EXISTS _status_facturado')
        cur.execute(
            """
            CREATE TEMP TABLE _status_facturado (
                empresa integer,
                ejercicio integer,
                serie text,
                numero integer,
                estado integer
            )
            """
        )
        cur.executemany(
            'INSERT INTO _status_facturado (empresa, ejercicio, serie, numero, estado) VALUES (%s, %s, %s, %s, %s)',
            [
                (
                    int(fila[0]),
                    int(fila[1]),
                    '' if fila[2] is None else str(fila[2]).strip(),
                    int(fila[3]),
                    None if fila[4] is None else int(fila[4]),
                )
                for fila in filas
            ],
        )
        cur.execute(
            f"""
            UPDATE "{tabla}" AS t
            SET statusfacturado = s.estado
            FROM _status_facturado s
            WHERE t.codigoempresa = s.empresa
              AND t.ejercicioalbaran = s.ejercicio
              AND COALESCE(BTRIM(t.seriealbaran::text), '') = s.serie
              AND t.numeroalbaran = s.numero
            """
        )
        return cur.rowcount


def preparar():
    for _origen, tabla in _TABLAS:
        for alias in _alias_de_tabla(tabla):
            asegurar_columna(tabla, alias)
    activar_campos()
    copiar_desde_erp()
